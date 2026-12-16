"""Examination cases: opening with a copy of the program, cancelling, progress and the role-scoped views."""

import logging
from typing import Any

from app.audit.service import AuditService
from app.cases.schemas import (
    AttemptRead,
    CaseAppointment,
    CaseCard,
    CaseRead,
    CaseStep,
    IndicatorRead,
    RouteRead,
    RouteStep,
    StressTestRead,
)
from app.certificates.service import CertificateBuilder
from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import Conflict, InvalidInput, NotFound, PermissionDenied
from app.core.names import full_name
from app.core.rbac import Action, Role, Scope, scope_for
from app.core.uow import UnitOfWork
from app.models.enums import (
    AppointmentStatus,
    ApprovalStatus,
    CaseStatus,
    CertificateStatus,
    ProgramCode,
    SlotStatus,
)
from app.models.medical import Examination, MedicalCase, StressTest
from app.models.reference import ExamType
from app.models.schedule import Appointment, Slot
from app.models.user import User
from app.repositories.documents import CertificateRepository
from app.repositories.medical import ExaminationRepository, MedicalCaseRepository, StressTestRepository
from app.repositories.schedule import (
    ACTIVE_APPOINTMENTS,
    BOOKABLE_STEP_STATUSES,
    OPEN_CASE_STATUSES,
    AppointmentRepository,
    SlotRepository,
)
from app.repositories.user import UserRepository
from app.schedule.exceptions import AthleteNotApproved
from app.services.status import (
    APPOINTMENT_TRANSITIONS,
    CASE_TRANSITIONS,
    SLOT_TRANSITIONS,
    SYSTEM,
    Actor,
    StatusChanger,
)

logger = logging.getLogger(__name__)

CASE_NOT_FOUND = "Case not found"
CASE_ALREADY_ACTIVE = "Athlete already has an active case"
CASE_NOT_CANCELLABLE = "The case cannot be cancelled in its current status"
PROGRAM_NOT_SET_UP = "Examination program is not set up"


def _require(action: Action, actor: User) -> Scope:
    scope = scope_for(action, actor.role)
    if scope is None:
        raise PermissionDenied
    return scope


def case_visibility(action: Action, actor: User) -> dict[str, Any]:
    """Restrictions of the case queries for an action that views cases."""
    match _require(action, actor):
        case Scope.FULL:
            return {}
        case Scope.OWN:
            return {"athlete_id": actor.id}
        case Scope.PARTICIPATING:
            return {"participant_id": actor.id}
        case Scope.SUBMITTED:
            return {"submitted": True}
        case Scope.APPROVED:
            return {"certificate": CertificateStatus.APPROVED}
        case _:
            raise PermissionDenied


# The director's return comment is shown to those who act on it, not to the athlete or the front desk.
_COMMENT_READERS = frozenset({Role.DOCTOR, Role.DIRECTOR, Role.SPORTS_DOCTOR})


