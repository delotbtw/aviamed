"""Public self-registration of an athlete: account, profile, consent and the match with coaches' lists."""

import secrets
from datetime import date

from app.audit.service import AuditService
from app.cases.service import CaseService
from app.core.clock import Clock
from app.core.crypto import identity_fingerprint, lab_fingerprint
from app.core.exceptions import Conflict, InvalidInput
from app.core.rbac import Role
from app.core.uow import UnitOfWork
from app.core.validators import normalize_email
from app.models.enums import ApprovalStatus
from app.models.system import Consent
from app.models.user import AthleteProfile, User
from app.repositories.system import ConsentRepository
from app.repositories.user import AthleteProfileRepository, CoachProfileRepository
from app.services.status import APPROVAL_TRANSITIONS, SYSTEM, StatusChanger
from app.users.accounts import AccountCreator, ReferenceValidator
from app.users.external import ExternalProfile
from app.users.schemas import AthleteExternalRegistration, AthleteSelfRegistration
from app.users.service import CONSENT_TYPE

CONSENT_TEXT_VERSION = "2026-12"
ADULT_AGE = 18
CONSENT_REQUIRED = "Consent is required"
REPRESENTATIVE_REQUIRED = "Representative name is required for a person under 18"


def is_minor(birth_date: date, today: date) -> bool:
    age = today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))
    return age < ADULT_AGE


class AthleteSelfRegistrationService:
    """One transaction. Found on exactly one coach's list -> approved at once, otherwise pending."""

    def __init__(
        self,
        uow: UnitOfWork,
        accounts: AccountCreator,
        references: ReferenceValidator,
        athletes: AthleteProfileRepository,
        coaches: CoachProfileRepository,
        consents: ConsentRepository,
        status: StatusChanger,
        audit: AuditService,
        clock: Clock,
        cases: CaseService,
        reserved_emails: frozenset[str] = frozenset(),
    ) -> None:
        self.uow = uow
        self.accounts = accounts
        self.references = references
        self.athletes = athletes
        self.coaches = coaches
        self.consents = consents
        self.status = status
        self.audit = audit
        self.clock = clock
        self.cases = cases
        self.reserved_emails = reserved_emails

    async def register(
        self,
        data: AthleteSelfRegistration | AthleteExternalRegistration,
        external: ExternalProfile | None = None,
        ip: str | None = None,
    ) -> User:
        """With `external` the personal and study data come from it only and the password is random."""
        if external is not None:
            person, password = external, secrets.token_urlsafe(32)
        elif isinstance(data, AthleteSelfRegistration):
            person, password = data, data.password
        else:
            raise InvalidInput("Personal data is required")
        now = self.clock.now()
        minor = is_minor(person.birth_date, now.date())
        if not data.consent:
            raise InvalidInput(CONSENT_REQUIRED)
        if minor and data.representative_name is None:
            raise InvalidInput(REPRESENTATIVE_REQUIRED)
        await self.references.sport(data.sport_id)
        # Addresses of the university accounts: taken through the form, they would lock their owners out.
        if external is None and normalize_email(person.email) in self.reserved_emails:
            raise Conflict("Email is already registered")

        middle_name = person.middle_name or None
        user = await self.accounts.create(
            email=normalize_email(person.email),
            password=password,
            role=Role.ATHLETE,
            last_name=person.last_name,
            first_name=person.first_name,
            middle_name=middle_name,
            phone=data.phone,
        )
        identity = identity_fingerprint(person.last_name, person.first_name, middle_name, person.birth_date)
        profile = AthleteProfile(
            user_id=user.id,
            birth_date=person.birth_date,
            identity_hash=identity,
            sex=data.sex,
            sport_id=data.sport_id,
            faculty=person.faculty,
            branch=data.branch,
            course=person.course,
            study_group=person.study_group,
            lab_code=data.lab_code,
            lab_code_hash=lab_fingerprint(data.lab_code) if data.lab_code else None,
            approval_status=ApprovalStatus.PENDING,
            mai_subject=external.subject if external else None,
        )
        try:
            await self.athletes.add(profile)
        except Conflict:
            await self.uow.rollback()
            raise
        consent = await self.consents.add(
            Consent(
                user_id=user.id,
                consent_type=CONSENT_TYPE,
                accepted_at=now,
                text_version=CONSENT_TEXT_VERSION,
                representative_name=data.representative_name if minor else None,
                created_by=user.id,
                updated_by=user.id,
            )
        )

        rows = await self.athletes.lock_unlinked_roster(identity)
        # asked after the lock: a parallel registration of the same person has committed by now
        if len(rows) == 1 and not await self.athletes.has_namesake(identity, user.id):
            [row] = rows
            row.athlete_id = user.id
            row.updated_by = user.id
            profile.coach_id = row.coach_id
            coach = await self.coaches.get(row.coach_id)
            if coach is not None and coach.sport_id is not None:
                profile.sport_id = coach.sport_id
            profile.approved_at = now
            await self.status.change(
                profile,
                entity_type="athlete_profile",
                to_status=ApprovalStatus.APPROVED,
                transitions=APPROVAL_TRANSITIONS,
                actor=SYSTEM,
            )
            await self.cases.open_for(user.id, user, ip)

        await self.audit.log(
            user_id=user.id, action="athlete_self_register", entity_type="user", entity_id=user.id, ip=ip
        )
        await self.audit.log(
            user_id=user.id, action="consent_create", entity_type="consent", entity_id=consent.id, ip=ip
        )
        await self.uow.commit()
        return user
