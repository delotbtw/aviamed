"""Composition root: builds feature services and injects their collaborators (repositories, Redis, hasher, ...).

Routers and page handlers import the `*Dep` annotations from here; services never construct their own dependencies.
"""

from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.audit.service import AuditJournal, AuditService
from app.auth.guest import GuestSignIn
from app.auth.rate_limit import AttemptLimiter, IpLimiter, RedisAttemptLimiter, RedisIpLimiter
from app.auth.service import AuthService
from app.auth.tokens import TokenBlacklist, TokenService
from app.cases.service import CaseService
from app.certificates.service import CertificateBuilder, CertificateService
from app.conclusions.service import ConclusionService
from app.core.deps import (
    AccessTokensDep,
    CalendarDep,
    ClockDep,
    RedisDep,
    SessionDep,
    SettingsDep,
    UnitOfWorkDep,
    UserRepoDep,
)
from app.core.rbac import Role
from app.core.security import Argon2PasswordHasher, PasswordHasher
from app.documents.renderer import DocumentRenderer
from app.documents.service import DocumentService
from app.examinations.lab import LabService
from app.examinations.service import AttemptRecorder, ExaminationService
from app.mai.provider import DEMO_STUDENTS, DemoMaiProvider
from app.mai.service import MaiService, RegistrationTickets
from app.repositories.conclusions import ConclusionRepository
from app.repositories.documents import CertificateRepository, JournalRepository
from app.repositories.examinations import ResultRepository
from app.repositories.external_identity import ExternalIdentityRepository
from app.repositories.medical import ExaminationRepository, MedicalCaseRepository, StressTestRepository
from app.repositories.reference import SpecialtyRepository, SportRepository
from app.repositories.roster import CoachRosterRepository
from app.repositories.schedule import (
    AppointmentRepository,
    RouteStepRepository,
    ScheduleReadRepository,
    SlotRepository,
)
from app.repositories.system import (
    AuditLogRepository,
    ConsentRepository,
    RefreshTokenRepository,
    StatusHistoryRepository,
)
from app.repositories.user import (
    AthleteProfileRepository,
    CoachProfileRepository,
    DoctorProfileRepository,
    StaffProfileRepository,
)
from app.roster.service import RosterService
from app.roster.team import TeamSheetService
from app.schedule.attendance import AttendanceService
from app.schedule.booking import BookingService
from app.schedule.planning import SlotPlanner
from app.schedule.policy import BookingPolicy
from app.schedule.queries import ScheduleDirectory, ScheduleQueryService
from app.schedule.slots import SlotService
from app.services.status import StatusChanger
from app.users.accounts import AccountCreator, ReferenceValidator
from app.users.approval import AthleteCardService
from app.users.profiles import CoachProfileCreator, DoctorProfileCreator, ProfileCreator, StaffProfileCreator
from app.users.registration import AthleteSelfRegistrationService
from app.users.service import AccountLifecycleService, AthleteRegistrationService, UserService

# --------------------------------------------------------------------------- infrastructure


@lru_cache
def get_password_hasher() -> PasswordHasher:
    """Cached: the argon2 dummy hash is computed once."""
    return Argon2PasswordHasher()


HasherDep = Annotated[PasswordHasher, Depends(get_password_hasher)]


def get_audit_repo(session: SessionDep) -> AuditLogRepository:
    return AuditLogRepository(session)


AuditRepoDep = Annotated[AuditLogRepository, Depends(get_audit_repo)]


def get_audit_service(repo: AuditRepoDep) -> AuditService:
    return AuditService(repo)


AuditDep = Annotated[AuditService, Depends(get_audit_service)]


def get_audit_journal(uow: UnitOfWorkDep, repo: AuditRepoDep) -> AuditJournal:
    return AuditJournal(uow, repo)


AuditJournalDep = Annotated[AuditJournal, Depends(get_audit_journal)]


def get_guest_sign_in(users: UserRepoDep, access_tokens: AccessTokensDep, journal: AuditJournalDep) -> GuestSignIn:
    return GuestSignIn(users, access_tokens, journal)


GuestSignInDep = Annotated[GuestSignIn, Depends(get_guest_sign_in)]


def get_status_changer(session: SessionDep) -> StatusChanger:
    return StatusChanger(StatusHistoryRepository(session))


StatusChangerDep = Annotated[StatusChanger, Depends(get_status_changer)]


