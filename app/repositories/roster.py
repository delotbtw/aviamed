from dataclasses import dataclass
from datetime import date

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError

from app.models.roster import CoachRoster
from app.models.user import AthleteProfile, User
from app.repositories.base import BaseRepository, domain_errors, violated_constraint

DUPLICATE_CONSTRAINT = "uq_coach_roster_coach_id_identity_hash"


@dataclass(frozen=True)
class Ward:
    """The only columns of an athlete a coach's list reads."""

    last_name: str
    first_name: str
    middle_name: str | None
    birth_date: date
    study_group: str | None
    identity_hash: str | None


def _not_in_any_list():
    return ~exists().where(CoachRoster.athlete_id == AthleteProfile.user_id)


class CoachRosterRepository(BaseRepository[CoachRoster]):
    model = CoachRoster

    async def list_for_coach(self, coach_id: int) -> list[CoachRoster]:
        return list(await self.session.scalars(select(CoachRoster).where(CoachRoster.coach_id == coach_id)))

    async def unlisted_wards(self, coach_id: int) -> list[Ward]:
        """Athletes assigned to the coach who are not linked to a row of any list."""
        stmt = (
            select(
                User.last_name,
                User.first_name,
                User.middle_name,
                AthleteProfile.birth_date,
                AthleteProfile.study_group,
                AthleteProfile.identity_hash,
            )
            .join(AthleteProfile, AthleteProfile.user_id == User.id)
            .where(AthleteProfile.coach_id == coach_id, _not_in_any_list())
        )
        return [Ward(*row) for row in await self.session.execute(stmt)]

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
