"""Rights on the athlete and team pages: other roles, foreign records, medical fields."""

import pytest

from app.core.rbac import Role
from tests.pages.dom import parse
from tests.registration.forms import roster_row

A, R, C, ATH = Role.ADMIN, Role.REGISTRAR, Role.COACH, Role.ATHLETE
CARD = "/cabinet/athletes/{id}"
PRINT = "/cabinet/print/application"


@pytest.mark.parametrize(
    ("method", "path", "allowed", "form"),
    [
        ("get", "/cabinet/athletes", {A, R}, None),
        ("get", CARD, {A, R}, None),
        ("post", CARD, {R}, {"last_name": "Чужой"}),
        ("post", CARD + "/approve", {R}, {"coach_id": "{coach}"}),
        ("get", "/cabinet/team", {C}, None),
        ("get", "/cabinet/team/template.xlsx", {C}, None),
        ("post", "/cabinet/team", {C}, roster_row()),
        ("post", "/cabinet/team/import", {C}, {}),
        ("get", PRINT + "?athlete_id={id}", {R, ATH}, None),
    ],
    ids=["list", "card", "edit", "approve", "team", "template", "add_row", "import", "print"],
)
async def test_A9_A14_page_is_open_to_its_roles_and_403_for_the_rest(
    client, users_by_role, web_session, sql, method, path, allowed, form
):
    athlete = users_by_role[ATH]
    await sql("UPDATE athlete_profiles SET approval_status = 'pending' WHERE user_id = :u", u=athlete.id)
    url = path.format(id=athlete.id)
    if form and "coach_id" in form:
        form = {"coach_id": str(users_by_role[C].id)}

    for role, user in users_by_role.items():
        web_session(client, user)
        if role not in allowed:
            resp = await client.request(method, url, data=form)
            assert resp.status_code == 403, role
        elif method == "get":
            assert (await client.get(url)).status_code == 200, role

    assert await sql("SELECT approval_status FROM athlete_profiles") == [{"approval_status": "pending"}]
    assert await sql("SELECT id FROM users WHERE last_name = 'Чужой'") == []
    assert await sql("SELECT id FROM coach_roster") == []


async def test_A9_admin_never_sees_lab_code_or_health_group(client, registrar, admin, athlete, web_session):
    card = CARD.format(id=athlete.id)
    web_session(client, registrar)
    saved = await client.post(card, data={"lab_code": "LAB-SECRET-9", "health_group": "3"})
    assert saved.status_code == 303

    def medical(html: str) -> dict[str, str]:
        rows = parse(html).find_all("div")
        return {
            r.find("dt").text.strip(): r.find("dd").text.strip()
            for r in rows
            if r.find("dt") and r.find("dd") and r.find("dt").text.strip() in ("Шифр лаборатории", "Группа здоровья")
        }

    assert medical((await client.get(card)).text) == {"Шифр лаборатории": "LAB-SECRET-9", "Группа здоровья": "3"}
    web_session(client, admin)
    seen = await client.get(card)
    listing = await client.get("/cabinet/athletes")

    assert seen.status_code == 200 and listing.status_code == 200
    assert "LAB-SECRET-9" not in seen.text + listing.text
    assert not any(medical(seen.text).values())


async def test_A14_foreign_or_missing_record_is_404(client, athlete, make_user, registrar, coach, web_session):
    other = await make_user(Role.ATHLETE, last_name="Посторонний")
    web_session(client, athlete)

    own = await client.get(f"{PRINT}?athlete_id={athlete.id}")
    foreign = await client.get(f"{PRINT}?athlete_id={other.id}")

    assert own.status_code == 200
    assert foreign.status_code == 404 and "Посторонний" not in foreign.text
    web_session(client, registrar)
    for not_an_athlete in (coach.id, 999999):
        assert (await client.get(CARD.format(id=not_an_athlete))).status_code == 404
