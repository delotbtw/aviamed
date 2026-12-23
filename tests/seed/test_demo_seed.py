"""Extended demo seed (D-1 .. D-7)."""

import shutil
import subprocess
from collections import Counter

import pytest

from app.core.rbac import Role
from app.seed import DEMO_EMAILS, DEMO_PASSWORD
from tests.seed.conftest import ROOT, run_seed

TABLES = (
    "users",
    "slots",
    "appointments",
    "status_history",
    "audit_log",
    "consents",
    "sports",
    "specialties",
    "exam_types",
    "exam_program_items",
)
MSK = "Europe/Moscow"
MSK_DAY = f"(s.start_at AT TIME ZONE '{MSK}')::date"
TODAY = f"(now() AT TIME ZONE '{MSK}')::date"
ATHLETES = 41  # 21 story athletes and 20 of the show pool
ALL_USERS = 60


async def counts(sql) -> dict[str, int]:
    return {t: (await sql(f"SELECT count(*) AS n FROM {t}"))[0]["n"] for t in TABLES}  # noqa: S608


# --------------------------------------------------------------------------- D-1


async def test_D1_users_per_role_minimums(seeded, sql):
    rows = await sql("SELECT role, count(*) AS n FROM users GROUP BY role")
    assert {r["role"]: r["n"] for r in rows} == {
        Role.ADMIN.value: 1,
        Role.REGISTRAR.value: 2,
        Role.DOCTOR.value: 9,
        Role.SPORTS_DOCTOR.value: 1,
        Role.DIRECTOR.value: 1,
        Role.COACH.value: 5,
        Role.ATHLETE.value: ATHLETES,
    }


async def test_D1_doctors_cover_the_specialties_and_exactly_one_sports_doctor(seeded, sql):
    docs = await sql("SELECT d.specialty_id, u.role FROM doctor_profiles d JOIN users u ON u.id = d.user_id")
    assert len(docs) == 10
    assert len({d["specialty_id"] for d in docs}) == 8  # two therapists, two for functional diagnostics
    [sports_doctor] = [d for d in docs if d["role"] == Role.SPORTS_DOCTOR.value]
    [spec] = await sql("SELECT name FROM specialties WHERE id = :i", i=sports_doctor["specialty_id"])
    assert spec["name"] == "Спортивная медицина"


async def test_D1_athletes_have_profile_coach_sport_and_consent(seeded, sql):
    athletes = await sql(
        "SELECT u.id, u.email, c.email AS coach, a.sport_id FROM users u "
        "LEFT JOIN athlete_profiles a ON a.user_id = u.id LEFT JOIN users c ON c.id = a.coach_id "
        "WHERE u.role = 'athlete'"
    )
    assert len(athletes) == ATHLETES
    assert all(a["coach"] and a["sport_id"] is not None for a in athletes)
    teams: dict[str, set[str]] = {}
    for a in athletes:
        teams.setdefault(a["coach"], set()).add(a["email"])
    story = ["demo-athlete@example.com"] + [f"demo-athlete-{n}@example.com" for n in range(2, 22)]
    assert teams == {
        "demo-coach@example.com": set(story[:8] + story[12:14]),
        "demo-coach-2@example.com": set(story[8:10] + story[14:17] + story[20:]),
        "demo-coach-3@example.com": set(story[10:12] + story[17:20]),
        "demo-show-coach-1@example.com": {f"demo-show-1-{n:02d}@example.com" for n in range(1, 11)},
        "demo-show-coach-2@example.com": {f"demo-show-2-{n:02d}@example.com" for n in range(1, 11)},
    }
    consents = await sql(
        "SELECT user_id, paper_number FROM consents WHERE user_id = ANY(:ids)", ids=[a["id"] for a in athletes]
    )
    assert {c["user_id"] for c in consents} == {a["id"] for a in athletes}
    assert all(c["paper_number"].startswith("DEMO-") for c in consents)


