"""`seed-reference` and the demo seed over an already filled database."""

import app.seed
from tests.seed.conftest import run_seed

REFERENCE_TABLES = ("specialties", "exam_types", "exam_programs", "exam_program_items")
FIELD_KEYS = {"key", "label", "unit", "kind", "required", "min", "max"}


async def snapshot(sql) -> dict[str, list]:
    return {t: await sql(f"SELECT * FROM {t} ORDER BY 1, 2") for t in REFERENCE_TABLES}  # noqa: S608


async def route(sql, program: str) -> list[dict]:
    return await sql(
        "SELECT t.code, i.is_required, s.name AS specialty FROM exam_program_items i "
        "JOIN exam_programs p ON p.id = i.program_id JOIN exam_types t ON t.id = i.exam_type_id "
        "JOIN specialties s ON s.id = t.specialty_id WHERE p.code = :p ORDER BY i.position",
        p=program,
    )


async def test_cli_seed_reference_fills_the_catalog_and_is_repeatable(db_engine, clean_db, sql, cli):
    first = await cli("seed-reference", env={"ALLOW_DEMO_SEED": ""})
    assert first.returncode == 0, first.stderr
    before = await snapshot(sql)

    second = await cli("seed-reference")

    assert second.returncode == 0, second.stderr
    assert await snapshot(sql) == before
    assert await sql("SELECT 1 FROM users") == []


async def test_short_route_and_umo_route(db_engine, clean_db, sql, cli):
    await cli("seed-reference")

    short = await route(sql, "short")
    assert [r["code"] for r in short] == ["therapist", "cardiologist", "ecg", "lab_tests", "stress_test"]
    assert [r["specialty"] for r in short] == [
        "Терапия",
        "Кардиология",
        "Функциональная диагностика",
        "Лабораторная диагностика",
        "Функциональная диагностика",
    ]
    umo = {r["code"]: r for r in await route(sql, "umo")}
    assert umo["therapist"]["is_required"] and not umo["dentist"]["is_required"]
    assert umo["chest_xray"]["specialty"] == umo["ultrasound"]["specialty"] == "Лучевая диагностика"
    assert "Спортивная медицина" not in {r["specialty"] for r in umo.values()}
    assert await route(sql, "base") == []


async def test_result_templates_are_well_formed(db_engine, clean_db, sql, cli):
    await cli("seed-reference")

    templates = {r["code"]: r["result_template"] for r in await sql("SELECT code, result_template FROM exam_types")}
    for code, fields in templates.items():
        assert bool(fields) is (code != "stress_test"), code
        assert len({f["key"] for f in fields}) == len(fields), code
        for field in fields:
            extra = {"options"} if field["kind"] == "choice" else set()
            assert field["kind"] in {"number", "text", "choice"} and set(field) == FIELD_KEYS | extra, code
            if field["kind"] == "number":
                assert field["min"] < field["max"], code
    therapist = {f["key"]: f["options"] for f in templates["therapist"]}
    assert therapist == {
        "health_group": ["1", "2", "3", "4"],
        "physical_group": ["основная", "подготовительная", "специальная"],
    }


async def test_seed_reference_restores_changed_rows(db_engine, clean_db, sql, cli):
    await cli("seed-reference")
    await sql("UPDATE exam_types SET name = 'x', result_template = '[]' WHERE code = 'ecg'")
    await sql("UPDATE exam_program_items SET position = 99")

    await cli("seed-reference")

    [ecg] = await sql("SELECT name, result_template FROM exam_types WHERE code = 'ecg'")
    assert ecg["name"] == "ЭКГ" and ecg["result_template"]
    assert await sql("SELECT 1 FROM exam_program_items WHERE position = 99") == []


async def test_demo_seed_over_the_previous_staff_adds_only_what_is_missing(seeded, sql, monkeypatch):
    all_doctors = app.seed.DOCTORS
    await sql("TRUNCATE users RESTART IDENTITY CASCADE")
    monkeypatch.setattr(app.seed, "DOCTORS", all_doctors[:5])
    await run_seed()
    accounts = await sql("SELECT id, email, password_hash FROM users ORDER BY id")
    # A slot made by hand that does not start on the grid must not break the next run.
    [slot] = await sql("SELECT id FROM slots WHERE status = 'free' ORDER BY start_at DESC LIMIT 1")
    await sql(
        "UPDATE slots SET start_at = start_at + interval '10 minutes', end_at = end_at - interval '5 minutes' "
        "WHERE id = :i",
        i=slot["id"],
    )
    monkeypatch.setattr(app.seed, "DOCTORS", all_doctors)

    logins = await run_seed()

    assert sum(login.created for login in logins) == 3
    assert await sql("SELECT id, email, password_hash FROM users ORDER BY id LIMIT :n", n=len(accounts)) == accounts
    without_future_slots = await sql(
        "SELECT u.id FROM users u WHERE u.role = 'doctor' AND NOT EXISTS ("
        "SELECT 1 FROM slots s WHERE s.doctor_id = u.id AND s.status = 'free' AND s.start_at > now())"
    )
    assert without_future_slots == []
