"""The story of the demo athletes, the show pool, the university account and the reset."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app.core.clock import SystemClock
from app.core.config import get_settings
from app.core.db import Database
from app.core.local_time import LocalCalendar
from app.core.rbac import Role
from app.core.security import Argon2PasswordHasher
from app.examinations.schemas import ExamResultIn
from app.mai.provider import DEMO_STUDENTS
from app.models.enums import ExamResult, ExamStatus
from app.models.medical import Conclusion, Examination, StressTest
from app.models.reference import ExamType
from app.models.system import Consent
from app.models.user import AthleteProfile, CoachProfile, DoctorProfile, StaffProfile, User
from app.seed import DEMO_PASSWORD
from app.seed_desk import DemoStage
from tests.conftest import TEST_DATABASE_URL

SHOW = [f"demo-show-{laptop}-{n:02d}@example.com" for laptop in (1, 2) for n in range(1, 11)]
ROUTE = ("therapist", "cardiologist", "ecg", "lab_tests", "stress_test")


def story(n: int) -> str:
    return "demo-athlete@example.com" if n == 1 else f"demo-athlete-{n}@example.com"


async def cases(sql) -> dict[str, dict]:
    rows = await sql(
        "SELECT u.email, c.id, c.status, p.code AS program, h.status AS certificate, d.decision FROM medical_cases c "
        "JOIN users u ON u.id = c.athlete_id JOIN exam_programs p ON p.id = c.program_id "
        "LEFT JOIN health_certificates h ON h.case_id = c.id LEFT JOIN conclusions d ON d.case_id = c.id"
    )
    assert len({r["email"] for r in rows}) == len(rows)
    return {r["email"]: r for r in rows}


async def steps(sql, email: str) -> dict[str, str]:
    rows = await sql(
        "SELECT t.code, e.status FROM examinations e JOIN exam_types t ON t.id = e.exam_type_id "
        "JOIN medical_cases c ON c.id = e.case_id JOIN users u ON u.id = c.athlete_id "
        "WHERE u.email = :email AND e.is_current",
        email=email,
    )
    return {r["code"]: r["status"] for r in rows}


async def booked_steps(sql, email: str) -> set[str]:
    rows = await sql(
        "SELECT t.code FROM appointments a JOIN exam_types t ON t.id = a.exam_type_id "
        "JOIN users u ON u.id = a.athlete_id WHERE u.email = :email AND a.status IN ('booked', 'arrived')",
        email=email,
    )
    return {r["code"] for r in rows}


async def test_show_pool_has_one_step_left_and_it_is_not_booked(seeded, sql):
    found = await cases(sql)
    for email in SHOW:
        case = found[email]
        assert (case["program"], case["status"], case["certificate"]) == ("short", "in_progress", None), email
        assert await steps(sql, email) == {code: "pending" if code == "cardiologist" else "done" for code in ROUTE}
        assert await booked_steps(sql, email) == set(), email
    ever_booked = await sql(
        "SELECT 1 FROM appointments a JOIN exam_types t ON t.id = a.exam_type_id "
        "JOIN users u ON u.id = a.athlete_id WHERE t.code = 'cardiologist' AND u.email = ANY(:e)",
        e=SHOW,
    )
    assert ever_booked == []


async def test_story_athletes_are_in_their_states(seeded, sql):
    found = await cases(sql)
    state = {
        n: (found[story(n)]["status"], found[story(n)]["certificate"], found[story(n)]["decision"])
        for n in range(1, 22)
    }
    assert state == {
        1: ("in_progress", None, None),
        2: ("registered", None, None),
        3: ("awaiting_approval", "awaiting", None),
        4: ("awaiting_conclusion", "approved", None),
        5: ("in_progress", "returned", None),
        6: ("completed", "approved", "admitted"),
        7: ("completed", "approved", "admitted"),
        8: ("completed", "approved", "admitted_restricted"),
        9: ("completed", "approved", "not_admitted"),
        10: ("in_progress", None, None),
        11: ("awaiting_approval", "awaiting", None),
        12: ("completed", "approved", "admitted"),
        13: ("completed", "approved", "not_admitted"),
        14: ("awaiting_conclusion", "approved", None),
        **{n: ("in_progress", None, None) for n in range(15, 20)},
        **{n: ("registered", None, None) for n in range(20, 22)},
    }
    left = await steps(sql, story(1))
    assert [code for code, status in left.items() if status == "pending"] == ["cardiologist"]
    assert await booked_steps(sql, story(1)) == set()
    assert set((await steps(sql, story(2))).values()) == {"pending"}
    assert (await steps(sql, story(5)))["ecg"] == "additional"
    assert found[story(10)]["program"] == "umo"
    assert await booked_steps(sql, story(10))
    for journal in ("certificate_journal", "admission_journal"):
        assert len(await sql(f"SELECT 1 FROM {journal}")) == 6  # noqa: S608


async def test_the_day_reads_right_at_twenty_five_past_noon(seeded, sql):
    today = (
        "SELECT to_char(s.start_at AT TIME ZONE 'Europe/Moscow', 'HH24:MI') AS at, a.status, u.email AS athlete "
        "FROM appointments a JOIN slots s ON s.id = a.slot_id JOIN users d ON d.id = s.doctor_id "
        "JOIN users u ON u.id = a.athlete_id WHERE a.status <> 'cancelled' AND "
        "(s.start_at AT TIME ZONE 'Europe/Moscow')::date = (now() AT TIME ZONE 'Europe/Moscow')::date"
    )
    doctor = await sql(today + " AND d.email = 'demo-doctor-2@example.com' ORDER BY s.start_at")
    assert [(r["at"], r["status"]) for r in doctor] == [
        ("09:00", "done"),
        ("09:30", "done"),
        ("10:00", "done"),
        ("12:00", "arrived"),
        ("12:30", "arrived"),
        ("13:00", "booked"),
        ("13:30", "booked"),
        ("14:00", "booked"),
    ]
    later = await sql(today + " AND u.email = 'demo-athlete-6@example.com'")
    assert [(r["at"], r["status"]) for r in later] == [("14:30", "booked")]
    assert not [r for r in await sql(today) if r["at"] < "12:00" and r["status"] == "booked"]


async def test_every_doctor_has_appointments_today_or_tomorrow(seeded, sql):
    rows = await sql(
        "SELECT u.email, count(a.id) AS n FROM users u LEFT JOIN slots s ON s.doctor_id = u.id "
        "AND (s.start_at AT TIME ZONE 'Europe/Moscow')::date - (now() AT TIME ZONE 'Europe/Moscow')::date IN (0, 1) "
        "LEFT JOIN appointments a ON a.slot_id = s.id AND a.status IN ('booked', 'arrived') "
        "WHERE u.role = 'doctor' GROUP BY u.email"
    )
    assert len(rows) == 9
    assert all(r["n"] for r in rows), rows


async def test_full_names_are_unique(seeded, sql):
    people = await sql("SELECT last_name, first_name, middle_name FROM users")
    listed = await sql(
        "SELECT last_name, first_name, middle_name FROM coach_roster WHERE athlete_id IS NULL"
    )  # the university students
    names = [tuple(r.values()) for r in people + listed]
    assert len(listed) == len(DEMO_STUDENTS)
    assert len(names) == len(set(names))


async def test_every_profile_field_is_filled(seeded, sql, db):
    assert all(u.phone for u in await db.scalars(select(User)))

    athletes = list(await db.scalars(select(AthleteProfile)))
    optional = {"mai_subject"}
    for profile in athletes:
        empty = {c.key for c in AthleteProfile.__table__.columns if getattr(profile, c.key) is None}
        assert empty <= optional, (profile.user_id, empty)
    consents = list(await db.scalars(select(Consent)))
    for consent in consents:
        assert consent.paper_number and consent.signed_at and consent.accepted_at and consent.text_version
    today = SystemClock().now().date()
    minors = {p.user_id for p in athletes if (today - p.birth_date).days < 18 * 365}
    assert minors
    assert {c.user_id for c in consents if c.representative_name} == minors

    assert all(p.position and p.workplace for p in await db.scalars(select(StaffProfile)))
    assert all(p.cabinet for p in await db.scalars(select(DoctorProfile)))
    assert all(p.sport_id for p in await db.scalars(select(CoachProfile)))


async def test_results_and_conclusions_are_complete(seeded, sql, db):
    templates = {t.id: t for t in await db.scalars(select(ExamType))}
    done = list(await db.scalars(select(Examination).where(Examination.performed_at.is_not(None))))
    assert done
    for exam in done:
        assert exam.doctor_id and exam.result and exam.findings, exam.id
        fields = {f["key"] for f in templates[exam.exam_type_id].result_template}
        assert set(exam.indicators or {}) == fields, templates[exam.exam_type_id].code
    stress = list(await db.scalars(select(StressTest)))
    assert stress
    for test in stress:
        assert not [c.key for c in StressTest.__table__.columns if getattr(test, c.key) is None]

    for conclusion in await db.scalars(select(Conclusion)):
        assert conclusion.event_name and conclusion.sport_discipline
        restricted = conclusion.decision.value == "admitted_restricted"
        assert bool(conclusion.restrictions) is restricted
        assert bool(conclusion.restrictions_term) is restricted
        flags = (
            conclusion.admitted_training,
            conclusion.admitted_competitions,
            conclusion.admitted_physical_events,
            conclusion.admitted_gto,
        )
        assert any(flags) is (conclusion.decision.value != "not_admitted")


async def test_history_and_audit_carry_the_time_of_the_story(seeded, sql):
    rows = await sql(
        "SELECT h.to_status, h.changed_at FROM status_history h "
        "WHERE h.entity_type = 'case' AND h.to_status IN ('awaiting_conclusion', 'completed')"
    )
    assert rows
    assert all(r["changed_at"] < SystemClock().now() - timedelta(hours=24) for r in rows)
    [fresh] = await sql("SELECT count(*) AS n FROM audit_log WHERE created_at > now() + interval '1 day'")
    assert fresh["n"] == 0
    unordered = await sql(
        "SELECT id FROM (SELECT id, created_at, lag(created_at) OVER (ORDER BY id) AS previous FROM audit_log) a "
        "WHERE created_at < previous"
    )
    assert unordered == []


# --------------------------------------------------------------------------- university account


def query(location: str, name: str) -> str:
    return parse_qs(urlsplit(location).query)[name][0]


async def sign_in(client, subject: str):
    client.cookies.clear()
    start = await client.get("/mai/login")
    chosen = await client.post(
        "/mai/demo", data={"subject": subject, "state": query(start.headers["location"], "state")}
    )
    return await client.get(chosen.headers["location"])


async def test_university_students_get_a_confirmed_cabinet_with_a_route(seeded, client, sql, settings_env):
    settings_env(mai_login="demo")
    [sport] = await sql("SELECT id FROM sports WHERE name = 'Бокс'")
    minors = {"demo-mai-3"}
    for student in DEMO_STUDENTS:
        landed = await sign_in(client, student.subject)
        form = {
            "ticket": query(landed.headers["location"], "ticket"),
            "sex": "female",
            "sport_id": str(sport["id"]),
            "consent": "on",
        }
        if student.subject in minors:
            form["representative_name"] = "Макетов Иван Тестович"

        registered = await client.post("/register", data=form)

        assert registered.status_code == 303, registered.text
        cabinet = await client.get("/cabinet/route")
        assert cabinet.status_code == 200 and "Сокращённый маршрут" in cabinet.text
        again = await sign_in(client, student.subject)
        assert again.status_code == 303 and "access_token" in client.cookies

    rows = await sql(
        "SELECT a.approval_status, c.email AS coach, m.status, a.training_stage, a.registry_number, a.health_group, "
        "a.lab_code, a.branch, a.approved_by, u.phone, s.paper_number, s.signed_at "
        "FROM athlete_profiles a JOIN users u ON u.id = a.user_id JOIN users c ON c.id = a.coach_id "
        "JOIN medical_cases m ON m.athlete_id = u.id JOIN consents s ON s.user_id = u.id "
        "WHERE u.email LIKE 'demo-mai-%'"
    )
    assert len(rows) == len(DEMO_STUDENTS)
    for row in rows:
        assert (row["approval_status"], row["coach"], row["status"]) == (
            "approved",
            "demo-coach@example.com",
            "registered",
        )
        assert [k for k, v in row.items() if v is None] == [
            "training_stage",
            "registry_number",
            "health_group",
            "lab_code",
            "branch",
            "approved_by",
            "phone",
            "paper_number",
            "signed_at",
        ]


# --------------------------------------------------------------------------- reset


async def snapshot(sql) -> dict[str, list]:
    queries = {
        "users": "SELECT id, email, role, last_name, first_name, middle_name FROM users ORDER BY id",
        "cases": "SELECT id, athlete_id, program_id, status FROM medical_cases ORDER BY id",
        "steps": "SELECT id, case_id, exam_type_id, status, attempt FROM examinations ORDER BY id",
        "appointments": "SELECT id, slot_id, athlete_id, exam_type_id, status FROM appointments ORDER BY id",
        "slots": "SELECT id, doctor_id, start_at, status FROM slots ORDER BY id",
        "certificates": "SELECT case_id, number, status FROM health_certificates ORDER BY id",
        "journal": "SELECT number, full_name, doctor_name FROM admission_journal ORDER BY id",
        "history": "SELECT count(*) AS n FROM status_history",
        "audit": "SELECT count(*) AS n FROM audit_log",
    }
    return {name: await sql(query) for name, query in queries.items()}


async def book_and_examine(athlete_email: str) -> None:
    """A visit made during a demonstration: the athlete books the cardiologist, who enters the result."""
    db = Database(TEST_DATABASE_URL)
    settings = get_settings()
    stage = DemoStage(
        db.sessions,
        LocalCalendar(settings.schedule_timezone),
        SystemClock().now(),
        settings,
        Argon2PasswordHasher(),
    )
    try:
        async with stage.desk() as desk:
            athlete = await desk.users.get_by_email(athlete_email)
            doctor = await desk.users.get_by_email("demo-doctor-5@example.com")
            exam_type = await desk.session.scalar(select(ExamType.id).where(ExamType.code == "cardiologist"))
        async with stage.desk() as desk:
            appointment = await desk.booking().book_step(exam_type, stage.moment(1, "14:00"), None, athlete)
        async with stage.desk() as desk:
            data = ExamResultIn(
                appointment_id=appointment.id,
                status=ExamStatus.DONE,
                result=ExamResult.NORMAL,
                indicators={"blood_pressure": "120/80", "heart_rate": 60},
            )
            await desk.examinations().submit_result(data, doctor)
    finally:
        await db.dispose()


async def test_reset_returns_the_initial_state_after_a_visit(seeded, sql, cli):
    before = await snapshot(sql)
    await book_and_examine(SHOW[0])
    assert (await cases(sql))[SHOW[0]]["status"] == "awaiting_approval"
    await sql("CREATE TABLE alembic_version (version_num text)")
    await sql("INSERT INTO alembic_version VALUES ('head')")
    try:
        result = await cli("seed-demo", "--force", "--reset")

        assert result.returncode == 0, result.stderr
        assert await sql("SELECT version_num FROM alembic_version") == [{"version_num": "head"}]
    finally:
        await sql("DROP TABLE alembic_version")
    assert await snapshot(sql) == before


# `make_user` goes first: its own specialty and sport must exist before the seed looks them up by name.
async def test_reset_refuses_foreign_users_unless_told(make_user, seeded, sql, cli):
    await make_user(Role.REGISTRAR, email="real.person@clinic.ru")
    before = await snapshot(sql)

    refused = await cli("seed-demo", "--force", "--reset")

    assert refused.returncode == 1
    assert "--including-foreign" in refused.stderr
    assert await snapshot(sql) == before

    allowed = await cli("seed-demo", "--force", "--reset", "--including-foreign")

    assert allowed.returncode == 0, allowed.stderr
    assert await sql("SELECT 1 FROM users WHERE email = 'real.person@clinic.ru'") == []


async def test_reset_refuses_a_database_without_the_demo_administrator(db_engine, clean_db, sql, cli, make_user):
    await make_user(Role.ADMIN, email="someone@example.com")

    result = await cli("seed-demo", "--force", "--reset")

    assert result.returncode == 1
    assert "демо-администратора" in result.stderr
    assert await sql("SELECT email FROM users") == [{"email": "someone@example.com"}]


async def test_reset_fills_an_empty_database(db_engine, clean_db, sql, cli):
    result = await cli("seed-demo", "--force", "--reset")

    assert result.returncode == 0, result.stderr
    assert len(await sql("SELECT 1 FROM athlete_profiles")) == 41


async def test_reset_keeps_the_guards_and_erases_nothing_on_refusal(seeded, sql, cli):
    before = await snapshot(sql)

    for env, args in (
        ({"ALLOW_DEMO_SEED": ""}, ("--force",)),
        ({}, ()),
        ({"DEMO_PASSWORD": "short"}, ("--force",)),
    ):
        result = await cli("seed-demo", "--reset", *args, env=env)
        assert result.returncode == 1, (env, args)

    assert await snapshot(sql) == before


async def test_failed_reset_leaves_the_database_as_it_was(seeded, sql, monkeypatch):
    import app.seed_journey
    from app.cli import reset_demo

    before = await snapshot(sql)

    def broken(self, *args):
        raise RuntimeError("boom")

    monkeypatch.setattr(app.seed_journey.DemoStory, "_upcoming", broken)
    db = Database(TEST_DATABASE_URL)
    try:
        with pytest.raises(RuntimeError, match="boom"):
            await reset_demo(db, DEMO_PASSWORD)
    finally:
        await db.dispose()

    assert await snapshot(sql) == before
