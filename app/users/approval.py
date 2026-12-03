"""Athlete list, card, approval and application form for the staff (and the athlete's own data)."""

from typing import Any

from app.audit.service import AuditService
from app.cases.service import CaseService
from app.core.clock import Clock
from app.core.crypto import identity_fingerprint, lab_fingerprint
from app.core.exceptions import Conflict, NotFound, PermissionDenied
from app.core.names import full_name
from app.core.rbac import Action, Role, Scope, scope_for
from app.core.uow import UnitOfWork
from app.models.enums import ApprovalStatus
from app.models.system import Consent
from app.models.user import AthleteProfile, User
from app.repositories.system import ConsentRepository
from app.repositories.user import AthleteProfileRepository, CoachProfileRepository, UserRepository
from app.services.status import APPROVAL_TRANSITIONS, StatusChanger
from app.users.accounts import ReferenceValidator
from app.users.registration import is_minor
from app.users.schemas import AthleteCard, AthleteCardUpdate, AthleteListItem, AthletesQuery, CoachHint
from app.users.service import CONSENT_TYPE

ALREADY_APPROVED = "Athlete is already approved"
ATHLETE_NOT_FOUND = "Athlete not found"

_USER_FIELDS = ("last_name", "first_name", "middle_name", "phone")
_PROFILE_FIELDS = (
    "birth_date",
    "sex",
    "sport_id",
    "faculty",
    "branch",
    "course",
    "study_group",
    "training_stage",
    "registry_number",
    "lab_code",
    "health_group",
)


def _require(action: Action, actor: User) -> Scope:
    scope = scope_for(action, actor.role)
    if scope is None:
        raise PermissionDenied
    return scope


