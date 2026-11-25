"""Sign-in through the university account (demo provider)."""

from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.rbac import Role
from app.mai.service import InvalidMaiCode, InvalidMaiState
from app.web import messages
from tests.registration.forms import register_form

STUDENT = "demo-mai-1"
STUDENT_EMAIL = "demo-mai-1@example.com"


def query(location: str, name: str) -> str:
    return parse_qs(urlsplit(location).query)[name][0]


async def sign_in_at_university(client) -> str:
    """Up to the callback address the provider sends the browser to."""
    start = await client.get("/mai/login")
    assert start.status_code == 303
    chosen = await client.post(
        "/mai/demo", data={"subject": STUDENT, "state": query(start.headers["location"], "state")}
    )
    assert chosen.status_code == 303, chosen.text
    return chosen.headers["location"]


async def test_A11_code_works_once_foreign_state_and_switched_off_login_are_refused(client, settings_env, sport, sql):
    settings_env(mai_login="demo")
    squatter = await client.post("/register", data=register_form(sport, email=STUDENT_EMAIL))
    assert squatter.status_code == 409 and await sql("SELECT id FROM users") == []
    callback = await sign_in_at_university(client)
    state_cookie = client.cookies.get("mai_state")
    code = query(callback, "code")

    foreign = await client.get("/mai/callback", params={"code": code, "state": "somebody-elses-state"})
    assert foreign.status_code == 400 and messages.domain_message(InvalidMaiState()) in foreign.text
    assert "access_token" not in client.cookies

    client.cookies.set("mai_state", state_cookie, path="/mai")
    first = await client.get(callback)
    assert first.status_code == 303 and first.headers["location"].startswith("/register?ticket=")

    client.cookies.set("mai_state", state_cookie, path="/mai")
    again = await client.get(callback)
    assert again.status_code == 400 and messages.domain_message(InvalidMaiCode()) in again.text
    assert "access_token" not in client.cookies

    settings_env(mai_login="off")
    for path in ("/mai/login", "/mai/demo", callback):
        assert (await client.get(path)).status_code == 404, path


@pytest.mark.parametrize("role", [Role.ADMIN, Role.DOCTOR])
async def test_A12_staff_account_with_the_same_email_is_never_signed_in(
    client, settings_env, make_user, sport, sql, role
):
    settings_env(mai_login="demo")
    staff = await make_user(role, email=STUDENT_EMAIL)

    landed = await client.get(await sign_in_at_university(client))

    assert landed.status_code == 303 and landed.headers["location"].startswith("/register?ticket=")
    assert "access_token" not in client.cookies
    form = register_form(sport, ticket=query(landed.headers["location"], "ticket"))
    resp = await client.post("/register", data=form)
    assert resp.status_code == 409
    assert "access_token" not in client.cookies
    assert await sql("SELECT id, role FROM users") == [{"id": staff.id, "role": role.value}]
    assert await sql("SELECT user_id FROM athlete_profiles") == []
    assert await sql("SELECT id FROM refresh_tokens") == []