async def test_D1_reference_data_is_seeded(seeded, sql):
    from app.reference.catalog import SPECIALTIES
    from app.seed import SPORTS

    assert (await counts(sql))["sports"] == len(SPORTS)
    assert (await counts(sql))["specialties"] == len(SPECIALTIES)


async def test_D1_emails_follow_the_naming_scheme(seeded, sql):
    rows = await sql("SELECT email, role FROM users")
    emails = {r["email"] for r in rows}
    for role, n in (("admin", 1), ("registrar", 2), ("coach", 3), ("athlete", 21)):
        expected = {f"demo-{role}@example.com"} | {f"demo-{role}-{i}@example.com" for i in range(2, n + 1)}
        assert expected <= emails, role
    assert {f"demo-doctor-{i}@example.com" for i in range(2, 11)} <= emails
    assert {"demo-director@example.com", "demo-sports-doctor@example.com"} <= emails
    assert "demo-doctor@example.com" not in emails
    assert all(r["email"].startswith("demo-") and r["email"].endswith("@example.com") for r in rows)


# --------------------------------------------------------------------------- D-2


async def test_D2_every_doctor_has_past_future_and_closed_future_slots(seeded, sql):
    rows = await sql(
        f"""SELECT d.user_id,
               count(*) FILTER (WHERE {MSK_DAY} BETWEEN {TODAY} - 14 AND {TODAY} - 1) AS past,
               count(*) FILTER (WHERE {MSK_DAY} BETWEEN {TODAY} + 1 AND {TODAY} + 14) AS future,
               count(*) FILTER (WHERE {MSK_DAY} > {TODAY} AND s.status = 'closed') AS closed_future
            FROM doctor_profiles d JOIN users u ON u.id = d.user_id AND u.role = 'doctor'
            LEFT JOIN slots s ON s.doctor_id = d.user_id GROUP BY d.user_id"""  # noqa: S608
    )
    assert len(rows) == 9
    assert await sql("SELECT 1 FROM slots s JOIN users u ON u.id = s.doctor_id WHERE u.role <> 'doctor'") == []
    for r in rows:
        assert r["past"] >= 14 * 12 and r["future"] >= 14 * 12, r  # 6 hours of 30-minute slots per day
        assert r["closed_future"] > 0, r


async def test_D2_slot_grid_is_30_minutes_with_long_hours_today_and_tomorrow(seeded, sql):
    rows = await sql(
        f"""SELECT sp.name AS specialty, {MSK_DAY} - {TODAY} AS day,
               to_char(s.start_at AT TIME ZONE '{MSK}', 'HH24:MI') AS t, s.end_at - s.start_at AS length, s.status
            FROM slots s JOIN doctor_profiles d ON d.user_id = s.doctor_id
            JOIN specialties sp ON sp.id = d.specialty_id"""  # noqa: S608
    )
    usual = {f"{h:02d}:{m:02d}" for h in (9, 10, 11, 14, 15, 16) for m in (0, 30)}
    long = {f"{h:02d}:{m:02d}" for h in range(8, 20) for m in (0, 30)}
    short_route = {"Терапия", "Кардиология", "Функциональная диагностика", "Лабораторная диагностика"}
    assert {r["length"].total_seconds() for r in rows} == {1800}
    assert {r["t"] for r in rows if r["day"] not in (0, 1)} == usual
    for specialty in {r["specialty"] for r in rows}:
        for day in (0, 1):
            starts = {r["t"] for r in rows if r["specialty"] == specialty and r["day"] == day}
            assert starts == (long if specialty in short_route else usual), (specialty, day)
    assert not [r for r in rows if r["day"] in (0, 1) and r["status"] == "closed"]


