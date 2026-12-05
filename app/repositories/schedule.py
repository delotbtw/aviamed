from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Select, and_, exists, func, literal, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.rbac import Role
from app.models.enums import AppointmentStatus, CaseStatus, ExamStatus, SlotStatus
from app.models.medical import Examination, MedicalCase
from app.models.reference import ExamType, Specialty
from app.models.schedule import Appointment, Slot
from app.models.user import AthleteProfile, DoctorProfile, User
from app.repositories.base import BaseRepository, domain_errors, violated_constraint
from app.schedule.exceptions import SlotOverlap, SlotTaken, StepAlreadyBooked

OVERLAP_CONSTRAINT = "ex_slots_no_overlap"
ACTIVE_SLOT_INDEX = "uq_appointments_slot_active"
ACTIVE_STEP_INDEX = "uq_appointments_step_active"
ACTIVE_APPOINTMENTS = (AppointmentStatus.BOOKED, AppointmentStatus.ARRIVED)
OPEN_CASE_STATUSES = (CaseStatus.REGISTERED, CaseStatus.IN_PROGRESS)
BOOKABLE_STEP_STATUSES = (ExamStatus.PENDING, ExamStatus.ADDITIONAL)
_SLOT_FOR_NO_KEY_UPDATE = {"key_share": True}


class SlotRepository(BaseRepository[Slot]):
    model = Slot

    async def get_locked(self, slot_id: int, *, doctor_id: int | None = None) -> Slot | None:
        """FOR NO KEY UPDATE by id; `doctor_id` restricts the row to one doctor's slots (the foreign one is not read).

        Re-reads the row after the wait (populate_existing), so the caller sees the status committed by the winner.
        """
        stmt = select(Slot).where(Slot.id == slot_id)
        if doctor_id is not None:
            stmt = stmt.where(Slot.doctor_id == doctor_id)
        stmt = stmt.with_for_update(**_SLOT_FOR_NO_KEY_UPDATE).execution_options(populate_existing=True)
        with domain_errors():
            return await self.session.scalar(stmt)

    async def overlapping(self, doctor_id: int, start_at: datetime, end_at: datetime) -> list[Slot]:
        """Slots of the doctor (any status) intersecting [start_at, end_at)."""
        stmt = (
            select(Slot)
            .where(Slot.doctor_id == doctor_id, Slot.start_at < end_at, Slot.end_at > start_at)
            .order_by(Slot.start_at)
        )
        return list(await self.session.scalars(stmt))

    async def free_between(self, start_at: datetime, end_at: datetime) -> list[Slot]:
        """Free slots of all doctors starting in [start_at, end_at), chronologically (demo seed)."""
        stmt = (
            select(Slot)
            .where(Slot.status == SlotStatus.FREE, Slot.start_at >= start_at, Slot.start_at < end_at)
            .order_by(Slot.start_at, Slot.doctor_id, Slot.id)
        )
        return list(await self.session.scalars(stmt))

    async def add_many(self, slots: list[Slot]) -> list[Slot]:
        """Insert the slots; the exclusion constraint has the last word on overlaps (SlotOverlap). Caller rolls back."""
        self.session.add_all(slots)
        await self.flush()
        return slots

    async def flush(self) -> None:
        """Write pending slot changes; an overlap refused by the database becomes SlotOverlap."""
        try:
            with domain_errors():
                await self.session.flush()
        except IntegrityError as e:
            if violated_constraint(e) != OVERLAP_CONSTRAINT:
                raise
            raise SlotOverlap from None

    async def has_appointments(self, slot_id: int) -> bool:
        """Any appointment of the slot, cancelled ones included (they are history and keep the slot)."""
        stmt = select(Appointment.id).where(Appointment.slot_id == slot_id).limit(1)
        return await self.session.scalar(stmt) is not None


