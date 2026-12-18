"""Management commands (password comes from an env variable or a prompt, never from argv):

python -m app.cli create-admin --email ...      # ADMIN_PASSWORD
python -m app.cli seed-reference                # specialties, examination types, route programs
python -m app.cli seed-demo                     # DEMO_PASSWORD (optional), demo data only
python -m app.cli seed-demo --reset             # erase everything and seed again (same guards)
"""

import argparse
import asyncio
import getpass
import os
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from functools import partial

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

import app.models  # noqa: F401  (register all mappers)
from app.core.clock import SystemClock
from app.core.config import get_settings
from app.core.db import Database
from app.core.exceptions import Conflict
from app.core.local_time import LocalCalendar
from app.core.rbac import Role
from app.core.security import Argon2PasswordHasher
from app.core.uow import SqlAlchemyUnitOfWork
from app.core.validators import check_password_policy, normalize_email
from app.models import Base
from app.models.user import StaffProfile, User
from app.reference.catalog import CatalogSync
from app.repositories.reference import (
    ExamProgramItemRepository,
    ExamProgramRepository,
    ExamTypeRepository,
    SpecialtyRepository,
)
from app.repositories.user import StaffProfileRepository, UserRepository
from app.seed import (
    DEMO_DOMAIN,
    DEMO_EMAILS,
    DEMO_PASSWORD,
    CachedHasher,
    DemoLogin,
    DemoResult,
    DemoSeeder,
)
from app.seed_desk import DemoStage
from app.seed_story import SHOW_LAPTOPS, SHOW_PER_LAPTOP
from app.users.accounts import AccountCreator

ATHLETES_SHOWN = 3


async def run_with_database[T](action: Callable[[Database], Awaitable[T]]) -> T:
    """Composition root for commands: own Database, disposed at the end."""
    db = Database(get_settings().database_url)
    try:
        return await action(db)
    finally:
        await db.dispose()


def _read_password() -> str:
    password = os.environ.get("ADMIN_PASSWORD")
    if password:
        return password
    if not sys.stdin.isatty():
        raise SystemExit("Set ADMIN_PASSWORD or run the command in a terminal")
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise SystemExit("Passwords do not match")
    return password


async def create_admin(db: Database, email: str, password: str, last_name: str, first_name: str) -> None:
    async with db.sessions() as session:
        accounts = AccountCreator(UserRepository(session), Argon2PasswordHasher(), SqlAlchemyUnitOfWork(session))
        user = await accounts.create(
            email=email,
            password=password,
            role=Role.ADMIN,
            last_name=last_name,
            first_name=first_name,
            middle_name=None,
            phone=None,
        )
        await StaffProfileRepository(session).add(StaffProfile(user_id=user.id))
        await session.commit()


def _catalog(session: AsyncSession) -> CatalogSync:
    return CatalogSync(
        SpecialtyRepository(session),
        ExamTypeRepository(session),
        ExamProgramRepository(session),
        ExamProgramItemRepository(session),
    )


async def seed_reference(db: Database) -> None:
    async with db.sessions() as session:
        await _catalog(session).ensure()
        await session.commit()


class ForeignDatabase(Exception):
    """The database holds real (non-demo) users."""


class UnknownDatabase(Exception):
    """The database is not empty and was not made by the demo seed."""


Connectable = AsyncSession | AsyncConnection


async def _has_foreign_users(source: Connectable) -> bool:
    foreign = select(func.count()).select_from(User).where(~User.email.like(f"%@{DEMO_DOMAIN}"))
    return bool(await source.scalar(foreign))


async def _play_demo(sessions: Callable[[], AsyncSession], password: str) -> DemoResult:
    """Composition root of the demo seed. The demo route is the short one whatever the settings say."""
    settings = get_settings().model_copy(update={"route_program": "short"})
    stage = DemoStage(
        sessions,
        LocalCalendar(settings.schedule_timezone),
        SystemClock().now(),
        settings,
        CachedHasher(Argon2PasswordHasher()),
    )
    return await DemoSeeder(stage, _catalog, password).seed()


async def seed_demo_full(db: Database, password: str = DEMO_PASSWORD) -> DemoResult:
    async with db.sessions() as session:
        if await _has_foreign_users(session):
            raise ForeignDatabase
    return await _play_demo(db.sessions, password)


async def seed_demo(db: Database, password: str = DEMO_PASSWORD) -> list[DemoLogin]:
    return (await seed_demo_full(db, password)).logins