async def test_D2_one_cardiologist_and_room_for_the_whole_show_pool_tomorrow(seeded, sql):
    doctors = await sql(
        "SELECT u.email FROM users u JOIN doctor_profiles d ON d.user_id = u.id "
        "JOIN specialties sp ON sp.id = d.specialty_id WHERE sp.name = 'Кардиология'"
    )
    assert [d["email"] for d in doctors] == ["demo-doctor-5@example.com"]
    [free] = await sql(
        f"""SELECT count(*) AS n FROM slots s JOIN users u ON u.id = s.doctor_id
            WHERE u.email = 'demo-doctor-5@example.com' AND s.status = 'free' AND {MSK_DAY} = {TODAY} + 1"""  # noqa: S608
    )
    assert free["n"] >= 20


async def test_D2_no_duplicate_slot_per_doctor_and_start(seeded, sql):
    assert await sql("SELECT 1 FROM slots GROUP BY doctor_id, start_at HAVING count(*) > 1") == []


async def test_D2_appointment_minimums_by_status_and_period(seeded, sql):
    rows = await sql(
        f"""SELECT a.status AS st,
               CASE WHEN {MSK_DAY} < {TODAY} THEN 'past' WHEN {MSK_DAY} = {TODAY} THEN 'today' ELSE 'future' END AS per,
               count(*) AS n
            FROM appointments a JOIN slots s ON s.id = a.slot_id GROUP BY 1, 2"""  # noqa: S608
    )
    got = {(r["per"], r["st"]): r["n"] for r in rows}
    minimums = {
        ("past", "done"): 100,
        ("past", "no_show"): 1,
        ("past", "cancelled"): 1,
        ("today", "arrived"): 2,
        ("today", "booked"): 4,
        ("future", "booked"): 8,
        ("future", "cancelled"): 1,
    }
    short = {k: (got.get(k, 0), need) for k, need in minimums.items() if got.get(k, 0) < need}
    assert short == {}, f"(have, need): {short}"


async def test_D2_slot_status_matches_appointment_status(seeded, sql):
    rows = await sql(
        "SELECT a.status AS ast, s.status AS sst, count(*) AS n FROM appointments a JOIN slots s ON s.id = a.slot_id "
        "GROUP BY 1, 2"
    )
    assert rows, "no appointments seeded"
    for r in rows:
        expected = "free" if r["ast"] == "cancelled" else "booked"
        assert r["sst"] == expected, r


async def test_D2_athletes_stay_within_active_appointment_limit(seeded, sql):
    from app.core.config import get_settings

    limit = get_settings().max_active_appointments
    assert await sql("SELECT 1 FROM appointments"), "no appointments seeded"
    rows = await sql(
        "SELECT athlete_id, count(*) AS n FROM appointments WHERE status IN ('booked', 'arrived') GROUP BY 1 "
        "HAVING count(*) > :m",
        m=limit,
    )
    assert rows == []


# --------------------------------------------------------------------------- D-3


async def test_D3_every_appointment_has_a_correct_history_chain_and_audit(seeded, sql):
    appointments = await sql("SELECT id, status FROM appointments ORDER BY id")
    assert appointments
    history = {}
    for h in await sql(
        "SELECT entity_id, from_status, to_status FROM status_history WHERE entity_type = 'appointment' ORDER BY id"
    ):
        history.setdefault(h["entity_id"], []).append((h["from_status"], h["to_status"]))
    chains = {
        "booked": [(None, "booked")],
        "arrived": [(None, "booked"), ("booked", "arrived")],
        "done": [(None, "booked"), ("booked", "arrived"), ("arrived", "done")],
        "no_show": [(None, "booked"), ("booked", "no_show")],
        "cancelled": [(None, "booked"), ("booked", "cancelled")],
    }
    wrong = {a["id"]: history.get(a["id"]) for a in appointments if history.get(a["id"]) != chains[a["status"]]}
    assert wrong == {}

    audit = Counter((r["action"], r["entity_id"]) for r in await sql("SELECT action, entity_id FROM audit_log"))
    for a in appointments:
        assert audit[("appointment_book", a["id"])] == 1, a
        for status, action in (("cancelled", "appointment_cancel"), ("no_show", "appointment_no_show")):
            assert audit[(action, a["id"])] == (1 if a["status"] == status else 0), a
        if a["status"] in ("arrived", "done"):
            assert audit[("appointment_arrive", a["id"])] == 1, a