class AppointmentRepository(BaseRepository[Appointment]):
    model = Appointment

    async def add(self, obj: Appointment) -> Appointment:
        """Insert; the partial unique indexes are the last word on double booking of a slot (SlotTaken) or of a
        route step (StepAlreadyBooked). The caller rolls back."""
        try:
            return await super().add(obj)
        except IntegrityError as e:
            constraint = violated_constraint(e)
            if constraint == ACTIVE_SLOT_INDEX:
                raise SlotTaken from None
            if constraint == ACTIVE_STEP_INDEX:
                raise StepAlreadyBooked from None
            raise

    async def has_active_step(self, case_id: int, exam_type_id: int) -> bool:
        stmt = (
            select(Appointment.id)
            .where(
                Appointment.case_id == case_id,
                Appointment.exam_type_id == exam_type_id,
                Appointment.status.in_(ACTIVE_APPOINTMENTS),
            )
            .limit(1)
        )
        return await self.session.scalar(stmt) is not None

    async def find(self, appointment_id: int, *, athlete_id: int | None = None) -> Appointment | None:
        """Unlocked read. With `athlete_id` the query itself is restricted to that athlete's rows: a foreign
        appointment is never loaded, so it cannot leak."""
        stmt = select(Appointment).where(Appointment.id == appointment_id)
        if athlete_id is not None:
            stmt = stmt.where(Appointment.athlete_id == athlete_id)
        return await self.session.scalar(stmt)

    async def exists_for_athletes(self, athlete_ids: list[int]) -> bool:
        """Any appointment (any status) of the given athletes (demo seed idempotency)."""
        stmt = select(Appointment.id).where(Appointment.athlete_id.in_(athlete_ids)).limit(1)
        return await self.session.scalar(stmt) is not None

    async def count_active(self, athlete_id: int) -> int:
        stmt = select(func.count()).where(
            Appointment.athlete_id == athlete_id, Appointment.status.in_(ACTIVE_APPOINTMENTS)
        )
        return await self.session.scalar(stmt) or 0

    async def has_active_overlapping(self, athlete_id: int, start_at: datetime, end_at: datetime) -> bool:
        stmt = (
            select(Appointment.id)
            .join(Slot, Slot.id == Appointment.slot_id)
            .where(
                Appointment.athlete_id == athlete_id,
                Appointment.status.in_(ACTIVE_APPOINTMENTS),
                Slot.start_at < end_at,
                Slot.end_at > start_at,
            )
            .limit(1)
        )
        return await self.session.scalar(stmt) is not None


# --------------------------------------------------------------------------- route steps (booking side)


@dataclass(frozen=True, slots=True)
class BookingStep:
    case_id: int
    exam_type_id: int
    specialty_id: int | None
    status: ExamStatus


