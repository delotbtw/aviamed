"""The working place of the demo seed: the application services wired to one session and a settable clock.

Every step of the demo story takes its own desk, as an HTTP request takes its own session.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app import composition
from app.cases.service import CaseService
from app.certificates.service import CertificateService
from app.conclusions.service import ConclusionService
from app.core.config import Settings
from app.core.local_time import LocalCalendar
from app.core.rbac import Role
from app.core.security import PasswordHasher
from app.core.uow import SqlAlchemyUnitOfWork
from app.examinations.service import ExaminationService
from app.models.enums import ProgramCode
from app.models.user import User
from app.repositories.medical import MedicalCaseRepository
from app.repositories.schedule import AppointmentRepository, RouteStepRepository, SlotRepository
from app.repositories.user import UserRepository
from app.roster.service import RosterService
from app.schedule.attendance import AttendanceService
from app.schedule.booking import BookingService
from app.users.approval import AthleteCardService
from app.users.registration import AthleteSelfRegistrationService


@dataclass(frozen=True)
class DemoLogin:
    role: Role
    email: str
    password: str
    created: bool


@dataclass
class DemoPeople:
    logins: list[DemoLogin] = field(default_factory=list)
    admin: User | None = None
    registrar: User | None = None
    director: User | None = None
    sports_doctor: User | None = None
    doctors: dict[str, list[User]] = field(default_factory=dict)  # by specialty name
    coaches: dict[str, tuple[User, int]] = field(default_factory=dict)  # email -> (account, sport id)
    athletes: dict[str, User] = field(default_factory=dict)  # by email


class DemoClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def set(self, moment: datetime) -> None:
        self._now = moment


def _stamp_with(clock: DemoClock) -> Callable:
    """Rows written by the services carry the time of the story, not the time of seeding."""

    def before_flush(session: Session, context, instances) -> None:
        now = clock.now()
        for row in session.new:
            for column in ("created_at", "updated_at", "changed_at"):
                if column in row.__table__.columns:
                    setattr(row, column, now)
        for row in session.dirty:
            if "updated_at" in row.__table__.columns and session.is_modified(row):
                row.updated_at = now

    return before_flush


class DemoDesk:
    def __init__(
        self,
        session: AsyncSession,
        clock: DemoClock,
        calendar: LocalCalendar,
        settings: Settings,
        hasher: PasswordHasher,
    ) -> None:
        self.session = session
        self.clock = clock
        self.calendar = calendar
        self.settings = settings
        self.uow = SqlAlchemyUnitOfWork(session)
        self.users = UserRepository(session)
        self.slots = SlotRepository(session)
        self.appointments = AppointmentRepository(session)
        self.cases = MedicalCaseRepository(session)
        self.status = composition.get_status_changer(session)
        self.audit = composition.get_audit_service(composition.get_audit_repo(session))
        self.accounts = composition.get_account_creator(self.users, hasher, self.uow)
        self.references = composition.get_reference_validator(session, self.users)

    def case_service(self, program: ProgramCode = ProgramCode.SHORT) -> CaseService:
        settings = self.settings.model_copy(update={"route_program": program.value})
        return composition.get_case_service(
            self.session, self.uow, self.users, self.status, self.audit, self.clock, settings
        )

    def registration(self) -> AthleteSelfRegistrationService:
        return composition.get_athlete_self_registration_service(
            self.session,
            self.uow,
            self.accounts,
            self.references,
            self.status,
            self.audit,
            self.clock,
            self.settings,
            self.case_service(),
        )

    def cards(self, program: ProgramCode = ProgramCode.SHORT) -> AthleteCardService:
        return composition.get_athlete_card_service(
            self.session,
            self.uow,
            self.users,
            self.references,
            self.status,
            self.audit,
            self.clock,
            self.case_service(program),
        )

    def roster(self) -> RosterService:
        return composition.get_roster_service(self.session, self.uow, self.audit, self.settings)

    def booking(self) -> BookingService:
        steps = RouteStepRepository(self.session)
        policy = composition.get_booking_policy(
            self.users, self.appointments, self.cases, steps, self.clock, self.settings
        )
        return composition.get_booking_service(
            self.uow,
            self.users,
            self.slots,
            self.appointments,
            steps,
            policy,
            self.status,
            self.audit,
            self.clock,
            self.settings,
        )

    def attendance(self) -> AttendanceService:
        return composition.get_attendance_service(
            self.uow,
            self.users,
            self.slots,
            self.appointments,
            self.cases,
            self.status,
            self.audit,
            self.clock,
            self.calendar,
            self.settings,
        )

    def examinations(self) -> ExaminationService:
        return composition.get_examination_service(
            self.session,
            self.uow,
            self.users,
            self.case_service(),
            self.status,
            self.audit,
            self.clock,
            self.settings,
        )

    def certificates(self) -> CertificateService:
        return composition.get_certificate_service(
            self.session, self.uow, self.status, self.audit, self.clock, self.calendar, self.settings
        )

    def conclusions(self) -> ConclusionService:
        return composition.get_conclusion_service(
            self.session,
            self.uow,
            self.users,
            self.status,
            self.audit,
            self.clock,
            self.calendar,
            self.settings,
        )


class DemoStage:
    """Opens desks and tells the time of the story: days are counted from the real today."""

    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        calendar: LocalCalendar,
        now: datetime,
        settings: Settings,
        hasher: PasswordHasher,
    ) -> None:
        self.sessions = sessions
        self.calendar = calendar
        self.today: date = calendar.day_of(now)
        self.clock = DemoClock(now)
        self.settings = settings
        self.hasher = hasher

    def moment(self, days: int, at: str = "00:00") -> datetime:
        return self.calendar.at(self.today + timedelta(days=days), time.fromisoformat(at))

    @asynccontextmanager
    async def desk(self) -> AsyncIterator[DemoDesk]:
        async with self.sessions() as session:
            event.listen(session.sync_session, "before_flush", _stamp_with(self.clock))
            yield DemoDesk(session, self.clock, self.calendar, self.settings, self.hasher)
