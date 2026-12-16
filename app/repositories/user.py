from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.core.exceptions import Conflict
from app.core.rbac import Role
from app.models.enums import ApprovalStatus
from app.models.reference import Sport
from app.models.roster import CoachRoster
from app.models.user import AthleteProfile, CoachProfile, DoctorProfile, StaffProfile, User
from app.repositories.base import BaseRepository, domain_errors, violated_constraint

MAI_SUBJECT_CONSTRAINT = "uq_athlete_profiles_mai_subject"


class UserRepository(BaseRepository[User]):
    model = User

    async def get_by_email(self, email: str) -> User | None:
        return await self.session.scalar(select(User).where(User.email == email))

    async def is_active(self, user_id: int) -> bool:
        """Fresh read of the flag (not the identity map)."""
        return bool(await self.session.scalar(select(User.is_active).where(User.id == user_id)))

    async def has_role(self, user_id: int, role: Role) -> bool:
        """Fresh read of the role (not the identity map)."""
        return await self.session.scalar(select(User.role).where(User.id == user_id)) == role

    async def approval_status(self, athlete_id: int) -> ApprovalStatus | None:
        stmt = select(AthleteProfile.approval_status).where(AthleteProfile.user_id == athlete_id)
        return await self.session.scalar(stmt)

    async def list_active_coaches(self) -> list[User]:
        stmt = (
            select(User)
            .where(User.role == Role.COACH, User.is_active.is_(True))
            .order_by(User.last_name, User.first_name, User.id)
        )
        return list(await self.session.scalars(stmt))


class AthleteProfileRepository(BaseRepository[AthleteProfile]):
    model = AthleteProfile

    async def add(self, obj: AthleteProfile) -> AthleteProfile:
        """A taken `mai_subject` is a Conflict; the caller rolls back."""
        try:
            return await super().add(obj)
        except IntegrityError as e:
            if violated_constraint(e) != MAI_SUBJECT_CONSTRAINT:
                raise
            raise Conflict("External account is already registered") from None

    async def search(self, text: str | None, *, pending_only: bool, limit: int, offset: int) -> list[Any]:
        """Rows for the athlete list; `text` is a part of the full name or of the study group."""
        stmt = select(
            User.id,
            User.last_name,
            User.first_name,
            User.middle_name,
            User.is_active,
            AthleteProfile.faculty,
            AthleteProfile.study_group,
            AthleteProfile.approval_status,
        ).join(AthleteProfile, AthleteProfile.user_id == User.id)
        stmt = stmt.where(User.role == Role.ATHLETE)
        if text:
            escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            full_name = func.concat_ws(" ", User.last_name, User.first_name, User.middle_name)
            stmt = stmt.where(
                or_(full_name.ilike(pattern, escape="\\"), AthleteProfile.study_group.ilike(pattern, escape="\\"))
            )
        if pending_only:
            stmt = stmt.where(AthleteProfile.approval_status == ApprovalStatus.PENDING)
        stmt = stmt.order_by(User.last_name, User.first_name, User.id).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).all())

    async def find_record(self, athlete_id: int, *, own_id: int | None = None) -> Any | None:
        """Row (User, AthleteProfile, sport_name, coach). With `own_id` a foreign athlete is never loaded."""
        coach = aliased(User, name="coach")
        stmt = (
            select(User, AthleteProfile, Sport.name.label("sport_name"), coach)
            .join(AthleteProfile, AthleteProfile.user_id == User.id)
            .outerjoin(Sport, Sport.id == AthleteProfile.sport_id)
            .outerjoin(coach, coach.id == AthleteProfile.coach_id)
            .where(User.id == athlete_id, User.role == Role.ATHLETE)
        )
        if own_id is not None:
            stmt = stmt.where(User.id == own_id)
        return (await self.session.execute(stmt)).first()

    async def lock_unlinked_roster(self, identity_hash: str, *, coach_id: int | None = None) -> list[CoachRoster]:
        """Unlinked rows of active coaches for this person, FOR UPDATE (the coaches themselves are not locked)."""
        stmt = (
            select(CoachRoster)
            .join(User, User.id == CoachRoster.coach_id)
            .where(
                CoachRoster.identity_hash == identity_hash,
                CoachRoster.athlete_id.is_(None),
                User.role == Role.COACH,
                User.is_active.is_(True),
            )
            .order_by(CoachRoster.id)
            .with_for_update(of=CoachRoster)
            .execution_options(populate_existing=True)
        )
        if coach_id is not None:
            stmt = stmt.where(CoachRoster.coach_id == coach_id)
        with domain_errors():
            return list(await self.session.scalars(stmt))

    async def has_namesake(self, identity_hash: str, athlete_id: int) -> bool:
        """Another athlete with the same full name and birth date."""
        stmt = select(AthleteProfile.user_id).where(
            AthleteProfile.identity_hash == identity_hash, AthleteProfile.user_id != athlete_id
        )
        return await self.session.scalar(stmt.limit(1)) is not None

    async def roster_coaches(self, identity_hash: str) -> list[User]:
        """Active coaches who hold an unlinked row with this fingerprint."""
        stmt = (
            select(User)
            .join(CoachRoster, CoachRoster.coach_id == User.id)
            .where(
                CoachRoster.identity_hash == identity_hash,
                CoachRoster.athlete_id.is_(None),
                User.role == Role.COACH,
                User.is_active.is_(True),
            )
            .order_by(User.last_name, User.first_name, User.id)
        )
        return list(await self.session.scalars(stmt))

    async def has_roster_link(self, athlete_id: int) -> bool:
        stmt = select(CoachRoster.id).where(CoachRoster.athlete_id == athlete_id).limit(1)
        return await self.session.scalar(stmt) is not None

    async def list_by_coach(self, coach_id: int) -> list[AthleteProfile]:
        result = await self.session.scalars(select(AthleteProfile).where(AthleteProfile.coach_id == coach_id))
        return list(result)


class DoctorProfileRepository(BaseRepository[DoctorProfile]):
    model = DoctorProfile


class CoachProfileRepository(BaseRepository[CoachProfile]):
    model = CoachProfile


class StaffProfileRepository(BaseRepository[StaffProfile]):
    model = StaffProfile
