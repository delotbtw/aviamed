"""Queries of result entry: the doctor's own appointments, route step attempts and laboratory code matches."""

from typing import Any

from sqlalchemy import Select, select

from app.core.rbac import Role
from app.models.enums import ExamKind, ExamStatus
from app.models.medical import Examination, MedicalCase
from app.models.reference import ExamType
from app.models.schedule import Appointment, Slot
from app.models.user import AthleteProfile, User
from app.repositories.base import BaseRepository, domain_errors
from app.repositories.medical import CLOSED_CASE_STATUSES
from app.repositories.schedule import ACTIVE_APPOINTMENTS, BOOKABLE_STEP_STATUSES


class ResultRepository(BaseRepository[Examination]):
    model = Examination

    async def flush(self) -> None:
        with domain_errors():
            await self.session.flush()

    async def exam_type(self, exam_type_id: int) -> ExamType | None:
        return await self.session.get(ExamType, exam_type_id)

    async def lab_exam_types(self) -> list[ExamType]:
        stmt = select(ExamType).where(ExamType.kind == ExamKind.LAB).order_by(ExamType.name, ExamType.id)
        return list(await self.session.scalars(stmt))

    async def case_id_of(self, examination_id: int) -> int | None:
        return await self.session.scalar(select(Examination.case_id).where(Examination.id == examination_id))

    async def with_type(self, examination_id: int) -> tuple[Examination, ExamType]:
        stmt = (
            select(Examination, ExamType)
            .join(ExamType, ExamType.id == Examination.exam_type_id)
            .where(Examination.id == examination_id)
        )
        row = (await self.session.execute(stmt)).one()
        return row.Examination, row.ExamType

    async def current_for_update(self, case_id: int, exam_type_id: int) -> Examination | None:
        """FOR NO KEY UPDATE on the current attempt of the step."""
        stmt = (
            select(Examination)
            .where(
                Examination.case_id == case_id,
                Examination.exam_type_id == exam_type_id,
                Examination.is_current,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        with domain_errors():
            return await self.session.scalar(stmt)

    async def doctor_appointment(self, appointment_id: int, doctor_id: int) -> Appointment | None:
        """An active route appointment on the doctor's own slot; a foreign one is never loaded."""
        stmt = (
            select(Appointment)
            .join(Slot, Slot.id == Appointment.slot_id)
            .where(
                Appointment.id == appointment_id,
                Slot.doctor_id == doctor_id,
                Appointment.status.in_(ACTIVE_APPOINTMENTS),
                Appointment.case_id.is_not(None),
                Appointment.exam_type_id.is_not(None),
            )
        )
        return await self.session.scalar(stmt)

    async def active_step_appointment(self, case_id: int, exam_type_id: int) -> Appointment | None:
        stmt = select(Appointment).where(
            Appointment.case_id == case_id,
            Appointment.exam_type_id == exam_type_id,
            Appointment.status.in_(ACTIVE_APPOINTMENTS),
        )
        return await self.session.scalar(stmt)

    @staticmethod
    def _queue(doctor_id: int) -> Select:
        return (
            select(
                Appointment.id.label("appointment_id"),
                Appointment.case_id,
                Appointment.status.label("appointment_status"),
                Slot.start_at,
                Slot.end_at,
                User.last_name,
                User.first_name,
                User.middle_name,
                ExamType.id.label("exam_type_id"),
                ExamType.name.label("exam_name"),
                ExamType.kind,
                ExamType.result_template,
                Examination.status.label("step_status"),
                Examination.attempt,
            )
            .join(Slot, Slot.id == Appointment.slot_id)
            .join(User, User.id == Appointment.athlete_id)
            .join(MedicalCase, MedicalCase.id == Appointment.case_id)
            .join(
                Examination,
                (Examination.case_id == Appointment.case_id)
                & (Examination.exam_type_id == Appointment.exam_type_id)
                & Examination.is_current,
            )
            .join(ExamType, ExamType.id == Examination.exam_type_id)
            .where(
                Slot.doctor_id == doctor_id,
                Appointment.status.in_(ACTIVE_APPOINTMENTS),
                Examination.status.in_(BOOKABLE_STEP_STATUSES),
                MedicalCase.status.not_in(CLOSED_CASE_STATUSES),
            )
        )

    async def queue(self, doctor_id: int, *, limit: int, offset: int) -> list[Any]:
        stmt = self._queue(doctor_id).order_by(Slot.start_at, Appointment.id).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).all())

    async def queue_item(self, doctor_id: int, appointment_id: int) -> Any | None:
        stmt = self._queue(doctor_id).where(Appointment.id == appointment_id)
        return (await self.session.execute(stmt)).first()

    async def lab_matches(self, lab_code_hash: str, exam_type_id: int, *, athlete_id: int | None = None) -> list[Any]:
        """Athletes with this code whose open case waits for this examination, newest case first."""
        stmt = (
            select(
                User.id.label("athlete_id"),
                User.last_name,
                User.first_name,
                User.middle_name,
                AthleteProfile.birth_date,
                MedicalCase.id.label("case_id"),
            )
            .join(AthleteProfile, AthleteProfile.user_id == User.id)
            .join(MedicalCase, MedicalCase.athlete_id == User.id)
            .join(Examination, Examination.case_id == MedicalCase.id)
            .where(
                AthleteProfile.lab_code_hash == lab_code_hash,
                User.role == Role.ATHLETE,
                User.is_active.is_(True),
                MedicalCase.status.not_in(CLOSED_CASE_STATUSES),
                Examination.exam_type_id == exam_type_id,
                Examination.is_current,
                Examination.status.in_((ExamStatus.PENDING, ExamStatus.ADDITIONAL)),
            )
            .order_by(User.last_name, User.first_name, User.id, MedicalCase.id.desc())
        )
        if athlete_id is not None:
            stmt = stmt.where(User.id == athlete_id)
        return list((await self.session.execute(stmt)).all())