async def test_D3_cancelled_appointments_free_their_slot_in_history(seeded, sql):
    assert await sql("SELECT 1 FROM appointments WHERE status = 'cancelled'"), "no cancelled appointments seeded"
    rows = await sql(
        """SELECT a.id FROM appointments a WHERE a.status = 'cancelled' AND NOT EXISTS (
             SELECT 1 FROM status_history h WHERE h.entity_type = 'slot' AND h.entity_id = a.slot_id
               AND h.from_status = 'booked' AND h.to_status = 'free')"""
    )
    assert rows == []


# --------------------------------------------------------------------------- D-4


async def test_D4_second_run_changes_nothing(seeded, sql):
    before = await counts(sql)
    assert before["appointments"] > 0 and before["slots"] > 0
    snapshot = await sql("SELECT id, status FROM appointments ORDER BY id")

    second = await run_seed()

    assert not any(login.created for login in second)
    assert await counts(sql) == before
    assert await sql("SELECT id, status FROM appointments ORDER BY id") == snapshot


async def test_EXTRA_seed_is_deterministic_across_fresh_databases(db_engine, clean_db, sql):
    async def people() -> list[tuple]:
        rows = await sql("SELECT email, role, last_name, first_name, middle_name FROM users ORDER BY email")
        return [tuple(r.values()) for r in rows]

    await run_seed()
    first = await people()
    await sql("TRUNCATE users RESTART IDENTITY CASCADE")
    await run_seed()

    assert first and await people() == first


async def test_D4_old_doctor_email_of_the_sports_doctor_is_renamed(seeded, sql):
    old, new = "demo-doctor@example.com", DEMO_EMAILS[Role.SPORTS_DOCTOR]
    await sql("UPDATE users SET email = :old WHERE email = :new", old=old, new=new)
    before = await counts(sql)
    [former] = await sql("SELECT id FROM users WHERE email = :e", e=old)

    await run_seed()

    assert await counts(sql) == before
    assert await sql("SELECT id FROM users WHERE email = :e", e=old) == []
    assert await sql("SELECT id FROM users WHERE email = :e", e=new) == [former]


# --------------------------------------------------------------------------- D-5


async def test_D5_cli_without_debug_or_force_exits_1_and_writes_nothing(db_engine, clean_db, sql, cli):
    result = await cli("seed-demo")

    assert result.returncode == 1
    assert "--force" in result.stderr
    assert (await counts(sql)) == dict.fromkeys(TABLES, 0)


async def test_S2_cli_refuses_without_the_second_key_and_writes_nothing(db_engine, clean_db, sql, cli):
    result = await cli("seed-demo", "--force", env={"ALLOW_DEMO_SEED": ""})

    assert result.returncode == 1
    assert "ALLOW_DEMO_SEED" in result.stderr
    assert (await counts(sql)) == dict.fromkeys(TABLES, 0)


async def test_S2_cli_refuses_a_database_with_real_users(db_engine, clean_db, sql, cli, make_user):
    await make_user(Role.DOCTOR, email="real.doctor@clinic.ru")

    result = await cli("seed-demo", "--force")

    assert result.returncode == 1
    assert "похоже на боевую БД" in result.stderr
    assert (await counts(sql))["slots"] == 0


async def test_D5_cli_with_force_succeeds_and_prints_logins_by_role(db_engine, clean_db, sql, cli):
    result = await cli("seed-demo", "--force")

    assert result.returncode == 0, result.stderr
    for role in Role:
        assert DEMO_EMAILS[role] in result.stdout
    assert (await counts(sql))["users"] == ALL_USERS
    assert DEMO_PASSWORD in result.stdout  # the public default is shown


