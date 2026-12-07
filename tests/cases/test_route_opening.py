"""Approval of an athlete opens one case holding a copy of the configured route."""

from app.core.rbac import Role
from tests.cases.support import SHORT_ROUTE
from tests.conftest import UserInfo
from tests.helpers import STRONG_PASSWORD
from tests.registration.forms import register_form, roster_row

REGISTER = "/register"


async def newcomer(sql) -> UserInfo:
    email = "newcomer@example.com"
    [row] = await sql("SELECT id FROM users WHERE email = :e", e=email)
    return UserInfo(row["id"], email, STRONG_PASSWORD, Role.ATHLETE)


async def route_of(sql, athlete_id: int) -> list[tuple[str, str]]:
    rows = await sql(
        "SELECT t.code, e.status FROM examinations e JOIN medical_cases c ON c.id = e.case_id "
        "JOIN exam_types t ON t.id = e.exam_type_id WHERE c.athlete_id = :a ORDER BY c.id, e.position",
        a=athlete_id,
    )
    return [(r["code"], r["status"]) for r in rows]


async def cases_of(sql, athlete_id: int) -> list[dict]:
    return await sql("SELECT id, status, opened_by FROM medical_cases WHERE athlete_id = :a", a=athlete_id)


async def test_1_self_registration_matched_with_a_coach_list_opens_one_route(
    clinic, client, coach, sport, web_session, sql, audit
):
    web_session(client, coach)
    assert (await client.post("/cabinet/team", data=roster_row())).status_code == 303
    client.cookies.clear()

    resp = await client.post(REGISTER, data=register_form(sport))

    assert resp.status_code == 303, resp.text
    athlete = await newcomer(sql)
    [case] = await cases_of(sql, athlete.id)
    assert (case["status"], case["opened_by"]) == ("registered", athlete.id)
    assert await route_of(sql, athlete.id) == [(code, "pending") for code in SHORT_ROUTE]
    assert [r["entity_id"] for r in await audit("case_open")] == [case["id"]]
    again = await client.post("/cases", json={"athlete_id": athlete.id}, headers=clinic.registrar.headers)
    assert again.status_code == 409
    assert len(await cases_of(sql, athlete.id)) == 1


async def test_1_registrar_approval_opens_the_route_once(clinic, client, coach, sport, web_session, sql):
    assert (await client.post(REGISTER, data=register_form(sport))).status_code == 303
    athlete = await newcomer(sql)
    assert await cases_of(sql, athlete.id) == []  # pending: no case yet

    web_session(client, clinic.registrar)
    approve = f"/cabinet/athletes/{athlete.id}/approve"
    first = await client.post(approve, data={"coach_id": str(coach.id)})
    second = await client.post(approve, data={"coach_id": str(coach.id)})

    assert first.status_code == 303, first.text
    assert second.status_code != 303
    [case] = await cases_of(sql, athlete.id)
    assert case["opened_by"] == clinic.registrar.id
    assert await route_of(sql, athlete.id) == [(code, "pending") for code in SHORT_ROUTE]


async def test_2_full_program_route_is_copied_and_template_edits_do_not_touch_it(clinic, athlete, settings_env, sql):
    settings_env(route_program="umo")

    case_id = await clinic.open_case(athlete)

    before = (await clinic.card(clinic.registrar, case_id))["steps"]
    assert len(before) == 25 and sum(s["is_required"] for s in before) == 17
    assert [s["position"] for s in before] == list(range(1, 26))
    await sql("UPDATE exam_program_items SET is_required = false, position = position + 100")
    await sql("DELETE FROM exam_program_items WHERE exam_type_id = :t", t=clinic.exam["therapist"])
    assert (await clinic.card(clinic.registrar, case_id))["steps"] == before