class AthleteCardService:
    """Lock order: users (athlete) -> athlete_profiles -> coach_roster; approval then inserts a new case."""

    def __init__(
        self,
        uow: UnitOfWork,
        users: UserRepository,
        athletes: AthleteProfileRepository,
        coaches: CoachProfileRepository,
        consents: ConsentRepository,
        references: ReferenceValidator,
        status: StatusChanger,
        audit: AuditService,
        clock: Clock,
        cases: CaseService,
    ) -> None:
        self.uow = uow
        self.users = users
        self.athletes = athletes
        self.coaches = coaches
        self.consents = consents
        self.references = references
        self.status = status
        self.audit = audit
        self.clock = clock
        self.cases = cases

    async def list_athletes(self, actor: User, query: AthletesQuery) -> list[AthleteListItem]:
        if _require(Action.ATHLETE_CARD_VIEW, actor) is Scope.OWN:
            raise PermissionDenied
        rows = await self.athletes.search(
            query.search, pending_only=query.pending_only, limit=query.limit, offset=query.offset
        )
        return [AthleteListItem.model_validate(row) for row in rows]

    async def card(self, actor: User, athlete_id: int) -> AthleteCard:
        scope = _require(Action.ATHLETE_CARD_VIEW, actor)
        own_id = actor.id if scope is Scope.OWN else None
        return await self._card(athlete_id, own_id=own_id, medical=scope is not Scope.READ)

    async def application(self, actor: User, athlete_id: int) -> AthleteCard:
        """Data of the printed form; the health group is not part of it."""
        own_id = actor.id if _require(Action.APPLICATION_PRINT, actor) is Scope.OWN else None
        card = await self._card(athlete_id, own_id=own_id, medical=True)
        return card.model_copy(update={"health_group": None})

    async def update_card(self, actor: User, athlete_id: int, data: AthleteCardUpdate, ip: str | None = None) -> None:
        _require(Action.ATHLETE_CARD_EDIT, actor)
        changes = data.model_dump(exclude_unset=True)
        user, profile = await self._locked(athlete_id)
        if changes.get("sport_id") is not None:
            await self.references.sport(changes["sport_id"])
        if "consent_paper_number" in changes:
            await self._set_paper_consent(actor, athlete_id, data, ip)

        for field in _USER_FIELDS:
            if field in changes:
                setattr(user, field, changes[field])
        for field in _PROFILE_FIELDS:
            if field in changes:
                setattr(profile, field, changes[field])
        if "lab_code" in changes:
            profile.lab_code_hash = lab_fingerprint(data.lab_code) if data.lab_code else None
        profile.identity_hash = self._fingerprint(user, profile)
        await self.audit.log(
            user_id=actor.id, action="athlete_card_update", entity_type="user", entity_id=athlete_id, ip=ip
        )
        await self.uow.commit()

    async def coach_hints(self, actor: User, athlete_id: int) -> list[CoachHint]:
        """Coaches whose list holds this pending athlete (matched by the recomputed fingerprint)."""
        _require(Action.ATHLETE_APPROVE, actor)
        record = await self._record(athlete_id)
        user, profile = record.User, record.AthleteProfile
        if profile.approval_status is not ApprovalStatus.PENDING:
            return []
        return [
            CoachHint(coach_id=c.id, coach_name=full_name(c.last_name, c.first_name, c.middle_name))
            for c in await self.athletes.roster_coaches(self._fingerprint(user, profile))
        ]

    async def approve(self, actor: User, athlete_id: int, coach_id: int, ip: str | None = None) -> None:
        _require(Action.ATHLETE_APPROVE, actor)
        user, profile = await self._locked(athlete_id)
        if profile.approval_status is not ApprovalStatus.PENDING:
            raise Conflict(ALREADY_APPROVED)
        await self.references.coach(coach_id)

        profile.identity_hash = self._fingerprint(user, profile)
        if not await self.athletes.has_roster_link(athlete_id):
            for row in await self.athletes.lock_unlinked_roster(profile.identity_hash, coach_id=coach_id):
                row.athlete_id = athlete_id
                row.updated_by = actor.id
                break  # unique per coach and fingerprint
        profile.coach_id = coach_id
        coach = await self.coaches.get(coach_id)
        if coach is not None and coach.sport_id is not None:
            profile.sport_id = coach.sport_id
        profile.approved_by = actor.id
        profile.approved_at = self.clock.now()
        await self.status.change(
            profile,
            entity_type="athlete_profile",
            to_status=ApprovalStatus.APPROVED,
            transitions=APPROVAL_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )
        await self.cases.open_for(athlete_id, actor, ip)
        await self.audit.log(
            user_id=actor.id, action="athlete_approve", entity_type="user", entity_id=athlete_id, ip=ip
        )
        await self.uow.commit()

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _fingerprint(user: User, profile: AthleteProfile) -> str:
        return identity_fingerprint(user.last_name, user.first_name, user.middle_name, profile.birth_date)

    async def _locked(self, athlete_id: int) -> tuple[User, AthleteProfile]:
        user = await self.users.get_for_update(athlete_id)  # the same lock a booking takes
        if user is None or user.role is not Role.ATHLETE:
            raise NotFound(ATHLETE_NOT_FOUND)
        profile = await self.athletes.get_for_update(athlete_id)
        if profile is None:
            raise NotFound(ATHLETE_NOT_FOUND)
        return user, profile

    async def _record(self, athlete_id: int, *, own_id: int | None = None) -> Any:
        record = await self.athletes.find_record(athlete_id, own_id=own_id)
        if record is None:
            raise NotFound(ATHLETE_NOT_FOUND)
        return record

    async def _card(self, athlete_id: int, *, own_id: int | None, medical: bool) -> AthleteCard:
        record = await self._record(athlete_id, own_id=own_id)
        user, profile, coach = record.User, record.AthleteProfile, record.coach
        consent = await self.consents.active_for(athlete_id, CONSENT_TYPE)
        return AthleteCard(
            id=user.id,
            email=user.email,
            last_name=user.last_name,
            first_name=user.first_name,
            middle_name=user.middle_name,
            phone=user.phone,
            is_active=user.is_active,
            birth_date=profile.birth_date,
            is_minor=is_minor(profile.birth_date, self.clock.now().date()),
            sex=profile.sex,
            sport_id=profile.sport_id,
            sport_name=record.sport_name,
            coach_id=profile.coach_id,
            coach_name=full_name(coach.last_name, coach.first_name, coach.middle_name) if coach else None,
            faculty=profile.faculty,
            branch=profile.branch,
            course=profile.course,
            study_group=profile.study_group,
            training_stage=profile.training_stage,
            registry_number=profile.registry_number,
            lab_code=profile.lab_code if medical else None,
            health_group=profile.health_group if medical else None,
            approval_status=profile.approval_status,
            approved_at=profile.approved_at,
            consent_paper_number=consent.paper_number if consent else None,
            consent_signed_at=consent.signed_at if consent else None,
            consent_accepted_at=consent.accepted_at if consent else None,
            consent_text_version=consent.text_version if consent else None,
            representative_name=consent.representative_name if consent else None,
        )

    async def _set_paper_consent(self, actor: User, athlete_id: int, data: AthleteCardUpdate, ip: str | None) -> None:
        number, signed_at = data.consent_paper_number, data.consent_signed_at
        consent = await self.consents.active_for(athlete_id, CONSENT_TYPE)
        current = (consent.paper_number, consent.signed_at) if consent else (None, None)
        if (number, signed_at) == current:
            return
        if number is not None and number != current[0]:
            if await self.consents.paper_number_taken(CONSENT_TYPE, number):
                raise Conflict("Consent paper number is already used")
        action = "consent_update"
        if consent is None:
            consent = Consent(user_id=athlete_id, consent_type=CONSENT_TYPE, created_by=actor.id)
            action = "consent_create"
        consent.paper_number, consent.signed_at, consent.updated_by = number, signed_at, actor.id
        try:
            await self.consents.save(consent)
        except Conflict:
            await self.uow.rollback()
            raise
        await self.audit.log(user_id=actor.id, action=action, entity_type="consent", entity_id=consent.id, ip=ip)
