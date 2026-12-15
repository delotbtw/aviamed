"""Certificates, record numbers and the two registration journals."""

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.models.documents import (
    AdmissionJournalEntry,
    CertificateJournalEntry,
    HealthCertificate,
    RecordCounter,
)
from app.models.enums import CertificateStatus, ExamStatus
from app.models.medical import Examination, MedicalCase
from app.models.reference import ExamProgram, ExamType, Sport
from app.models.user import AthleteProfile, User
from app.repositories.base import BaseRepository, domain_errors

type JournalModel = type[CertificateJournalEntry] | type[AdmissionJournalEntry]


class CertificateRepository(BaseRepository[HealthCertificate]):
    model = HealthCertificate

    async def by_case(self, case_id: int) -> HealthCertificate | None:
        return await self.session.scalar(select(HealthCertificate).where(HealthCertificate.case_id == case_id))

    async def by_case_for_update(self, case_id: int) -> HealthCertificate | None:
        stmt = (
            select(HealthCertificate)
            .where(HealthCertificate.case_id == case_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        with domain_errors():
            return await self.session.scalar(stmt)

    async def next_number(self, year: int) -> int:
        """The counter row stays locked until commit: no two transactions get one number, a rollback leaves no gap."""
        stmt = (
            insert(RecordCounter)
            .values(year=year, last_value=1)
            .on_conflict_do_update(index_elements=["year"], set_={"last_value": RecordCounter.last_value + 1})
            .returning(RecordCounter.last_value)
        )
        with domain_errors():
            return await self.session.scalar(stmt)

    async def overview(self, statuses: tuple[CertificateStatus, ...]) -> list[Any]:
        """Certificates with the athlete's name, oldest case first."""
        stmt = (
            select(
                HealthCertificate.case_id,
                HealthCertificate.status,
                HealthCertificate.number,
                HealthCertificate.approved_at,
                HealthCertificate.updated_at,
                MedicalCase.status.label("case_status"),
                ExamProgram.name.label("program_name"),
                User.last_name,
                User.first_name,
                User.middle_name,
            )
            .join(MedicalCase, MedicalCase.id == HealthCertificate.case_id)
            .join(ExamProgram, ExamProgram.id == MedicalCase.program_id)
            .join(User, User.id == MedicalCase.athlete_id)
            .where(HealthCertificate.status.in_(statuses))
            .order_by(HealthCertificate.case_id)
        )
        return list((await self.session.execute(stmt)).all())

    async def person(self, athlete_id: int) -> Any:
        """Row (last_name, first_name, middle_name, birth_date, sex) of an athlete."""
        stmt = (
            select(User.last_name, User.first_name, User.middle_name, AthleteProfile.birth_date, AthleteProfile.sex)
            .join(AthleteProfile, AthleteProfile.user_id == User.id)
            .where(User.id == athlete_id)
        )
        return (await self.session.execute(stmt)).one()

    async def profile(self, athlete_id: int) -> Any:
        """Row (faculty, study_group, registry_number, training_stage, sport_name) of an athlete."""
        stmt = (
            select(
                AthleteProfile.faculty,
                AthleteProfile.study_group,
                AthleteProfile.registry_number,
                AthleteProfile.training_stage,
                Sport.name.label("sport_name"),
            )
            .outerjoin(Sport, Sport.id == AthleteProfile.sport_id)
            .where(AthleteProfile.user_id == athlete_id)
        )
        return (await self.session.execute(stmt)).one()

    async def completed_steps(self, case_id: int) -> list[Any]:
        """Current passed steps of the case in route order: (name, performed_at, result)."""
        stmt = (
            select(ExamType.name, Examination.performed_at, Examination.result)
            .join(ExamType, ExamType.id == Examination.exam_type_id)
            .where(Examination.case_id == case_id, Examination.is_current, Examination.status == ExamStatus.DONE)
            .order_by(Examination.position, Examination.exam_type_id)
        )
        return list((await self.session.execute(stmt)).all())


class JournalRepository(BaseRepository[CertificateJournalEntry]):
    model = CertificateJournalEntry

    async def append(self, entry: CertificateJournalEntry | AdmissionJournalEntry) -> None:
        self.session.add(entry)
        with domain_errors():
            await self.session.flush()

    async def entries(
        self, journal: JournalModel, date_from: date | None, date_to: date | None
    ) -> list[tuple[int, Any]]:
        """(ordinal number, entry): the ordinal counts the whole journal, not the chosen period."""
        numbered = select(journal.id, func.row_number().over(order_by=journal.id).label("ordinal")).subquery()
        stmt = select(numbered.c.ordinal, journal).join(numbered, numbered.c.id == journal.id)
        if date_from is not None:
            stmt = stmt.where(journal.exam_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(journal.exam_date <= date_to)
        rows = await self.session.execute(stmt.order_by(journal.id))
        return [(row[0], row[1]) for row in rows]