async def test_D5_cli_output_lists_first_three_athletes_only(db_engine, clean_db, cli):
    result = await cli("seed-demo", "--force")

    assert result.returncode == 0, result.stderr
    for n in (2, 3):
        assert f"demo-athlete-{n}@example.com" in result.stdout
    assert "demo-athlete-4@example.com" not in result.stdout
    assert "ещё 18" in result.stdout
    assert "demo-show-L-NN@example.com" in result.stdout
    assert "demo-show-1-01@example.com" not in result.stdout


async def test_D5_cli_runs_with_debug_true_without_force(db_engine, clean_db, sql, cli):
    result = await cli("seed-demo", env={"DEBUG": "true"})

    assert result.returncode == 0, result.stderr
    assert (await counts(sql))["users"] == ALL_USERS


async def test_D5_custom_demo_password_is_never_printed(db_engine, clean_db, cli):
    secret = "Custom-Secret-Passw0rd"

    result = await cli("seed-demo", "--force", env={"DEMO_PASSWORD": secret})

    assert result.returncode == 0, result.stderr
    assert secret not in result.stdout + result.stderr
    assert DEMO_EMAILS[Role.DOCTOR] in result.stdout


async def test_D5_cli_second_run_reports_exists_and_adds_nothing(db_engine, clean_db, sql, cli):
    await cli("seed-demo", "--force")
    before = await counts(sql)

    result = await cli("seed-demo", "--force")

    assert result.returncode == 0, result.stderr
    assert "exists" in result.stdout
    assert await counts(sql) == before


# --------------------------------------------------------------------------- D-6


@pytest.mark.parametrize("role", list(Role))
async def test_D6_first_demo_user_of_each_role_logs_in(seeded, client, role):
    resp = await client.post("/auth/login", json={"email": DEMO_EMAILS[role], "password": DEMO_PASSWORD})
    assert resp.status_code == 200


async def test_D6_all_demo_users_share_the_password_hash_policy(seeded, sql):
    rows = await sql("SELECT password_hash, is_active FROM users")
    assert len(rows) == ALL_USERS
    assert all(r["is_active"] and r["password_hash"].startswith("$argon2") for r in rows)


# --------------------------------------------------------------------------- D-7

needs_make = pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")


def make(*args: str, dry: bool = True, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603
        ["make", *(["-n"] if dry else []), *args, *(f"{k}={v}" for k, v in env.items())],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


@needs_make
@pytest.mark.parametrize("target", ["seed-demo", "seed", "demo-reset"])
def test_D7_make_refuses_without_confirm_local(target):
    # `make -n` never runs the recipe's guard (`test ...`), so the refusal is checked on a real run: it must stop
    # before docker is reached (a missing target also gives a non-zero code, hence the explicit message check).
    result = make(target, dry=False)
    assert result.returncode != 0
    assert "CONFIRM=local" in result.stdout + result.stderr
    assert "No rule to make target" not in result.stderr


@needs_make
@pytest.mark.parametrize("target", ["seed-demo", "seed"])
def test_D7_make_with_confirm_local_runs_the_cli_with_force(target):
    result = make(target, CONFIRM="local")
    assert result.returncode == 0, result.stderr
    assert "app.cli seed-demo --force" in result.stdout


@needs_make
def test_D7_make_demo_reset_dumps_the_database_before_the_reset():
    result = make("demo-reset", CONFIRM="local")
    assert result.returncode == 0, result.stderr
    assert 0 <= result.stdout.find("pg_dump") < result.stdout.find("app.cli seed-demo --force --reset")


@needs_make
def test_D7_make_deploy_reset_runs_the_server_script():
    result = make("deploy-reset-demo")
    assert result.returncode == 0, result.stderr
    assert "/opt/aviamed/deploy/reset-demo.sh" in result.stdout
