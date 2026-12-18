"""Demo data for local development and demos. Never run automatically and never part of migrations.

Idempotent: everything is looked up by name/email first and created only if missing. The story of the athletes is
played only while they have no appointments. `DemoSeeder` runs the blocks in the order of their story time.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac import Role
from app.core.security import PasswordHasher
from app.models.reference import Sport
from app.models.user import CoachProfile, DoctorProfile, StaffProfile, User
from app.reference.catalog import (
    CARDIOLOGY,
    FUNCTIONAL_DIAGNOSTICS,
    LAB_DIAGNOSTICS,
    NEUROLOGY,
    OPHTHALMOLOGY,
    SPORT_MEDICINE,
    THERAPY,
    TRAUMATOLOGY,
    CatalogSync,
)
from app.repositories.reference import SportRepository
from app.repositories.user import (
    CoachProfileRepository,
    DoctorProfileRepository,
    StaffProfileRepository,
    UserRepository,
)
from app.seed_desk import DemoLogin, DemoPeople, DemoStage
from app.seed_journey import DemoAthletes, DemoStory
from app.seed_schedule import DemoSlots
from app.seed_story import DOMAIN, show_coach_email
from app.users.accounts import AccountCreator

DEMO_PASSWORD = "Demo12345!"  # demo only, publicly known

SPORTS = (
    "Плавание",
    "Лёгкая атлетика",
    "Бокс",
    "Борьба",
    "Футбол",
    "Баскетбол",
    "Волейбол",
    "Лыжные гонки",
    "Гимнастика",
    "Хоккей",
)
DEMO_SPORT = "Плавание"
DEMO_DOMAIN = DOMAIN  # the seed refuses a database with users outside this domain
FORMER_SPORTS_DOCTOR_EMAIL = "demo-doctor@example.com"

DEMO_EMAILS = {
    Role.ADMIN: "demo-admin@example.com",
    Role.REGISTRAR: "demo-registrar@example.com",
    Role.DOCTOR: "demo-doctor-2@example.com",
    Role.SPORTS_DOCTOR: "demo-sports-doctor@example.com",
    Role.DIRECTOR: "demo-director@example.com",
    Role.COACH: "demo-coach@example.com",
    Role.ATHLETE: "demo-athlete@example.com",
}

# (last name, first name, middle name)
type Name = tuple[str, str, str]

ADMIN_NAMES: tuple[Name, ...] = (("Громов", "Андрей", "Викторович"),)
DIRECTOR_NAME: Name = ("Директоров", "Денис", "Аркадьевич")
REGISTRAR_NAMES: tuple[Name, ...] = (
    ("Регистратова", "Раиса", "Николаевна"),
    ("Кузнецова", "Ольга", "Павловна"),
)
SPORTS_DOCTOR: tuple[Name, str] = (("Врачебный", "Виктор", "Сергеевич"), SPORT_MEDICINE)
# (name, specialty); numbered from 2, as the first doctor account belongs to the sports doctor.
DOCTORS: tuple[tuple[Name, str], ...] = (
    (("Лебедева", "Марина", "Игоревна"), THERAPY),
    (("Орлов", "Дмитрий", "Алексеевич"), TRAUMATOLOGY),
    (("Соколова", "Елена", "Борисовна"), NEUROLOGY),
    (("Белов", "Константин", "Юрьевич"), CARDIOLOGY),
    (("Фомина", "Наталья", "Андреевна"), OPHTHALMOLOGY),
    (("Егорова", "Светлана", "Ильинична"), THERAPY),
    (("Карпов", "Артур", "Львович"), FUNCTIONAL_DIAGNOSTICS),
    (("Жукова", "Вера", "Степановна"), LAB_DIAGNOSTICS),
    (("Никитина", "Олеся", "Вадимовна"), FUNCTIONAL_DIAGNOSTICS),
)
COACHES: tuple[tuple[Name, str], ...] = (
    (("Тренерова", "Татьяна", "Михайловна"), "Плавание"),
    (("Макаров", "Олег", "Петрович"), "Бокс"),
    (("Зайцева", "Ирина", "Владимировна"), "Волейбол"),
)
SHOW_COACHES: tuple[tuple[Name, str], ...] = (
    (("Дмитриев", "Павел", "Аркадьевич"), "Плавание"),
    (("Орехова", "Марина", "Валентиновна"), "Лёгкая атлетика"),
)
# Their doctors work long hours today and tomorrow.
SHORT_ROUTE_SPECIALTIES = (THERAPY, CARDIOLOGY, FUNCTIONAL_DIAGNOSTICS, LAB_DIAGNOSTICS)
WORKPLACE = "Медицинский центр МАИ"
POSITIONS = {
    Role.ADMIN: "Системный администратор",
    Role.REGISTRAR: "Медицинский регистратор",
    Role.DIRECTOR: "Директор медицинского центра",
}
_PHONE_BLOCKS = {
    Role.ADMIN: 101,
    Role.REGISTRAR: 102,
    Role.DIRECTOR: 103,
    Role.SPORTS_DOCTOR: 104,
    Role.DOCTOR: 105,
    Role.COACH: 106,
}


def demo_email(role: Role, number: int) -> str:
    """The first account of a role is in `DEMO_EMAILS`, the others are `demo-<role>-N@...` with N from 2."""
    return DEMO_EMAILS[role] if number == 1 else f"demo-{role.value}-{number}@example.com"


@dataclass
class DemoResult:
    logins: list[DemoLogin]
    slots_created: int
    appointments_created: Counter[str]


class CachedHasher:
    """Hashes each password once: all demo accounts share the (publicly known) password, Argon2 is slow."""

    def __init__(self, inner: PasswordHasher) -> None:
        self.inner = inner
        self._hashes: dict[str, str] = {}

    async def hash(self, password: str) -> str:
        if password not in self._hashes:
            self._hashes[password] = await self.inner.hash(password)
        return self._hashes[password]

    async def verify(self, password: str, password_hash: str) -> bool:
        return await self.inner.verify(password, password_hash)

    async def verify_dummy(self, password: str) -> None:
        await self.inner.verify_dummy(password)


class DemoReference:
    """Sports and the reference catalog; returns name -> id maps of sports and specialties."""

    def __init__(self, sports: SportRepository, catalog: CatalogSync) -> None:
        self.sports = sports
        self.catalog = catalog

    async def ensure(self) -> tuple[dict[str, int], dict[str, int]]:
        sport_ids = {name: (await self._sport(name)).id for name in SPORTS}
        return sport_ids, await self.catalog.ensure()

    async def _sport(self, name: str) -> Sport:
        return await self.sports.get_by_name(name) or await self.sports.add(Sport(name=name))


class DemoUsers:
    """Staff, doctors and coaches with their profiles. An existing email is left untouched ("exists")."""

    def __init__(
        self,
        accounts: AccountCreator,
        users: UserRepository,
        doctors: DoctorProfileRepository,
        coaches: CoachProfileRepository,
        staff: StaffProfileRepository,
        password: str = DEMO_PASSWORD,
    ) -> None:
        self.accounts = accounts
        self.users = users
        self.doctors = doctors
        self.coaches = coaches
        self.staff = staff
        self.password = password

    async def ensure(self, sport_ids: dict[str, int], specialty_ids: dict[str, int]) -> DemoPeople:
        people = DemoPeople()
        people.admin = await self._staff(people, Role.ADMIN, 1, ADMIN_NAMES[0])
        registrars = [await self._staff(people, Role.REGISTRAR, n, name) for n, name in enumerate(REGISTRAR_NAMES, 1)]
        people.registrar = registrars[0]
        people.director = await self._staff(people, Role.DIRECTOR, 1, DIRECTOR_NAME)
        people.sports_doctor = await self._sports_doctor(people, specialty_ids[SPORTS_DOCTOR[1]])
        for n, (name, specialty) in enumerate(DOCTORS, 2):
            doctor = await self._doctor(people, Role.DOCTOR, n, name, specialty_ids[specialty])
            people.doctors.setdefault(specialty, []).append(doctor)
        coaches = [(demo_email(Role.COACH, n), n, name, sport) for n, (name, sport) in enumerate(COACHES, 1)]
        coaches += [
            (show_coach_email(n), len(COACHES) + n, name, sport) for n, (name, sport) in enumerate(SHOW_COACHES, 1)
        ]
        for email, number, name, sport in coaches:
            coach = await self._coach(people, email, number, name, sport_ids[sport])
            people.coaches[email] = (coach, sport_ids[sport])
        return people

    async def _staff(self, people: DemoPeople, role: Role, number: int, name: Name) -> User:
        async def profile(user: User) -> None:
            await self.staff.add(StaffProfile(user_id=user.id, position=POSITIONS[role], workplace=WORKPLACE))

        return await self._get_or_create(people, role, demo_email(role, number), number, name, profile)

    async def _sports_doctor(self, people: DemoPeople, specialty_id: int) -> User:
        """A database seeded before the role split keeps this person under the old doctor email."""
        if await self.users.get_by_email(DEMO_EMAILS[Role.SPORTS_DOCTOR]) is None:
            former = await self.users.get_by_email(FORMER_SPORTS_DOCTOR_EMAIL)
            if former is not None and former.role is Role.SPORTS_DOCTOR:
                former.email = DEMO_EMAILS[Role.SPORTS_DOCTOR]
        return await self._doctor(people, Role.SPORTS_DOCTOR, 1, SPORTS_DOCTOR[0], specialty_id)

    async def _doctor(self, people: DemoPeople, role: Role, number: int, name: Name, specialty_id: int) -> User:
        async def profile(user: User) -> None:
            await self.doctors.add(DoctorProfile(user_id=user.id, specialty_id=specialty_id, cabinet=str(100 + number)))

        return await self._get_or_create(people, role, demo_email(role, number), number, name, profile)

    async def _coach(self, people: DemoPeople, email: str, number: int, name: Name, sport_id: int) -> User:
        async def profile(user: User) -> None:
            await self.coaches.add(CoachProfile(user_id=user.id, sport_id=sport_id))

        return await self._get_or_create(people, Role.COACH, email, number, name, profile)

    async def _get_or_create(
        self, people: DemoPeople, role: Role, email: str, number: int, name: Name, add_profile
    ) -> User:
        user = await self.users.get_by_email(email)
        if user is not None:
            people.logins.append(DemoLogin(role, email, self.password, created=False))
            return user
        last_name, first_name, middle_name = name
        user = await self.accounts.create(
            email=email,
            password=self.password,
            role=role,
            last_name=last_name,
            first_name=first_name,
            middle_name=middle_name,
            phone=f"+7 (900) {_PHONE_BLOCKS[role]}-00-{number:02d}",
        )
        await add_profile(user)
        people.logins.append(DemoLogin(role, email, self.password, created=True))
        return user


class DemoSeeder:
    """Staff, slots, athletes, then their story; services commit as they go. Safe to repeat."""

    def __init__(self, stage: DemoStage, catalog: Callable[[AsyncSession], CatalogSync], password: str) -> None:
        self.stage = stage
        self.catalog = catalog
        self.password = password

    async def seed(self) -> DemoResult:
        people = await self._staff()
        slots_created = await self._slots(people)
        await DemoAthletes(self.stage, self.password).ensure(people)
        appointments = await DemoStory(self.stage).play(people)
        return DemoResult(people.logins, slots_created, appointments)

    async def _staff(self) -> DemoPeople:
        self.stage.clock.set(self.stage.moment(-30, "10:00"))
        async with self.stage.desk() as desk:
            reference = DemoReference(SportRepository(desk.session), self.catalog(desk.session))
            sport_ids, specialty_ids = await reference.ensure()
            await desk.uow.commit()
            users = DemoUsers(
                desk.accounts,
                desk.users,
                DoctorProfileRepository(desk.session),
                CoachProfileRepository(desk.session),
                StaffProfileRepository(desk.session),
                self.password,
            )
            people = await users.ensure(sport_ids, specialty_ids)
            await desk.uow.commit()
        return people

    async def _slots(self, people: DemoPeople) -> int:
        self.stage.clock.set(self.stage.moment(-15, "10:00"))
        doctor_ids = [doctor.id for group in people.doctors.values() for doctor in group]
        long_day_ids = {d.id for name in SHORT_ROUTE_SPECIALTIES for d in people.doctors.get(name, [])}
        async with self.stage.desk() as desk:
            slots = DemoSlots(desk.uow, desk.slots, desk.status, desk.audit, desk.calendar)
            return await slots.ensure(self.stage.today, people.admin.id, sorted(doctor_ids), long_day_ids)
