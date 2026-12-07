"""Laboratory results entered by the registrar by the athlete's code, and the journal of card views."""

from app.core.crypto import lab_fingerprint
from app.web.patient_pages import INDICATOR_PREFIX
from tests.cases.support import INDICATORS

CODE = "LAB-CODE-5150"


async def set_code(sql, athlete, code: str) -> None:
    await sql(
        "UPDATE athlete_profiles SET lab_code_hash = :h WHERE user_id = :u", h=lab_fingerprint(code), u=athlete.id
    )


def form(clinic, **extra) -> dict[str, str]:
    values = {INDICATOR_PREFIX + key: str(value) for key, value in INDICATORS["lab_tests"].items()}
    base = {"exam_type_id": str(clinic.exam["lab_tests"]), "lab_code": CODE}
    return base | values | {k: str(v) for k, v in extra.items()}


async def lab_steps(sql) -> dict[int, dict]:
    rows = await sql(
        "SELECT c.athlete_id, e.status, e.indicators, e.lab_code FROM examinations e "
        "JOIN medical_cases c ON c.id = e.case_id JOIN exam_types t ON t.id = e.exam_type_id "
        "WHERE t.code = 'lab_tests'"
    )
    return {r["athlete_id"]: r for r in rows}


async def test_12_shared_code_offers_both_and_saves_only_to_the_chosen_athlete(
    clinic, client, athlete, athlete2, web_session, sql, audit
):
    for person in (athlete, athlete2):
        await set_code(sql, person, CODE)
        await clinic.open_case(person)
    appointment_id = await clinic.appoint(athlete2, "lab_tests")
    web_session(client, clinic.registrar)

    offered = await client.post("/cabinet/lab/match", data=form(clinic))

    assert offered.status_code == 200, offered.text
    assert "Петров" in offered.text and "Иванов Иван" in offered.text
    assert {r["status"] for r in (await lab_steps(sql)).values()} == {"pending"}  # matching saves nothing

    saved = await client.post("/cabinet/lab/confirm", data=form(clinic, athlete_id=athlete2.id))

    assert saved.status_code == 303, saved.text
    steps = await lab_steps(sql)
    assert (steps[athlete.id]["status"], steps[athlete2.id]["status"]) == ("pending", "done")
    stored = f"{steps[athlete2.id]['indicators']} {steps[athlete2.id]['lab_code']}"
    assert steps[athlete2.id]["indicators"] and "hemoglobin" not in stored and CODE not in stored
    [appointment] = await sql("SELECT status FROM appointments WHERE id = :i", i=appointment_id)
    assert appointment["status"] == "done"
    assert [e["user_id"] for e in await audit("lab_confirm")] == [clinic.registrar.id]
    journal = str(await audit())
    assert CODE not in journal and "hemoglobin" not in journal


async def test_12_substituted_athlete_id_is_404_and_saves_nothing(clinic, client, athlete, athlete2, web_session, sql):
    await set_code(sql, athlete, CODE)
    await set_code(sql, athlete2, "OTHER-1")
    await clinic.open_case(athlete)
    await clinic.open_case(athlete2)
    web_session(client, clinic.registrar)

    resp = await client.post("/cabinet/lab/confirm", data=form(clinic, athlete_id=athlete2.id))

    assert resp.status_code == 404
    assert {(r["status"], r["indicators"]) for r in (await lab_steps(sql)).values()} == {("pending", None)}


async def test_15_every_card_view_is_journaled_without_medical_data(clinic, client, athlete, web_session, audit):
    case_id = await clinic.open_case(athlete)
    await clinic.pass_step(athlete, "therapist", findings="MARKER-91", result="contraindication")
    doctor = clinic.doctors["therapist"]
    before = len(await audit("case_view"))

    await clinic.card(doctor, case_id)
    web_session(client, clinic.registrar)
    assert (await client.get(f"/cabinet/cases/{case_id}")).status_code == 200
    assert (await client.get(f"/cabinet/athletes/{athlete.id}")).status_code == 200

    views = (await audit("case_view"))[before:]
    assert [(v["user_id"], v["entity_type"], v["entity_id"]) for v in views] == [
        (doctor.id, "case", case_id),
        (clinic.registrar.id, "case", case_id),
    ]
    assert [(v["user_id"], v["entity_id"]) for v in await audit("athlete_card_view")] == [
        (clinic.registrar.id, athlete.id)
    ]
    journal = str(await audit())
    for plain in ("MARKER-91", "contraindication", "основная", "health_group"):
        assert plain not in journal, plain