class RouteStepRepository:
    """What booking needs to know about the current steps of an athlete's open case."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _current_steps(athlete_id: int, case_id: int | None) -> Select:
        stmt = (
            select(Examination.case_id, Examination.exam_type_id, ExamType.specialty_id, Examination.status)
            .join(MedicalCase, MedicalCase.id == Examination.case_id)
            .join(ExamType, ExamType.id == Examination.exam_type_id)
            .where(
                MedicalCase.athlete_id == athlete_id,
                MedicalCase.status.in_(OPEN_CASE_STATUSES),
                Examination.is_current.is_(True),
            )
        )
        if case_id is not None:
            stmt = stmt.where(MedicalCase.id == case_id)
        return stmt

    async def find(self, athlete_id: int, exam_type_id: int, *, case_id: int | None = None) -> BookingStep | None:
        """The step in the newest open case that has it, whatever its status."""
        stmt = (
            self._current_steps(athlete_id, case_id)
            .where(Examination.exam_type_id == exam_type_id)
            .order_by(MedicalCase.id.desc())
            .limit(1)
        )
        row = (await self.session.execute(stmt)).first()
        return BookingStep(*row) if row else None

    async def unbooked(self, athlete_id: int, specialty_id: int, *, case_id: int | None = None) -> list[BookingStep]:
        """Steps of one specialty that still wait for an appointment."""
        booked = exists().where(
            Appointment.case_id == Examination.case_id,
            Appointment.exam_type_id == Examination.exam_type_id,
            Appointment.status.in_(ACTIVE_APPOINTMENTS),
        )
        stmt = (
            self._current_steps(athlete_id, case_id)
            .where(ExamType.specialty_id == specialty_id, Examination.status.in_(BOOKABLE_STEP_STATUSES), ~booked)
            .order_by(Examination.position, Examination.id)
        )
        return [BookingStep(*row) for row in (await self.session.execute(stmt)).all()]

    async def lock_status(self, case_id: int, exam_type_id: int) -> ExamStatus | None:
        """FOR NO KEY UPDATE on the current attempt of the step; returns its status."""
        stmt = (
            select(Examination.status)
            .where(
                Examination.case_id == case_id,
                Examination.exam_type_id == exam_type_id,
                Examination.is_current.is_(True),
            )
            .with_for_update(**_SLOT_FOR_NO_KEY_UPDATE)
        )
        with domain_errors():
            return await self.session.scalar(stmt)

    async def doctor_specialty(self, doctor_id: int) -> int | None:
        stmt = select(DoctorProfile.specialty_id).where(DoctorProfile.user_id == doctor_id)
        return await self.session.scalar(stmt)

    async def free_slot_ids(self, specialty_id: int, start_at: datetime) -> list[int]:
        """Unlocked candidates: free slots of active doctors of the specialty starting exactly at `start_at`."""
        stmt = (
            select(Slot.id)
            .join(User, User.id == Slot.doctor_id)
            .join(DoctorProfile, DoctorProfile.user_id == Slot.doctor_id)
            .where(
                Slot.status == SlotStatus.FREE,
                Slot.start_at == start_at,
                User.is_active.is_(True),
                User.role == Role.DOCTOR,
                DoctorProfile.specialty_id == specialty_id,
            )
            .order_by(Slot.id)
        )
        return list(await self.session.scalars(stmt))


# --------------------------------------------------------------------------- read side (list projections)


@dataclass(frozen=True, slots=True)
class SlotCriteria:
    slot_id: int | None = None
    doctor_id: int | None = None
    specialty_id: int | None = None
    status: SlotStatus | None = None
    starts_after: datetime | None = None  # exclusive
    starts_from: datetime | None = None  # inclusive
    starts_before: datetime | None = None  # exclusive
    starts_until: datetime | None = None  # inclusive
    after: tuple[datetime, int] | None = None  # (start_at, id) of the last row already shown


@dataclass(frozen=True, slots=True)
class AppointmentCriteria:
    appointment_id: int | None = None
    athlete_id: int | None = None
    doctor_id: int | None = None
    status: AppointmentStatus | None = None
    starts_from: datetime | None = None  # inclusive
    starts_before: datetime | None = None  # exclusive
    ends_from: datetime | None = None  # inclusive: end_at >= ends_from
    newest_first: bool = False  # history lists; upcoming ones go in chronological order


@dataclass(frozen=True, slots=True)
class AthleteMatch:
    id: int
    last_name: str
    first_name: str
    middle_name: str | None
    birth_date: date


class ScheduleReadRepository:
    """Joined projections for the lists. Rows are plain `Row` objects with labelled columns; no business rules."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _slot_columns(doctor: Any) -> list[Any]:
        return [
            Slot.id,
            Slot.doctor_id,
            Slot.start_at,
            Slot.end_at,
            Slot.status,
            doctor.last_name.label("doctor_last_name"),
            doctor.first_name.label("doctor_first_name"),
            doctor.middle_name.label("doctor_middle_name"),
            doctor.is_active.label("doctor_active"),
            Specialty.name.label("specialty"),
            DoctorProfile.cabinet,
        ]

    @staticmethod
    def _filter_slots(stmt: Select, c: SlotCriteria) -> Select:
        if c.slot_id is not None:
            stmt = stmt.where(Slot.id == c.slot_id)
        if c.doctor_id is not None:
            stmt = stmt.where(Slot.doctor_id == c.doctor_id)
        if c.specialty_id is not None:
            stmt = stmt.where(DoctorProfile.specialty_id == c.specialty_id)
        if c.status is not None:
            stmt = stmt.where(Slot.status == c.status)
        if c.starts_after is not None:
            stmt = stmt.where(Slot.start_at > c.starts_after)
        if c.starts_from is not None:
            stmt = stmt.where(Slot.start_at >= c.starts_from)
        if c.starts_before is not None:
            stmt = stmt.where(Slot.start_at < c.starts_before)
        if c.starts_until is not None:
            stmt = stmt.where(Slot.start_at <= c.starts_until)
        if c.after is not None:
            stmt = stmt.where(tuple_(Slot.start_at, Slot.id) > tuple_(*c.after))
        return stmt

    async def free_slots(self, c: SlotCriteria, *, limit: int, offset: int) -> list[Any]:
        """Single read path of the free-slot list (a cache would sit behind this method)."""
        doctor = aliased(User)
        stmt = (
            select(*self._slot_columns(doctor))
            .join(doctor, doctor.id == Slot.doctor_id)
            .join(DoctorProfile, DoctorProfile.user_id == Slot.doctor_id)
            .join(Specialty, Specialty.id == DoctorProfile.specialty_id)
            # Rendered as a literal so that the planner can match the partial index ix_slots_free_start_at.
            .where(
                Slot.status == literal(SlotStatus.FREE.value, literal_execute=True),
                doctor.is_active.is_(True),
                doctor.role == Role.DOCTOR,
            )
        )
        stmt = self._filter_slots(stmt, c).order_by(Slot.start_at, Slot.id).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).all())

    async def free_times(self, c: SlotCriteria, *, limit: int, offset: int) -> list[datetime]:
        """Distinct start times of the free slots; nothing about who receives at that time."""
        doctor = aliased(User)
        stmt = (
            select(Slot.start_at)
            .join(doctor, doctor.id == Slot.doctor_id)
            .join(DoctorProfile, DoctorProfile.user_id == Slot.doctor_id)
            .where(
                Slot.status == literal(SlotStatus.FREE.value, literal_execute=True),
                doctor.is_active.is_(True),
                doctor.role == Role.DOCTOR,
            )
            .distinct()
        )
        stmt = self._filter_slots(stmt, c).order_by(Slot.start_at).limit(limit).offset(offset)
        return list(await self.session.scalars(stmt))

    async def managed_slots(self, c: SlotCriteria, *, limit: int, offset: int) -> list[Any]:
        """Slots of any status with the active appointment (if any) and the athlete's name."""
        doctor, athlete = aliased(User), aliased(User)
        record = aliased(Appointment)
        stmt = (
            select(
                *self._slot_columns(doctor),
                exists().where(record.slot_id == Slot.id).label("has_records"),
                Appointment.id.label("appointment_id"),
                Appointment.status.label("appointment_status"),
                athlete.last_name.label("athlete_last_name"),
                athlete.first_name.label("athlete_first_name"),
                athlete.middle_name.label("athlete_middle_name"),
            )
            .join(doctor, doctor.id == Slot.doctor_id)
            .join(DoctorProfile, DoctorProfile.user_id == Slot.doctor_id)
            .join(Specialty, Specialty.id == DoctorProfile.specialty_id)
            .outerjoin(
                Appointment,
                and_(Appointment.slot_id == Slot.id, Appointment.status != AppointmentStatus.CANCELLED),
            )
            .outerjoin(athlete, athlete.id == Appointment.athlete_id)
        )
        stmt = self._filter_slots(stmt, c).order_by(Slot.start_at, Slot.id).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).all())

    async def appointments(self, c: AppointmentCriteria, *, limit: int, offset: int) -> list[Any]:
        doctor, athlete = aliased(User), aliased(User)
        stmt = (
            select(
                Appointment.id,
                Appointment.status,
                Appointment.slot_id,
                Appointment.athlete_id,
                Appointment.case_id,
                Appointment.exam_type_id,
                ExamType.name.label("exam_name"),
                Appointment.cancelled_at,
                Slot.start_at,
                Slot.end_at,
                doctor.last_name.label("doctor_last_name"),
                doctor.first_name.label("doctor_first_name"),
                doctor.middle_name.label("doctor_middle_name"),
                doctor.is_active.label("doctor_active"),
                Specialty.name.label("specialty"),
                DoctorProfile.cabinet,
                athlete.last_name.label("athlete_last_name"),
                athlete.first_name.label("athlete_first_name"),
                athlete.middle_name.label("athlete_middle_name"),
            )
            .join(Slot, Slot.id == Appointment.slot_id)
            .join(doctor, doctor.id == Slot.doctor_id)
            .join(DoctorProfile, DoctorProfile.user_id == Slot.doctor_id)
            .join(Specialty, Specialty.id == DoctorProfile.specialty_id)
            .join(athlete, athlete.id == Appointment.athlete_id)
            .outerjoin(ExamType, ExamType.id == Appointment.exam_type_id)
        )
        if c.appointment_id is not None:
            stmt = stmt.where(Appointment.id == c.appointment_id)
        if c.athlete_id is not None:
            stmt = stmt.where(Appointment.athlete_id == c.athlete_id)
        if c.doctor_id is not None:
            stmt = stmt.where(Slot.doctor_id == c.doctor_id)
        if c.status is not None:
            stmt = stmt.where(Appointment.status == c.status)
        if c.starts_from is not None:
            stmt = stmt.where(Slot.start_at >= c.starts_from)
        if c.starts_before is not None:
            stmt = stmt.where(Slot.start_at < c.starts_before)
        if c.ends_from is not None:
            stmt = stmt.where(Slot.end_at >= c.ends_from)
        order = (Slot.start_at.desc(), Appointment.id.desc()) if c.newest_first else (Slot.start_at, Appointment.id)
        stmt = stmt.order_by(*order).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).all())

    async def active_doctors(self) -> list[Any]:
        """Doctors that take appointments, for the filter selects: id, name parts, specialty, cabinet."""
        doctor = aliased(User)
        stmt = (
            select(
                doctor.id,
                doctor.last_name.label("doctor_last_name"),
                doctor.first_name.label("doctor_first_name"),
                doctor.middle_name.label("doctor_middle_name"),
                DoctorProfile.specialty_id,
                Specialty.name.label("specialty"),
                DoctorProfile.cabinet,
            )
            .join(DoctorProfile, DoctorProfile.user_id == doctor.id)
            .join(Specialty, Specialty.id == DoctorProfile.specialty_id)
            .where(doctor.role == Role.DOCTOR, doctor.is_active.is_(True))
            .order_by(doctor.last_name, doctor.first_name, doctor.id)
        )
        return list((await self.session.execute(stmt)).all())

    async def search_athletes(self, surname_prefix: str, limit: int) -> list[AthleteMatch]:
        """Active athletes whose surname starts with the prefix (case-insensitive)."""
        escaped = surname_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = (
            select(User.id, User.last_name, User.first_name, User.middle_name, AthleteProfile.birth_date)
            .join(AthleteProfile, AthleteProfile.user_id == User.id)
            .where(
                User.role == Role.ATHLETE, User.is_active.is_(True), User.last_name.ilike(escaped + "%", escape="\\")
            )
            .order_by(User.last_name, User.first_name, User.id)
            .limit(limit)
        )
        return [AthleteMatch(*row) for row in (await self.session.execute(stmt)).all()]

    async def find_athlete(self, athlete_id: int) -> AthleteMatch | None:
        """One active athlete by id (for showing a chosen name)."""
        stmt = (
            select(User.id, User.last_name, User.first_name, User.middle_name, AthleteProfile.birth_date)
            .join(AthleteProfile, AthleteProfile.user_id == User.id)
            .where(User.id == athlete_id, User.role == Role.ATHLETE, User.is_active.is_(True))
        )
        row = (await self.session.execute(stmt)).first()
        return AthleteMatch(*row) if row else None
