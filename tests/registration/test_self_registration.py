"""Self-registration: match with a coach's list, approval, validation, rate limit, audit."""

import pytest

from app.core.rbac import Role
from tests.conftest import UserInfo
from tests.helpers import STRONG_PASSWORD, athlete_payload
from tests.pages.dom import parse
from tests.registration.forms import register_form, roster_row
from tests.schedule.support import at, book, set_proxy

REGISTER = "/register"
TEAM = "/cabinet/team"


async def account(sql, email: str = "newcomer@example.com") -> UserInfo:
    [row] = await sql("SELECT id FROM users WHERE email = :e", e=email)
    return UserInfo(row["id"], email, STRONG_PASSWORD, Role.ATHLETE)


async def profile(sql, user_id: int) -> dict:
    [row] = await sql("SELECT approval_status, coach_id, sport_id FROM athlete_profiles WHERE user_id = :u", u=user_id)
    return row


async def test_A7_athlete_from_a_coach_list_is_approved_and_only_that_coach_sees_him(
    client, coach, make_user, other_sport, web_session, sql
):
    stranger = await make_user(Role.COACH)
    web_session(client, coach)
    added = await client.post(TEAM, data=roster_row(last_name="Ёлкин", first_name="Артём"))
    assert added.status_code == 303
    client.cookies.clear()

    resp = await client.post(REGISTER, data=register_form(other_sport, last_name="елкин ", first_name="артем"))

    assert resp.status_code == 303
    athlete = await account(sql)
    stored = await profile(sql, athlete.id)
    assert (stored["approval_status"], stored["coach_id"]) == ("approved", coach.id)
    assert stored["sport_id"] != other_sport  # the coach's sport wins over the typed one
    web_session(client, coach)
    mine = parse((await client.get(TEAM)).text).find("main").find_all("tr")
    assert len(mine) == 2  # the header and one row: the list entry and the account are one person
    web_session(client, stranger)
    assert "лкин" not in (await client.get(TEAM)).text  # A-14: another coach's list stays private


async def test_A8_A9_pending_athlete_signs_in_but_books_only_after_registrar_approval(
    client, clock, coach, registrar, doctor, sport, make_slot, web_session, sql
):
    set_proxy(registrar)
    slot = await make_slot(doctor, at(10))

    resp = await client.post(REGISTER, data=register_form(sport))

    assert resp.status_code == 303 and client.cookies.get("access_token")
    assert (await client.get("/cabinet/appointments")).status_code == 200
    athlete = await account(sql)
    assert (await profile(sql, athlete.id))["approval_status"] == "pending"
    for actor in (athlete, registrar):
        refused = await book(client, actor, slot, athlete)
        assert refused.status_code == 409 and refused.json()["detail"], actor.role
    assert await sql("SELECT id FROM appointments") == []

    web_session(client, registrar)
    approved = await client.post(f"/cabinet/athletes/{athlete.id}/approve", data={"coach_id": str(coach.id)})

    assert approved.status_code == 303
    assert (await profile(sql, athlete.id))["approval_status"] == "approved"
    assert (await book(client, athlete, slot)).status_code == 201


@pytest.mark.parametrize(
    "overrides",
    [
        {"consent": ""},
        {"birth_date": "05.05.2012"},
        {"birth_date": "05.05.2012", "representative_name": "   "},
    ],
    ids=["no_consent", "minor_without_representative", "minor_blank_representative"],
)
async def test_A10_registration_without_consent_or_representative_is_422(client, sport, sql, overrides):
    resp = await client.post(REGISTER, data=register_form(sport, **overrides))

    assert resp.status_code == 422
    assert await sql("SELECT id FROM users") == []
    assert await sql("SELECT id FROM consents") == []
    # the same form becomes valid once what is missing is added
    fixed = register_form(sport, **{**overrides, "consent": "on", "representative_name": "Пробная Зоя"})
    assert (await client.post(REGISTER, data=fixed)).status_code == 303


async def test_A15_21st_registration_from_one_address_is_429(client, sport, sql):
    for attempt in range(20):
        resp = await client.post(REGISTER, data=register_form(sport, consent=""))
        assert resp.status_code == 422, attempt

    resp = await client.post(REGISTER, data=register_form(sport))

    assert resp.status_code == 429 and int(resp.headers["retry-after"]) > 0
    assert await sql("SELECT id FROM users") == []


async def test_A16_audit_log_holds_no_names_dates_or_identifiers(
    client, coach, registrar, sport, web_session, audit, sql
):
    web_session(client, coach)
    assert (await client.post(TEAM, data=roster_row(last_name="Макетный"))).status_code == 303
    client.cookies.clear()
    form = register_form(sport, phone="+79995554433", lab_code="LAB-777-X")
    assert (await client.post(REGISTER, data=form)).status_code == 303
    athlete = await account(sql)
    web_session(client, registrar)
    card = f"/cabinet/athletes/{athlete.id}"
    assert (await client.post(f"{card}/approve", data={"coach_id": str(coach.id)})).status_code == 303
    assert (await client.post(card, data={"birth_date": "23.08.1998"})).status_code == 303

    rows = await audit()

    actions = {row["action"] for row in rows}
    assert {
        "roster_add",
        "athlete_self_register",
        "consent_create",
        "athlete_approve",
        "athlete_card_update",
    } <= actions
    dump = str(rows)
    for secret in (
        "Пробный",
        "Макетный",
        "Тимур",
        "1999-04-17",
        "17.04.1999",
        "1998-08-23",
        "23.08.1998",
        "79995554433",
        "LAB-777",
        "newcomer@example.com",
    ):
        assert secret not in dump, secret


@pytest.mark.parametrize("staff_picks_coach", [True, False])
async def test_athlete_registered_by_staff_is_not_approved_a_second_time(
    client, coach, make_user, registrar, sport, web_session, sql, staff_picks_coach
):
    other = await make_user(Role.COACH)
    for owner in (coach, other):
        web_session(client, owner)
        assert (await client.post(TEAM, data=roster_row())).status_code == 303
    client.cookies.clear()
    extra = {"coach_id": coach.id} if staff_picks_coach else {}
    payload = athlete_payload(last_name="Пробный", first_name="Тимур", birth_date="1999-04-17", **extra)
    created = await client.post("/users/athletes", json=payload, headers=registrar.headers)
    assert created.status_code == 201, created.text

    resp = await client.post(REGISTER, data=register_form(sport))

    assert resp.status_code == 303
    athlete = await account(sql)
    assert (await profile(sql, athlete.id))["approval_status"] == "pending"
    assert await sql("SELECT id FROM medical_cases WHERE athlete_id = :a", a=athlete.id) == []
    linked = await sql("SELECT coach_id FROM coach_roster WHERE athlete_id = :a", a=created.json()["id"])
    assert linked == ([{"coach_id": coach.id}] if staff_picks_coach else [])
