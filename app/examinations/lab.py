"""Laboratory results entered by the registrar: the code only proposes athletes, a person picks one.

Lock order: users (athlete) -> slots -> appointments -> medical_cases -> examinations.
"""

from typing import Any

from app.audit.service import AuditService
from app.cases.service import CaseService
from app.core.config import Settings
from app.core.crypto import lab_fingerprint
from app.core.exceptions import InvalidInput, NotFound
from app.core.names import full_name
from app.core.rbac import Action
from app.core.uow import UnitOfWork
from app.examinations.schemas import (
    FormField,
    LabCandidate,
    LabConfirmIn,
    LabExamType,
    LabMatchIn,
    LabSaved,
)
from app.examinations.service import AttemptRecorder, require, validate_indicators
from app.models.enums import ExamKind, ExamStatus
from app.models.schedule import Appointment
from app.models.user import User
from app.repositories.examinations import ResultRepository
from app.repositories.medical import RESULTS_LOCKED_CASE_STATUSES, MedicalCaseRepository
from app.repositories.schedule import (
    ACTIVE_APPOINTMENTS,
    BOOKABLE_STEP_STATUSES,
    AppointmentRepository,
    SlotRepository,
)
from app.repositories.user import UserRepository

NOT_A_LAB_EXAM = "exam_type_id must point at a laboratory examination"
NO_MATCH = "No open step for this athlete and code"


class LabService:
    def __init__(
        self,
        uow: UnitOfWork,
        users: UserRepository,
        results: ResultRepository,
        cases: MedicalCaseRepository,
        slots: SlotRepository,
        appointments: AppointmentRepository,
        recorder: AttemptRecorder,
        case_service: CaseService,
        audit: AuditService,
        settings: Settings,
    ) -> None:
        self.uow = uow
        self.users = users
        self.results = results
        self.cases = cases
        self.slots = slots
        self.appointments = appointments
        self.recorder = recorder
        self.case_service = case_service
        self.audit = audit
        self.settings = settings

    async def exam_types(self, actor: User) -> list[LabExamType]:
        require(Action.LAB_RESULT_WRITE, actor)
        return [
            LabExamType(id=row.id, name=row.name, fields=[FormField(**field) for field in row.result_template])
            for row in await self.results.lab_exam_types()
        ]

    async def match(self, data: LabMatchIn, actor: User, ip: str | None = None) -> list[LabCandidate]:
        """Saves no results. The indicators are validated here so that mistakes show up before the choice."""
        require(Action.LAB_RESULT_WRITE, actor)
        await self._validated(data)
        rows = await self.results.lab_matches(lab_fingerprint(data.lab_code), data.exam_type_id)
        candidates: dict[int, LabCandidate] = {}
        for row in rows:
            candidates.setdefault(
                row.athlete_id,
                LabCandidate(
                    athlete_id=row.athlete_id,
                    athlete_name=full_name(row.last_name, row.first_name, row.middle_name),
                    birth_date=row.birth_date,
                ),
            )
        await self.audit.log(
            user_id=actor.id, action="lab_match", entity_type="exam_type", entity_id=data.exam_type_id, ip=ip
        )
        await self.uow.commit()
        return list(candidates.values())

    async def confirm(self, data: LabConfirmIn, actor: User, ip: str | None = None) -> LabSaved:
        """The code and the open step are checked again under the locks: `athlete_id` comes from the client."""
        require(Action.LAB_RESULT_WRITE, actor)
        indicators = await self._validated(data)
        code_hash = lab_fingerprint(data.lab_code)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        await self.users.get_for_update(data.athlete_id)
        matches = await self.results.lab_matches(code_hash, data.exam_type_id, athlete_id=data.athlete_id)
        if not matches:
            raise NotFound(NO_MATCH)
        case_id = matches[0].case_id
        appointment = await self._locked_appointment(case_id, data.exam_type_id)
        case = await self.cases.get_for_update(case_id)
        step = await self.results.current_for_update(case_id, data.exam_type_id)
        if case is None or case.status in RESULTS_LOCKED_CASE_STATUSES or step is None:
            raise NotFound(NO_MATCH)
        if step.status not in BOOKABLE_STEP_STATUSES:
            raise NotFound(NO_MATCH)
        exam = await self.recorder.record(
            step,
            ExamStatus.DONE,
            actor,
            appointment_id=appointment.id if appointment else None,
            indicators=indicators or None,
            lab_code=data.lab_code,
        )
        if appointment is not None:
            await self.recorder.close_appointment(appointment, actor)
        await self.case_service.recalc_progress(case_id, actor)
        await self.audit.log(
            user_id=actor.id, action="lab_confirm", entity_type="examination", entity_id=exam.id, ip=ip
        )
        saved = LabSaved(
            examination_id=exam.id,
            case_id=case_id,
            athlete_id=data.athlete_id,
            exam_type_id=data.exam_type_id,
            attempt=exam.attempt,
        )
        await self.uow.commit()
        return saved

    async def _validated(self, data: LabMatchIn) -> dict[str, Any]:
        exam_type = await self.results.exam_type(data.exam_type_id)
        if exam_type is None or exam_type.kind is not ExamKind.LAB:
            raise InvalidInput(NOT_A_LAB_EXAM)
        return validate_indicators(exam_type.result_template, data.indicators)

    async def _locked_appointment(self, case_id: int, exam_type_id: int) -> Appointment | None:
        """The active appointment of the step, if any, with its slot locked first."""
        found = await self.results.active_step_appointment(case_id, exam_type_id)
        if found is None:
            return None
        await self.slots.get_locked(found.slot_id)
        appointment = await self.appointments.get_for_update(found.id)
        if appointment is None or appointment.status not in ACTIVE_APPOINTMENTS:
            return None
        return appointment
