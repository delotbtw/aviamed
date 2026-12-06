"""Result entry by doctors, the athlete's and the doctor's view of one attempt, and the shared attempt writer.

Lock order: users (athlete) -> slots -> appointments -> medical_cases -> examinations -> athlete_profiles.
"""

import math
from typing import Any

from app.audit.service import AuditService
from app.cases.service import CaseService, indicator_views
from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import Conflict, InvalidInput, NotFound, PermissionDenied
from app.core.names import full_name
from app.core.rbac import Action, Scope, scope_for
from app.core.uow import UnitOfWork
from app.examinations.schemas import (
    ExaminationRead,
    ExamResultIn,
    FormField,
    QueueItem,
    ResultForm,
    ResultHeader,
    StressTestIn,
)
from app.models.enums import AppointmentStatus, ExamKind, ExamStatus
from app.models.medical import Examination, StressTest
from app.models.reference import ExamType
from app.models.schedule import Appointment
from app.models.user import User
from app.repositories.examinations import ResultRepository
from app.repositories.medical import CLOSED_CASE_STATUSES, MedicalCaseRepository, StressTestRepository
from app.repositories.schedule import (
    ACTIVE_APPOINTMENTS,
    BOOKABLE_STEP_STATUSES,
    AppointmentRepository,
    SlotRepository,
)
from app.repositories.user import AthleteProfileRepository, UserRepository
from app.services.status import APPOINTMENT_TRANSITIONS, EXAM_TRANSITIONS, StatusChanger

APPOINTMENT_NOT_FOUND = "Appointment not found"
EXAM_NOT_FOUND = "Examination not found"
CASE_CLOSED = "The case is closed"
RESULT_ALREADY_ENTERED = "The result of this step is already entered"
STRESS_TEST_FORM_REQUIRED = "This step takes the stress test form"
NOT_A_STRESS_TEST = "This step is not a stress test"
MAX_TEXT_INDICATOR = 2000


