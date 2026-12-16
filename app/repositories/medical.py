from typing import Any

from sqlalchemy import Select, and_, func, or_, select

from app.models.documents import HealthCertificate
from app.models.enums import AppointmentStatus, CaseStatus, CertificateStatus, ExamStatus, ProgramCode
from app.models.medical import Examination, MedicalCase, StressTest
from app.models.reference import ExamProgram, ExamProgramItem, ExamType
from app.models.schedule import Appointment, Slot
from app.models.user import User
from app.repositories.base import BaseRepository
from app.repositories.schedule import ACTIVE_APPOINTMENTS

CLOSED_CASE_STATUSES = (CaseStatus.COMPLETED, CaseStatus.CANCELLED, CaseStatus.EXPIRED)
# an approved certificate must not change under the director's signature
RESULTS_LOCKED_CASE_STATUSES = (*CLOSED_CASE_STATUSES, CaseStatus.AWAITING_CONCLUSION)


def _restricted[S: Select](
    stmt: S,
    athlete_id: int | None = None,
    participant_id: int | None = None,
    certificate: CertificateStatus | None = None,
    submitted: bool = False,
) -> S:
    """Visibility of cases: the athlete's own ones, those the doctor takes part in, or those with a certificate."""
    if submitted or certificate is not None:
        has = select(HealthCertificate.id).where(HealthCertificate.case_id == MedicalCase.id)
        if certificate is not None:
            has = has.where(HealthCertificate.status == certificate)
        stmt = stmt.where(has.exists())
    if athlete_id is not None:
        stmt = stmt.where(MedicalCase.athlete_id == athlete_id)
    if participant_id is not None:
        booked_to_him = (
            select(Appointment.id)
            .join(Slot, Slot.id == Appointment.slot_id)
            .where(
                Appointment.case_id == MedicalCase.id,
                Appointment.status.not_in((AppointmentStatus.CANCELLED, AppointmentStatus.NO_SHOW)),
                Slot.doctor_id == participant_id,
            )
            .exists()
        )
        examined_by_him = (
            select(Examination.id)
            .where(Examination.case_id == MedicalCase.id, Examination.doctor_id == participant_id)
            .exists()
        )
        stmt = stmt.where(or_(booked_to_him, examined_by_him))
    return stmt


class MedicalCaseRepository(BaseRepository[MedicalCase]):
    model = MedicalCase

    async def list_by_athlete(self, athlete_id: int) -> list[MedicalCase]:
        result = await self.session.scalars(select(MedicalCase).where(MedicalCase.athlete_id == athlete_id))
        return list(result)

    async def find(self, case_id: int, **visibility: Any) -> MedicalCase | None:
        """`visibility` is the keyword arguments of `_restricted`."""
        stmt = _restricted(select(MedicalCase).where(MedicalCase.id == case_id), **visibility)
        return await self.session.scalar(stmt)

    async def list_visible(self, *, limit: int = 100, offset: int = 0, **visibility: Any) -> list[MedicalCase]:
        stmt = _restricted(select(MedicalCase), **visibility)
        stmt = stmt.order_by(MedicalCase.id.desc()).limit(limit).offset(offset)
        return list(await self.session.scalars(stmt))

    async def active_for_athlete(self, athlete_id: int) -> MedicalCase | None:
        stmt = (
            select(MedicalCase)
            .where(MedicalCase.athlete_id == athlete_id, MedicalCase.status.not_in(CLOSED_CASE_STATUSES))
            .order_by(MedicalCase.id.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def latest_for_athlete(self, athlete_id: int) -> MedicalCase | None:
        """The newest case that was not cancelled."""
        stmt = (
            select(MedicalCase)
            .where(MedicalCase.athlete_id == athlete_id, MedicalCase.status != CaseStatus.CANCELLED)
            .order_by(MedicalCase.id.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def titles(self, case_id: int) -> Any:
        """Row (program_name, last_name, first_name, middle_name) of an existing case."""
        stmt = (
            select(ExamProgram.name.label("program_name"), User.last_name, User.first_name, User.middle_name)
            .select_from(MedicalCase)
            .join(ExamProgram, ExamProgram.id == MedicalCase.program_id)
            .join(User, User.id == MedicalCase.athlete_id)
            .where(MedicalCase.id == case_id)
        )
        return (await self.session.execute(stmt)).one()

    async def program_by_code(self, code: ProgramCode) -> ExamProgram | None:
        return await self.session.scalar(select(ExamProgram).where(ExamProgram.code == code))

    async def program_items(self, program_id: int) -> list[ExamProgramItem]:
        stmt = (
            select(ExamProgramItem)
            .where(ExamProgramItem.program_id == program_id)
            .order_by(ExamProgramItem.position, ExamProgramItem.exam_type_id)
        )
        return list(await self.session.scalars(stmt))

    async def active_appointments(self, case_id: int) -> list[tuple[Appointment, Slot]]:
        stmt = (
            select(Appointment, Slot)
            .join(Slot, Slot.id == Appointment.slot_id)
            .where(Appointment.case_id == case_id, Appointment.status.in_(ACTIVE_APPOINTMENTS))
            .order_by(Slot.start_at, Appointment.id)
        )
        return [(row.Appointment, row.Slot) for row in await self.session.execute(stmt)]


class ExaminationRepository(BaseRepository[Examination]):
    model = Examination

    async def list_by_case(self, case_id: int) -> list[Examination]:
        result = await self.session.scalars(select(Examination).where(Examination.case_id == case_id))
        return list(result)

    async def attempts(self, case_id: int) -> list[tuple[Examination, ExamType]]:
        """Every attempt of every step of the case, oldest attempt first."""
        stmt = (
            select(Examination, ExamType)
            .join(ExamType, ExamType.id == Examination.exam_type_id)
            .where(Examination.case_id == case_id)
            .order_by(Examination.exam_type_id, Examination.attempt)
        )
        return [(row.Examination, row.ExamType) for row in await self.session.execute(stmt)]

    async def required_steps_done(self, case_id: int) -> bool:
        sent_back = Examination.status == ExamStatus.ADDITIONAL  # blocks even when the step is optional
        missing = and_(Examination.is_required, Examination.status != ExamStatus.DONE)
        stmt = select(func.count().filter(Examination.is_required), func.count().filter(or_(missing, sent_back))).where(
            Examination.case_id == case_id, Examination.is_current
        )
        total, unfinished = (await self.session.execute(stmt)).one()
        return total > 0 and unfinished == 0


class StressTestRepository(BaseRepository[StressTest]):
    model = StressTest

    async def by_examinations(self, examination_ids: list[int]) -> dict[int, StressTest]:
        stmt = select(StressTest).where(StressTest.examination_id.in_(examination_ids))
        return {row.examination_id: row for row in await self.session.scalars(stmt)}
