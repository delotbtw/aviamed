from datetime import timedelta

from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import InvalidInput, NotFound
from app.core.rbac import Role
from app.models.enums import ApprovalStatus, ExamStatus, SlotStatus
from app.models.schedule import Slot
from app.repositories.medical import MedicalCaseRepository
from app.repositories.schedule import (
    BOOKABLE_STEP_STATUSES,
    OPEN_CASE_STATUSES,
    AppointmentRepository,
    BookingStep,
    RouteStepRepository,
)
from app.repositories.user import UserRepository
from app.schedule.exceptions import (
    ATHLETE_OVERLAP,
    DOCTOR_NOT_ACTIVE,
    SLOT_CLOSED,
    SLOT_STARTED,
    SLOT_TOO_FAR,
    STEP_NOT_OPEN,
    TOO_MANY_ACTIVE,
    AppointmentConflict,
    AthleteNotApproved,
    SlotTaken,
    SlotUnavailable,
    StepAlreadyBooked,
)

BOOKABLE_CASE_STATUSES = frozenset(OPEN_CASE_STATUSES)
STEP_NOT_FOUND = "Route step not found"
STEP_FOR_DOCTOR = "exam_type_id must be a route step of the athlete that this doctor examines"
STEP_AMBIGUOUS = "exam_type_id is required: several route steps suit this doctor"


class BookingPolicy:
    """What must hold for a booking. Every check reads state, so the caller runs them under its row locks."""

    def __init__(
        self,
        users: UserRepository,
        appointments: AppointmentRepository,
        cases: MedicalCaseRepository,
        steps: RouteStepRepository,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self.users = users
        self.appointments = appointments
        self.cases = cases
        self.steps = steps
        self.clock = clock
        self.settings = settings

    async def check_slot(self, slot: Slot) -> None:
        now = self.clock.now()
        if slot.status is SlotStatus.BOOKED:
            raise SlotTaken
        if slot.status is SlotStatus.CLOSED:
            raise SlotUnavailable(SLOT_CLOSED)
        if slot.start_at <= now:
            raise SlotUnavailable(SLOT_STARTED)
        if slot.start_at > now + timedelta(days=self.settings.schedule_horizon_days):
            raise SlotUnavailable(SLOT_TOO_FAR)
        if not await self.users.is_active(slot.doctor_id) or not await self.users.has_role(slot.doctor_id, Role.DOCTOR):
            raise SlotUnavailable(DOCTOR_NOT_ACTIVE)

    async def check_approved(self, athlete_id: int) -> None:
        """Run under the athlete's row lock: the approval takes the same lock."""
        if await self.users.approval_status(athlete_id) is not ApprovalStatus.APPROVED:
            raise AthleteNotApproved

    async def check_case(self, case_id: int, athlete_id: int) -> None:
        """Locks the case row (the last lock in the order) and checks it is an open case of this athlete."""
        case = await self.cases.get_for_update(case_id)
        if case is None or case.athlete_id != athlete_id or case.status not in BOOKABLE_CASE_STATUSES:
            raise InvalidInput("case_id must point at an open case of the athlete")

    async def open_step(self, athlete_id: int, exam_type_id: int) -> BookingStep:
        """The athlete's step that can be booked now (read under the athlete's row lock)."""
        step = await self.steps.find(athlete_id, exam_type_id)
        if step is None:
            raise NotFound(STEP_NOT_FOUND)
        await self._require_bookable(step, step.status)
        return step

    async def step_for_slot(
        self, athlete_id: int, slot: Slot, exam_type_id: int | None, case_id: int | None
    ) -> BookingStep | None:
        """Which route step a booking by slot id belongs to; None when the athlete has none for this doctor."""
        specialty_id = await self.steps.doctor_specialty(slot.doctor_id)
        if exam_type_id is not None:
            step = await self.steps.find(athlete_id, exam_type_id, case_id=case_id)
            if step is None or step.specialty_id != specialty_id:
                raise InvalidInput(STEP_FOR_DOCTOR)
            return step
        if specialty_id is None:
            return None
        suitable = await self.steps.unbooked(athlete_id, specialty_id, case_id=case_id)
        if len(suitable) > 1:
            raise InvalidInput(STEP_AMBIGUOUS)
        return suitable[0] if suitable else None

    async def check_step(self, step: BookingStep, athlete_id: int) -> None:
        """Locks the case, then the step, and checks the step still waits for an appointment."""
        await self.check_case(step.case_id, athlete_id)
        await self._require_bookable(step, await self.steps.lock_status(step.case_id, step.exam_type_id))

    async def _require_bookable(self, step: BookingStep, status: ExamStatus | None) -> None:
        if status not in BOOKABLE_STEP_STATUSES:
            raise AppointmentConflict(STEP_NOT_OPEN)
        if await self.appointments.has_active_step(step.case_id, step.exam_type_id):
            raise StepAlreadyBooked

    async def check_athlete_capacity(self, athlete_id: int, slot: Slot) -> None:
        if await self.appointments.has_active_overlapping(athlete_id, slot.start_at, slot.end_at):
            raise AppointmentConflict(ATHLETE_OVERLAP)
        if await self.appointments.count_active(athlete_id) >= self.settings.max_active_appointments:
            raise AppointmentConflict(TOO_MANY_ACTIVE)