class InvalidIndicators(InvalidInput):
    """`errors` maps a field key to required, not_a_number, out_of_range, not_an_option, too_long or unknown."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("Invalid indicators: " + ", ".join(f"{key} ({code})" for key, code in errors.items()))
        self.errors = errors


def require(action: Action, actor: User) -> Scope:
    scope = scope_for(action, actor.role)
    if scope is None:
        raise PermissionDenied
    return scope


def validate_indicators(template: list[dict[str, Any]], values: dict[str, Any]) -> dict[str, Any]:
    """Values converted to the types of the result form; empty optional fields are dropped."""
    keys = {field["key"] for field in template}
    errors = {key: "unknown" for key in values if key not in keys}
    cleaned: dict[str, Any] = {}
    for field in template:
        key = field["key"]
        raw = values.get(key)
        text = "" if raw is None else str(raw).strip()
        if not text:
            if field["required"]:
                errors[key] = "required"
        elif field["kind"] == "number":
            try:
                number = float(text.replace(",", "."))
            except ValueError:
                number = math.nan
            low, high = field.get("min"), field.get("max")
            if not math.isfinite(number):
                errors[key] = "not_a_number"
            elif (low is not None and number < low) or (high is not None and number > high):
                errors[key] = "out_of_range"
            else:
                cleaned[key] = int(number) if number.is_integer() else number
        elif field["kind"] == "choice":
            if text in field["options"]:
                cleaned[key] = text
            else:
                errors[key] = "not_an_option"
        elif len(text) > MAX_TEXT_INDICATOR:
            errors[key] = "too_long"
        else:
            cleaned[key] = text
    if errors:
        raise InvalidIndicators(errors)
    return cleaned


class AttemptRecorder:
    """Writes into the caller's transaction, which holds the step's lock. Saved results are never edited."""

    def __init__(self, results: ResultRepository, status: StatusChanger, clock: Clock) -> None:
        self.results = results
        self.status = status
        self.clock = clock

    async def record(self, step: Examination, outcome: ExamStatus, actor: User, **values: Any) -> Examination:
        """A pending step is filled in; a step sent back for more examination gets a new attempt."""
        if step.status not in BOOKABLE_STEP_STATUSES:
            raise Conflict(RESULT_ALREADY_ENTERED)
        if step.status is ExamStatus.ADDITIONAL:
            step.is_current = False
            step.updated_by = actor.id
            await self.results.flush()  # one current attempt per step: release it before inserting the next one
            step = await self.results.add(
                Examination(
                    case_id=step.case_id,
                    exam_type_id=step.exam_type_id,
                    is_required=step.is_required,
                    position=step.position,
                    attempt=step.attempt + 1,
                    status=ExamStatus.PENDING,
                    created_by=actor.id,
                )
            )
        for name, value in values.items():
            setattr(step, name, value)
        step.performed_at = self.clock.now()
        step.updated_by = actor.id
        await self.status.change(
            step,
            entity_type="examination",
            to_status=outcome,
            transitions=EXAM_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )
        return step

    async def close_appointment(self, appointment: Appointment, actor: User) -> None:
        appointment.updated_by = actor.id
        await self.status.change(
            appointment,
            entity_type="appointment",
            to_status=AppointmentStatus.DONE,
            transitions=APPOINTMENT_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )


class ExaminationService:
    def __init__(
        self,
        uow: UnitOfWork,
        users: UserRepository,
        results: ResultRepository,
        cases: MedicalCaseRepository,
        stress_tests: StressTestRepository,
        slots: SlotRepository,
        appointments: AppointmentRepository,
        profiles: AthleteProfileRepository,
        recorder: AttemptRecorder,
        case_service: CaseService,
        audit: AuditService,
        settings: Settings,
    ) -> None:
        self.uow = uow
        self.users = users
        self.results = results
        self.cases = cases
        self.stress_tests = stress_tests
        self.slots = slots
        self.appointments = appointments
        self.profiles = profiles
        self.recorder = recorder
        self.case_service = case_service
        self.audit = audit
        self.settings = settings

    async def queue(self, actor: User, *, limit: int = 100, offset: int = 0) -> list[QueueItem]:
        """The doctor's appointments that still wait for a result, earliest first."""
        require(Action.EXAM_RESULT_WRITE, actor)
        rows = await self.results.queue(actor.id, limit=limit, offset=offset)
        return [QueueItem(**self._queue_fields(row)) for row in rows]

    async def form(self, appointment_id: int, actor: User) -> ResultForm:
        require(Action.EXAM_RESULT_WRITE, actor)
        row = await self.results.queue_item(actor.id, appointment_id)
        if row is None:
            raise NotFound(APPOINTMENT_NOT_FOUND)
        return ResultForm(
            **self._queue_fields(row),
            kind=row.kind,
            is_stress_test=row.kind is ExamKind.STRESS_TEST,
            attempt=row.attempt + (row.step_status is ExamStatus.ADDITIONAL),
            fields=[FormField(**field) for field in row.result_template],
        )

    async def submit_result(self, data: ExamResultIn, actor: User, ip: str | None = None) -> ExaminationRead:
        require(Action.EXAM_RESULT_WRITE, actor)
        appointment, step, exam_type = await self._locked_step(data.appointment_id, actor)
        if exam_type.kind is ExamKind.STRESS_TEST:
            raise InvalidInput(STRESS_TEST_FORM_REQUIRED)
        indicators = validate_indicators(exam_type.result_template, data.indicators)
        exam = await self._record(appointment, step, data, actor, indicators=indicators)
        if "health_group" in indicators:
            profile = await self.profiles.get_for_update(appointment.athlete_id)
            if profile is not None:
                profile.health_group = int(indicators["health_group"])
        return await self._finish(exam, exam_type, None, actor, ip)

    async def submit_stress_test(self, data: StressTestIn, actor: User, ip: str | None = None) -> ExaminationRead:
        require(Action.STRESS_TEST_WRITE, actor)
        appointment, step, exam_type = await self._locked_step(data.appointment_id, actor)
        if exam_type.kind is not ExamKind.STRESS_TEST:
            raise InvalidInput(NOT_A_STRESS_TEST)
        exam = await self._record(appointment, step, data, actor)
        stress = await self.stress_tests.add(
            StressTest(
                examination_id=exam.id,
                created_by=actor.id,
                updated_by=actor.id,
                **data.model_dump(exclude=set(ResultHeader.model_fields)),
            )
        )
        return await self._finish(exam, exam_type, stress, actor, ip)

    async def get(self, exam_id: int, actor: User, ip: str | None = None) -> ExaminationRead:
        """The view is written to the audit log and committed before the data is returned."""
        match require(Action.EXAM_RESULT_VIEW, actor):
            case Scope.OWN:
                restrictions = {"athlete_id": actor.id}
            case Scope.PARTICIPATING:
                restrictions = {"participant_id": actor.id}
            case _:
                raise PermissionDenied
        case_id = await self.results.case_id_of(exam_id)
        if case_id is None or await self.cases.find(case_id, **restrictions) is None:
            raise NotFound(EXAM_NOT_FOUND)
        exam, exam_type = await self.results.with_type(exam_id)
        stress = await self.stress_tests.by_examinations([exam.id])
        view = self._read(exam, exam_type, stress.get(exam.id))
        await self.audit.log(user_id=actor.id, action="case_view", entity_type="case", entity_id=case_id, ip=ip)
        await self.uow.commit()
        return view

    # ------------------------------------------------------------------ internals

    async def _locked_step(self, appointment_id: int, actor: User) -> tuple[Appointment, Examination, ExamType]:
        found = await self.results.doctor_appointment(appointment_id, actor.id)
        if found is None:
            raise NotFound(APPOINTMENT_NOT_FOUND)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        await self.users.get_for_update(found.athlete_id)
        slot = await self.slots.get_locked(found.slot_id, doctor_id=actor.id)
        appointment = await self.appointments.get_for_update(appointment_id)
        if slot is None or appointment is None or appointment.status not in ACTIVE_APPOINTMENTS:
            raise NotFound(APPOINTMENT_NOT_FOUND)  # a repeated submission ends here
        case = await self.cases.get_for_update(appointment.case_id)
        if case is None or case.status in CLOSED_CASE_STATUSES:
            raise Conflict(CASE_CLOSED)
        step = await self.results.current_for_update(appointment.case_id, appointment.exam_type_id)
        exam_type = await self.results.exam_type(appointment.exam_type_id)
        if step is None or exam_type is None:
            raise NotFound(APPOINTMENT_NOT_FOUND)
        return appointment, step, exam_type

    async def _record(
        self,
        appointment: Appointment,
        step: Examination,
        data: ResultHeader,
        actor: User,
        *,
        indicators: dict[str, Any] | None = None,
    ) -> Examination:
        exam = await self.recorder.record(
            step,
            data.status,
            actor,
            doctor_id=actor.id,
            appointment_id=appointment.id,
            result=data.result,
            findings=data.findings or None,
            indicators=indicators or None,
        )
        await self.recorder.close_appointment(appointment, actor)
        return exam

    async def _finish(
        self, exam: Examination, exam_type: ExamType, stress: StressTest | None, actor: User, ip: str | None
    ) -> ExaminationRead:
        await self.case_service.recalc_progress(exam.case_id, actor)
        await self.audit.log(
            user_id=actor.id, action="exam_result", entity_type="examination", entity_id=exam.id, ip=ip
        )
        view = self._read(exam, exam_type, stress)
        await self.uow.commit()
        return view

    @staticmethod
    def _queue_fields(row: Any) -> dict[str, Any]:
        return {
            "appointment_id": row.appointment_id,
            "case_id": row.case_id,
            "appointment_status": row.appointment_status,
            "start_at": row.start_at,
            "end_at": row.end_at,
            "athlete_name": full_name(row.last_name, row.first_name, row.middle_name),
            "exam_type_id": row.exam_type_id,
            "exam_name": row.exam_name,
            "step_status": row.step_status,
        }

    @staticmethod
    def _read(exam: Examination, exam_type: ExamType, stress: StressTest | None) -> ExaminationRead:
        return ExaminationRead(
            id=exam.id,
            case_id=exam.case_id,
            exam_type_id=exam.exam_type_id,
            name=exam_type.name,
            attempt=exam.attempt,
            is_current=exam.is_current,
            status=exam.status,
            performed_at=exam.performed_at,
            result=exam.result,
            findings=exam.findings,
            indicators=indicator_views(exam_type.result_template, exam.indicators or {}),
            stress_test=stress,
        )
