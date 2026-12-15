from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError

from app.models.enums import CaseStatus
from app.models.medical import Conclusion, MedicalCase
from app.models.reference import Sport
from app.models.roster import CoachRoster
from app.models.user import AthleteProfile, CoachProfile, User
from app.repositories.base import BaseRepository, domain_errors, violated_constraint

DUPLICATE_CONSTRAINT = "uq_coach_roster_coach_id_identity_hash"


def _not_in_any_list():
    return ~exists().where(CoachRoster.athlete_id == AthleteProfile.user_id)


class CoachRosterRepository(BaseRepository[CoachRoster]):
    model = CoachRoster

    async def list_for_coach(self, coach_id: int) -> list[CoachRoster]:
        return list(await self.session.scalars(select(CoachRoster).where(CoachRoster.coach_id == coach_id)))

    async def ward_clearance(self, coach_id: int) -> list[Any]:
        """The coach's athletes with their cases, newest first; nothing medical beyond the decision and its term."""
        stmt = (
            select(
                AthleteProfile.user_id.label("athlete_id"),
                User.last_name,
                User.first_name,
                User.middle_name,
                AthleteProfile.identity_hash,
                MedicalCase.status.label("case_status"),
                Conclusion.decision,
                Conclusion.valid_until,
            )
            .join(User, User.id == AthleteProfile.user_id)
            .outerjoin(
                MedicalCase,
                (MedicalCase.athlete_id == AthleteProfile.user_id) & (MedicalCase.status != CaseStatus.CANCELLED),
            )
            .outerjoin(Conclusion, Conclusion.case_id == MedicalCase.id)
            .where(AthleteProfile.coach_id == coach_id)
            .order_by(AthleteProfile.user_id, MedicalCase.id.desc())
        )
        return list((await self.session.execute(stmt)).all())

    async def sport_name(self, coach_id: int) -> str | None:
        stmt = select(Sport.name).join(CoachProfile, CoachProfile.sport_id == Sport.id)
        return await self.session.scalar(stmt.where(CoachProfile.user_id == coach_id))

    async def linkable_athlete_id(self, coach_id: int, identity_hash: str) -> int | None:
        """The coach's own, not yet listed athlete with this fingerprint; None unless there is exactly one."""
        stmt = (
            select(AthleteProfile.user_id)
            .where(
                AthleteProfile.coach_id == coach_id,
                AthleteProfile.identity_hash == identity_hash,
                _not_in_any_list(),
            )
            .limit(2)
        )
        ids = list(await self.session.scalars(stmt))
        return ids[0] if len(ids) == 1 else None

    async def add_unique(self, row: CoachRoster) -> bool:
        """False if the coach already lists this person; the savepoint keeps the transaction usable."""
        try:
            with domain_errors():
                async with self.session.begin_nested():
                    self.session.add(row)
        except IntegrityError as e:
            if violated_constraint(e) != DUPLICATE_CONSTRAINT:
                raise
            return False
        return True