async def reset_demo(db: Database, password: str = DEMO_PASSWORD, *, including_foreign: bool = False) -> DemoResult:
    """Erases every data table and seeds again in one transaction: a failure leaves the database as it was."""
    async with db.engine.connect() as connection, connection.begin():
        if not including_foreign and await _has_foreign_users(connection):
            raise ForeignDatabase
        users = await connection.scalar(select(func.count()).select_from(User))
        demo_admin = select(User.id).where(User.email == DEMO_EMAILS[Role.ADMIN], User.role == Role.ADMIN)
        if users and await connection.scalar(demo_admin) is None:
            raise UnknownDatabase
        tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
        await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        sessions = async_sessionmaker(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")
        return await _play_demo(sessions, password)


def _cmd_create_admin(args: argparse.Namespace) -> int:
    email = normalize_email(args.email)
    try:
        password = _read_password()
        check_password_policy(password, email)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    try:
        asyncio.run(run_with_database(lambda db: create_admin(db, email, password, args.last_name, args.first_name)))
    except Conflict as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    print(f"Administrator {email} created")
    return 0


def _cmd_seed_reference(args: argparse.Namespace) -> int:
    asyncio.run(run_with_database(seed_reference))
    print("Reference catalog is up to date")
    return 0


def _cmd_seed_demo(args: argparse.Namespace) -> int:
    if not get_settings().debug and not args.force:
        print(
            "Error: seed-demo creates accounts with a publicly known password; it runs only with DEBUG=true "
            "or an explicit --force (local/demo stands only).",
            file=sys.stderr,
        )
        return 1
    if os.environ.get("ALLOW_DEMO_SEED") != "1":
        print(
            "Error: seed-demo also needs the environment variable ALLOW_DEMO_SEED=1 (it is absent from a production "
            ".env on purpose).",
            file=sys.stderr,
        )
        return 1
    custom_password = os.environ.get("DEMO_PASSWORD")
    password = custom_password or DEMO_PASSWORD
    try:
        check_password_policy(password)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if args.reset:
        action = partial(reset_demo, password=password, including_foreign=args.including_foreign)
    else:
        action = partial(seed_demo_full, password=password)
    try:
        result = asyncio.run(run_with_database(action))
    except ForeignDatabase:
        refusal = (
            "ничего не удалено; чтобы стереть и их данные, добавьте --including-foreign"
            if args.reset
            else "демо-данные не создаются"
        )
        print(
            f"Error: в БД есть пользователи не на @{DEMO_DOMAIN}, похоже на боевую БД: {refusal}.",
            file=sys.stderr,
        )
        return 1
    except UnknownDatabase:
        print(
            f"Error: БД не пустая и в ней нет демо-администратора {DEMO_EMAILS[Role.ADMIN]}: ничего не удалено.",
            file=sys.stderr,
        )
        return 1
    _print_summary(result, custom_password=bool(custom_password))
    return 0


def _print_summary(result: DemoResult, *, custom_password: bool) -> None:
    print("Demo accounts (for local demos only):")
    athletes = [login for login in result.logins if login.email.startswith("demo-athlete")]
    staff = [login for login in result.logins if login.role is not Role.ATHLETE]
    for login in staff + athletes[:ATHLETES_SHOWN]:
        shown = "(from DEMO_PASSWORD)" if custom_password else login.password  # only the public default is printed
        print(f"  {login.role.value:<13} {login.email:<34} {shown}  {'created' if login.created else 'exists'}")
    if len(athletes) > ATHLETES_SHOWN:
        print(f"  ... и ещё {len(athletes) - ATHLETES_SHOWN} спортсменов (demo-athlete-N@example.com)")
    print(
        f"  Пул для показа: demo-show-L-NN@{DEMO_DOMAIN} (L={SHOW_LAPTOPS[0]}..{SHOW_LAPTOPS[-1]}, "
        f"NN=01..{SHOW_PER_LAPTOP}), тренеры demo-show-coach-L@{DEMO_DOMAIN}"
    )
    by_role = Counter(login.role.value for login in result.logins)
    created = sum(login.created for login in result.logins)
    print(f"Created now: users {created}, slots {result.slots_created}, appointments {_appts(result)}")
    print("Totals by role: " + ", ".join(f"{role} {n}" for role, n in by_role.items()))


def _appts(result: DemoResult) -> str:
    total = sum(result.appointments_created.values())
    if not total:
        return "0"
    return f"{total} ({', '.join(f'{k} {v}' for k, v in sorted(result.appointments_created.items()))})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create the first administrator")
    admin.add_argument("--email", required=True)
    admin.add_argument("--last-name", default="Администратор")
    admin.add_argument("--first-name", default="Системный")
    admin.set_defaults(handler=_cmd_create_admin)
    reference = sub.add_parser("seed-reference", help="idempotently create or update the reference catalog")
    reference.set_defaults(handler=_cmd_seed_reference)
    seed = sub.add_parser("seed-demo", help="idempotently create demo users, slots and appointments")
    seed.add_argument("--force", action="store_true", help="allow running with DEBUG=false (local stands only)")
    seed.add_argument("--reset", action="store_true", help="erase all data first and seed the initial state")
    seed.add_argument(
        "--including-foreign", action="store_true", help="with --reset: also erase users outside @example.com"
    )
    seed.set_defaults(handler=_cmd_seed_demo)
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