# --------------------------------------------------------------------------- cases


def get_case_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> CaseService:
    examinations = ExaminationRepository(session)
    certificates = CertificateRepository(session)
    return CaseService(
        uow,
        users,
        MedicalCaseRepository(session),
        examinations,
        StressTestRepository(session),
        SlotRepository(session),
        AppointmentRepository(session),
        status_changer,
        audit,
        clock,
        settings,
        certificates,
        CertificateBuilder(certificates, examinations, status_changer),
    )


CaseServiceDep = Annotated[CaseService, Depends(get_case_service)]

# --------------------------------------------------------------------------- certificates, decisions, printed forms


def get_certificate_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    calendar: CalendarDep,
    settings: SettingsDep,
) -> CertificateService:
    return CertificateService(
        uow,
        CertificateRepository(session),
        MedicalCaseRepository(session),
        ExaminationRepository(session),
        ResultRepository(session),
        status_changer,
        audit,
        clock,
        calendar,
        settings,
    )


def get_conclusion_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    calendar: CalendarDep,
    settings: SettingsDep,
) -> ConclusionService:
    return ConclusionService(
        uow,
        users,
        MedicalCaseRepository(session),
        ExaminationRepository(session),
        CertificateRepository(session),
        ConclusionRepository(session),
        JournalRepository(session),
        status_changer,
        audit,
        clock,
        calendar,
        settings,
    )


def get_team_sheet_service(session: SessionDep, clock: ClockDep, calendar: CalendarDep) -> TeamSheetService:
    return TeamSheetService(CoachRosterRepository(session), clock, calendar)


TeamSheetDep = Annotated[TeamSheetService, Depends(get_team_sheet_service)]


@lru_cache
def get_document_renderer() -> DocumentRenderer:
    return DocumentRenderer()


def get_document_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    team: TeamSheetDep,
    renderer: Annotated[DocumentRenderer, Depends(get_document_renderer)],
    audit: AuditDep,
    clock: ClockDep,
    calendar: CalendarDep,
    settings: SettingsDep,
) -> DocumentService:
    return DocumentService(
        uow,
        MedicalCaseRepository(session),
        CertificateRepository(session),
        ConclusionRepository(session),
        team,
        renderer,
        audit,
        clock,
        calendar,
        settings,
    )


CertificateServiceDep = Annotated[CertificateService, Depends(get_certificate_service)]
ConclusionServiceDep = Annotated[ConclusionService, Depends(get_conclusion_service)]
DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]

# --------------------------------------------------------------------------- examinations


def get_examination_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> ExaminationService:
    results = ResultRepository(session)
    return ExaminationService(
        uow,
        users,
        results,
        MedicalCaseRepository(session),
        StressTestRepository(session),
        SlotRepository(session),
        AppointmentRepository(session),
        AthleteProfileRepository(session),
        AttemptRecorder(results, status_changer, clock),
        cases,
        audit,
        settings,
    )


def get_lab_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> LabService:
    results = ResultRepository(session)
    return LabService(
        uow,
        users,
        results,
        MedicalCaseRepository(session),
        SlotRepository(session),
        AppointmentRepository(session),
        AttemptRecorder(results, status_changer, clock),
        cases,
        audit,
        settings,
    )


ExaminationServiceDep = Annotated[ExaminationService, Depends(get_examination_service)]
LabServiceDep = Annotated[LabService, Depends(get_lab_service)]

# --------------------------------------------------------------------------- auth


def get_token_service(
    session: SessionDep, redis: RedisDep, settings: SettingsDep, access_tokens: AccessTokensDep
) -> TokenService:
    return TokenService(
        RefreshTokenRepository(session),
        TokenBlacklist(redis),
        access_tokens,
        refresh_ttl_days=settings.refresh_token_ttl_days,
    )


TokenServiceDep = Annotated[TokenService, Depends(get_token_service)]


def get_attempt_limiter(redis: RedisDep, settings: SettingsDep) -> AttemptLimiter:
    return RedisAttemptLimiter(
        redis,
        max_attempts=settings.login_max_attempts,
        max_attempts_ip=settings.login_max_attempts_ip,
        window_s=settings.login_window_s,
    )


def get_auth_service(
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    tokens: TokenServiceDep,
    limiter: Annotated[AttemptLimiter, Depends(get_attempt_limiter)],
    hasher: HasherDep,
    audit: AuditDep,
) -> AuthService:
    return AuthService(uow, users, tokens, limiter, hasher, audit)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]