class CaseService:
    """Lock order: users (athlete) -> slots (by id) -> appointments -> medical_cases -> examinations."""

    def __init__(
        self,
        uow: UnitOfWork,
        users: UserRepository,
        cases: MedicalCaseRepository,
        examinations: ExaminationRepository,
        stress_tests: StressTestRepository,
        slots: SlotRepository,
        appointments: AppointmentRepository,
        status: StatusChanger,
        audit: AuditService,
        clock: Clock,
        settings: Settings,
        certificates: CertificateRepository,
        certificate_builder: CertificateBuilder,
    ) -> None:
        self.uow = uow
        self.users = users
        self.cases = cases
        self.examinations = examinations
        self.stress_tests = stress_tests
        self.slots = slots
        self.appointments = appointments
        self.status = status
        self.audit = audit
        self.clock = clock
        self.settings = settings
        self.certificates = certificates
        self.certificate_builder = certificate_builder

    async def open_for(self, athlete_id: int, actor: User, ip: str | None = None) -> MedicalCase | None:
        """Runs in the caller's transaction, which holds the athlete's row (or has just created it).

        Returns the active case if there is one, and None if the configured program is not set up.
        """
        active = await self.cases.active_for_athlete(athlete_id)
        if active is not None:
            return active
        code = ProgramCode(self.settings.route_program)
        program = await self.cases.program_by_code(code)
        items = await self.cases.program_items(program.id) if program is not None else []
        if program is None or not items:
            logger.warning("Examination program %s is not set up, no case opened", code)
            return None
        case = await self.cases.add(
            MedicalCase(
                athlete_id=athlete_id,
                program_id=program.id,
                status=CaseStatus.REGISTERED,
                opened_by=actor.id,
                opened_at=self.clock.now(),
                created_by=actor.id,
                updated_by=actor.id,
            )
        )
        for item in items:
            await self.examinations.add(
                Examination(
                    case_id=case.id,
                    exam_type_id=item.exam_type_id,
                    is_required=item.is_required,
                    position=item.position,
                    created_by=actor.id,
                    updated_by=actor.id,
                )
            )
        await self.status.created(entity_type="case", entity_id=case.id, status=case.status, actor_id=actor.id)
        await self.audit.log(user_id=actor.id, action="case_open", entity_type="case", entity_id=case.id, ip=ip)
        return case

    async def open_case(self, athlete_id: int, actor: User, ip: str | None = None) -> MedicalCase:
        """A case for an already approved athlete, opened by the staff."""
        _require(Action.CASE_OPEN, actor)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        athlete = await self.users.get_for_update(athlete_id)
        if athlete is None or athlete.role is not Role.ATHLETE or not athlete.is_active:
            raise InvalidInput("athlete_id must point at an active athlete")
        if await self.users.approval_status(athlete_id) is not ApprovalStatus.APPROVED:
            raise AthleteNotApproved
        if await self.cases.active_for_athlete(athlete_id) is not None:
            raise Conflict(CASE_ALREADY_ACTIVE)
        case = await self.open_for(athlete_id, actor, ip)
        if case is None:
            raise Conflict(PROGRAM_NOT_SET_UP)
        await self.uow.commit()
        return case

    async def cancel(self, case_id: int, actor: User, ip: str | None = None) -> None:
        _require(Action.CASE_OPEN, actor)
        found = await self.cases.get(case_id)  # athlete_id never changes: safe to take from the unlocked read
        if found is None:
            raise NotFound(CASE_NOT_FOUND)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        await self.users.get_for_update(found.athlete_id)  # no booking of this athlete can slip in from here on

        active = await self.cases.active_appointments(case_id)
        slot_ids = {appointment.id: appointment.slot_id for appointment, _ in active}
        slots = {slot_id: await self.slots.get_locked(slot_id) for slot_id in sorted(slot_ids.values())}
        appointments = [await self.appointments.get_for_update(id_) for id_ in sorted(slot_ids)]
        case = await self.cases.get_for_update(case_id)
        if case is None:
            raise NotFound(CASE_NOT_FOUND)
        if case.status is CaseStatus.CANCELLED:
            await self.uow.rollback()  # a repeated request: release the locks, no second audit
            return
        if (case.status, CaseStatus.CANCELLED) not in CASE_TRANSITIONS:
            raise Conflict(CASE_NOT_CANCELLABLE)

        for appointment in appointments:
            if appointment is not None and appointment.status in ACTIVE_APPOINTMENTS:
                await self._release(appointment, slots[appointment.slot_id], actor)
        case.closed_at = self.clock.now()
        case.updated_by = actor.id
        await self._move_case(case, CaseStatus.CANCELLED, actor.role, actor.id)
        await self.audit.log(user_id=actor.id, action="case_cancel", entity_type="case", entity_id=case.id, ip=ip)
        await self.uow.commit()

    async def recalc_progress(self, case_id: int, actor: User) -> None:
        """Call inside the transaction that saved a result, after the step got its status. No commit.

        `actor` is who entered the result. The caller takes the case lock before locking examinations.
        """
        case = await self.cases.get_for_update(case_id)
        if case is None:
            raise NotFound(CASE_NOT_FOUND)
        if case.status is CaseStatus.REGISTERED:
            case.updated_by = actor.id
            await self._move_case(case, CaseStatus.IN_PROGRESS, actor.role, actor.id)
        done = await self.examinations.required_steps_done(case_id)
        if case.status is CaseStatus.IN_PROGRESS and done:
            await self._move_case(case, CaseStatus.AWAITING_APPROVAL, SYSTEM, None)
            await self.certificate_builder.submit(case_id, actor)
        elif case.status is CaseStatus.AWAITING_APPROVAL and not done:
            await self._move_case(case, CaseStatus.IN_PROGRESS, SYSTEM, None)  # the step can be booked again

    async def list_for(
        self, actor: User, *, athlete_id: int | None = None, limit: int = 100, offset: int = 0
    ) -> list[MedicalCase]:
        """Cases visible to the actor; `athlete_id` narrows the list and never widens it."""
        restrictions = case_visibility(Action.CASE_VIEW, actor)
        if athlete_id is not None and restrictions.setdefault("athlete_id", athlete_id) != athlete_id:
            return []
        return await self.cases.list_visible(**restrictions, limit=limit, offset=offset)

    async def card(self, actor: User, case_id: int, ip: str | None = None) -> CaseCard:
        """The view is written to the audit log and committed before the data is returned."""
        case = await self.cases.find(case_id, **case_visibility(Action.CASE_VIEW, actor))
        if case is None:
            raise NotFound(CASE_NOT_FOUND)
        results_visible = scope_for(Action.EXAM_RESULT_VIEW, actor.role) is not None
        titles = await self.cases.titles(case.id)
        steps, others = await self._steps(case, results=results_visible)
        certificate = await self.certificates.by_case(case.id)
        comment = None
        if certificate is not None and certificate.status is CertificateStatus.RETURNED:
            comment = certificate.return_comment if actor.role in _COMMENT_READERS else None
        card = CaseCard(
            **CaseRead.model_validate(case).model_dump(),
            athlete_name=full_name(titles.last_name, titles.first_name, titles.middle_name),
            program_name=titles.program_name,
            results_visible=results_visible,
            steps=steps,
            other_appointments=others,
            certificate_status=certificate.status if certificate is not None else None,
            certificate_number=certificate.number if certificate is not None else None,
            return_comment=comment,
        )
        await self._log_view(actor, case.id, ip)
        return card

    async def route(self, actor: User, ip: str | None = None) -> RouteRead | None:
        """The athlete's own current route, without results; None if there is no case."""
        if _require(Action.CASE_VIEW, actor) is not Scope.OWN:
            raise PermissionDenied
        case = await self.cases.latest_for_athlete(actor.id)
        if case is None:
            return None
        titles = await self.cases.titles(case.id)
        steps, _ = await self._steps(case, results=False)
        certificate = await self.certificates.by_case(case.id)
        route = RouteRead(
            case_id=case.id,
            program_name=titles.program_name,
            status=case.status,
            steps=[RouteStep(**step.model_dump(exclude={"attempts"})) for step in steps],
            certificate_status=certificate.status if certificate is not None else None,
        )
        await self._log_view(actor, case.id, ip)
        return route

    # ------------------------------------------------------------------ internals

    async def _log_view(self, actor: User, case_id: int, ip: str | None) -> None:
        await self.audit.log(user_id=actor.id, action="case_view", entity_type="case", entity_id=case_id, ip=ip)
        await self.uow.commit()

    async def _steps(self, case: MedicalCase, *, results: bool) -> tuple[list[CaseStep], list[CaseAppointment]]:
        """Steps of the case in route order and the active appointments that belong to no step."""
        rows = await self.examinations.attempts(case.id)
        stress = await self.stress_tests.by_examinations([exam.id for exam, _ in rows]) if results else {}
        by_step: dict[int, CaseAppointment] = {}
        others: list[CaseAppointment] = []
        step_ids = {exam.exam_type_id for exam, _ in rows}
        for appointment, slot in await self.cases.active_appointments(case.id):
            view = CaseAppointment(
                id=appointment.id, start_at=slot.start_at, end_at=slot.end_at, status=appointment.status
            )
            if appointment.exam_type_id in step_ids:
                by_step[appointment.exam_type_id] = view
            else:
                others.append(view)

        attempts: dict[int, list[AttemptRead]] = {}
        for exam, exam_type in rows:
            attempts.setdefault(exam.exam_type_id, []).append(
                self._attempt(exam, exam_type, stress.get(exam.id), results=results)
            )
        steps = []
        for exam, exam_type in rows:
            if not exam.is_current:
                continue
            appointment = by_step.get(exam.exam_type_id)
            steps.append(
                CaseStep(
                    exam_type_id=exam.exam_type_id,
                    name=exam_type.name,
                    position=exam.position,
                    is_required=exam.is_required,
                    status=exam.status,
                    attempt=exam.attempt,
                    can_book=(
                        appointment is None
                        and exam.status in BOOKABLE_STEP_STATUSES
                        and case.status in OPEN_CASE_STATUSES
                    ),
                    appointment=appointment,
                    attempts=attempts[exam.exam_type_id],
                )
            )
        steps.sort(key=lambda step: (step.position, step.exam_type_id))
        return steps, others

    @staticmethod
    def _attempt(exam: Examination, exam_type: ExamType, stress: StressTest | None, *, results: bool) -> AttemptRead:
        view = AttemptRead(
            examination_id=exam.id,
            attempt=exam.attempt,
            is_current=exam.is_current,
            status=exam.status,
            performed_at=exam.performed_at,
        )
        if not results:
            return view
        view.result = exam.result
        view.findings = exam.findings
        view.indicators = indicator_views(exam_type.result_template, exam.indicators or {})
        view.stress_test = StressTestRead.model_validate(stress) if stress is not None else None
        return view

    async def _release(self, appointment: Appointment, slot: Slot | None, actor: User) -> None:
        appointment.cancelled_at = self.clock.now()
        appointment.updated_by = actor.id
        await self.status.change(
            appointment,
            entity_type="appointment",
            to_status=AppointmentStatus.CANCELLED,
            transitions=APPOINTMENT_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )
        if slot is not None and slot.status is SlotStatus.BOOKED:
            slot.updated_by = actor.id
            await self.status.change(
                slot,
                entity_type="slot",
                to_status=SlotStatus.FREE,
                transitions=SLOT_TRANSITIONS,
                actor=actor.role,
                actor_id=actor.id,
            )

    async def _move_case(self, case: MedicalCase, to: CaseStatus, actor: Actor, actor_id: int | None) -> None:
        await self.status.change(
            case,
            entity_type="case",
            to_status=to,
            transitions=CASE_TRANSITIONS,
            actor=actor,
            actor_id=actor_id,
        )


def indicator_views(template: list[dict[str, Any]], values: dict[str, Any]) -> list[IndicatorRead]:
    """Values in the order of the result form; keys that left the form go last."""
    fields = {field["key"]: field for field in template}
    keys = [key for key in fields if key in values] + [key for key in values if key not in fields]
    return [
        IndicatorRead(
            key=key,
            label=fields.get(key, {}).get("label", key),
            unit=fields.get(key, {}).get("unit"),
            value=values[key],
        )
        for key in keys
    ]