# --------------------------------------------------------------------------- users


def get_account_creator(users: UserRepoDep, hasher: HasherDep, uow: UnitOfWorkDep) -> AccountCreator:
    return AccountCreator(users, hasher, uow)


def get_reference_validator(session: SessionDep, users: UserRepoDep) -> ReferenceValidator:
    return ReferenceValidator(SportRepository(session), SpecialtyRepository(session), users)


AccountCreatorDep = Annotated[AccountCreator, Depends(get_account_creator)]
ReferenceValidatorDep = Annotated[ReferenceValidator, Depends(get_reference_validator)]


def get_profile_creators(session: SessionDep, references: ReferenceValidatorDep) -> dict[Role, ProfileCreator]:
    staff = StaffProfileCreator(StaffProfileRepository(session))
    doctor = DoctorProfileCreator(DoctorProfileRepository(session), references)
    return {
        Role.DOCTOR: doctor,
        Role.SPORTS_DOCTOR: doctor,
        Role.COACH: CoachProfileCreator(CoachProfileRepository(session), references),
        Role.REGISTRAR: staff,
        Role.DIRECTOR: staff,
        Role.ADMIN: staff,
    }


def get_user_service(
    uow: UnitOfWorkDep,
    accounts: AccountCreatorDep,
    profile_creators: Annotated[dict[Role, ProfileCreator], Depends(get_profile_creators)],
    audit: AuditDep,
) -> UserService:
    return UserService(uow, accounts, profile_creators, audit)


def get_athlete_registration_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    accounts: AccountCreatorDep,
    references: ReferenceValidatorDep,
    audit: AuditDep,
    cases: CaseServiceDep,
) -> AthleteRegistrationService:
    return AthleteRegistrationService(
        uow, accounts, references, AthleteProfileRepository(session), ConsentRepository(session), audit, cases
    )


def get_account_lifecycle_service(
    uow: UnitOfWorkDep, users: UserRepoDep, tokens: TokenServiceDep, audit: AuditDep
) -> AccountLifecycleService:
    return AccountLifecycleService(uow, users, tokens, audit)


UserServiceDep = Annotated[UserService, Depends(get_user_service)]
AthleteRegistrationDep = Annotated[AthleteRegistrationService, Depends(get_athlete_registration_service)]
AccountLifecycleDep = Annotated[AccountLifecycleService, Depends(get_account_lifecycle_service)]

# --------------------------------------------------------------------------- schedule


def get_slot_planner(settings: SettingsDep, clock: ClockDep) -> SlotPlanner:
    return SlotPlanner(settings, clock)


def get_slot_repo(session: SessionDep) -> SlotRepository:
    return SlotRepository(session)


def get_appointment_repo(session: SessionDep) -> AppointmentRepository:
    return AppointmentRepository(session)


def get_case_repo(session: SessionDep) -> MedicalCaseRepository:
    return MedicalCaseRepository(session)


def get_route_step_repo(session: SessionDep) -> RouteStepRepository:
    return RouteStepRepository(session)


SlotRepoDep = Annotated[SlotRepository, Depends(get_slot_repo)]
AppointmentRepoDep = Annotated[AppointmentRepository, Depends(get_appointment_repo)]
CaseRepoDep = Annotated[MedicalCaseRepository, Depends(get_case_repo)]
RouteStepRepoDep = Annotated[RouteStepRepository, Depends(get_route_step_repo)]


def get_slot_service(
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    slots: SlotRepoDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    planner: Annotated[SlotPlanner, Depends(get_slot_planner)],
    clock: ClockDep,
    settings: SettingsDep,
) -> SlotService:
    return SlotService(uow, users, slots, status_changer, audit, planner, clock, settings)


def get_booking_policy(
    users: UserRepoDep,
    appointments: AppointmentRepoDep,
    cases: CaseRepoDep,
    steps: RouteStepRepoDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> BookingPolicy:
    return BookingPolicy(users, appointments, cases, steps, clock, settings)


def get_booking_service(
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    slots: SlotRepoDep,
    appointments: AppointmentRepoDep,
    steps: RouteStepRepoDep,
    policy: Annotated[BookingPolicy, Depends(get_booking_policy)],
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> BookingService:
    return BookingService(uow, users, slots, appointments, steps, policy, status_changer, audit, clock, settings)


def get_attendance_service(
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    slots: SlotRepoDep,
    appointments: AppointmentRepoDep,
    cases: CaseRepoDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    calendar: CalendarDep,
    settings: SettingsDep,
) -> AttendanceService:
    return AttendanceService(uow, users, slots, appointments, cases, status_changer, audit, clock, calendar, settings)


def get_schedule_reader(session: SessionDep) -> ScheduleReadRepository:
    return ScheduleReadRepository(session)


ScheduleReaderDep = Annotated[ScheduleReadRepository, Depends(get_schedule_reader)]


def get_schedule_queries(
    reader: ScheduleReaderDep, steps: RouteStepRepoDep, clock: ClockDep, calendar: CalendarDep, settings: SettingsDep
) -> ScheduleQueryService:
    return ScheduleQueryService(reader, steps, clock, calendar, settings)


def get_schedule_directory(reader: ScheduleReaderDep) -> ScheduleDirectory:
    return ScheduleDirectory(reader)


SlotServiceDep = Annotated[SlotService, Depends(get_slot_service)]
BookingServiceDep = Annotated[BookingService, Depends(get_booking_service)]
AttendanceServiceDep = Annotated[AttendanceService, Depends(get_attendance_service)]
ScheduleQueriesDep = Annotated[ScheduleQueryService, Depends(get_schedule_queries)]
ScheduleDirectoryDep = Annotated[ScheduleDirectory, Depends(get_schedule_directory)]

# --------------------------------------------------------------------------- self-registration, athlete cards, rosters


def get_athlete_self_registration_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    accounts: AccountCreatorDep,
    references: ReferenceValidatorDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    settings: SettingsDep,
    cases: CaseServiceDep,
) -> AthleteSelfRegistrationService:
    university = DEMO_STUDENTS if settings.mai_login != "off" else ()
    return AthleteSelfRegistrationService(
        uow,
        accounts,
        references,
        AthleteProfileRepository(session),
        CoachProfileRepository(session),
        ConsentRepository(session),
        status_changer,
        audit,
        clock,
        cases,
        reserved_emails=frozenset(student.email for student in university),
    )


def get_athlete_card_service(
    session: SessionDep,
    uow: UnitOfWorkDep,
    users: UserRepoDep,
    references: ReferenceValidatorDep,
    status_changer: StatusChangerDep,
    audit: AuditDep,
    clock: ClockDep,
    cases: CaseServiceDep,
) -> AthleteCardService:
    return AthleteCardService(
        uow,
        users,
        AthleteProfileRepository(session),
        CoachProfileRepository(session),
        ConsentRepository(session),
        references,
        status_changer,
        audit,
        clock,
        cases,
    )


def get_roster_service(
    session: SessionDep, uow: UnitOfWorkDep, audit: AuditDep, settings: SettingsDep
) -> RosterService:
    return RosterService(uow, CoachRosterRepository(session), audit, settings)


def get_register_limiter(redis: RedisDep, settings: SettingsDep) -> IpLimiter:
    return RedisIpLimiter(
        redis,
        scope="register",
        max_attempts=settings.register_max_attempts_ip,
        window_s=settings.public_limit_window_s,
    )


AthleteSelfRegistrationDep = Annotated[AthleteSelfRegistrationService, Depends(get_athlete_self_registration_service)]
AthleteCardDep = Annotated[AthleteCardService, Depends(get_athlete_card_service)]
RosterServiceDep = Annotated[RosterService, Depends(get_roster_service)]
RegisterLimiterDep = Annotated[IpLimiter, Depends(get_register_limiter)]

# --------------------------------------------------------------------------- university account sign-in


def get_mai_service(session: SessionDep, redis: RedisDep, auth: AuthServiceDep, settings: SettingsDep) -> MaiService:
    demo_limiter = RedisIpLimiter(
        redis,
        scope="mai_demo",
        max_attempts=settings.mai_demo_max_attempts_ip,
        window_s=settings.public_limit_window_s,
    )
    return MaiService(
        DemoMaiProvider(redis),
        RegistrationTickets(redis),
        ExternalIdentityRepository(session),
        auth,
        demo_limiter,
        enabled=settings.mai_login != "off",
    )


MaiServiceDep = Annotated[MaiService, Depends(get_mai_service)]
