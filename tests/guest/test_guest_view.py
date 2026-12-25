"""View-only entry from the landing page: who gets in, and that nothing can be changed."""

import re
from datetime import timedelta

import pytest

from app.auth.guest import GUEST_ACCOUNTS
from app.core.access_tokens import build_access_tokens
from app.core.config import get_settings
from app.core.exceptions import ViewOnly
from app.core.rbac import Role
from app.main import app
from tests.helpers import set_cookie_headers

REFUSED = str(ViewOnly())


@pytest.fixture
def demo_on(settings_env):
    settings_env(guest_view="demo")


@pytest.fixture
def make_guests(make_user):
    async def make() -> dict[Role, object]:
        return {role: await make_user(role, email=email) for role, email in GUEST_ACCOUNTS.items()}

    return make


async def enter(client, role: str):
    client.cookies.clear()
    return await client.post("/guest", data={"role": role})


async def test_each_of_the_five_roles_enters_without_a_refresh_token(client, demo_on, make_guests, sql, audit):
    accounts = await make_guests()

    for role, account in accounts.items():
        client.cookies.clear()
        client.cookies.set("refresh_token", "left-from-before", path="/auth")
        resp = await client.post("/guest", data={"role": role.value})
        start = "/cabinet/patients" if role is Role.DOCTOR else "/cabinet"
        assert resp.status_code == 303 and resp.headers["location"] == start, role
        cookies = set_cookie_headers(resp)
        assert "Max-Age=7200" in cookies["access_token"] and 'refresh_token=""' in cookies["refresh_token"]
        claims = build_access_tokens(get_settings()).parse(client.cookies.get("access_token"))
        assert claims.view_only and claims.user_id == account.id
        page = await client.get("/cabinet", follow_redirects=True)
        assert page.status_code == 200 and "Режим просмотра" in page.text and "Сменить роль" in page.text
        landing = await client.get("/")
        assert landing.text.count('name="role"') == 5, role

    assert await sql("SELECT id FROM refresh_tokens") == []
    assert [row["user_id"] for row in await audit("guest_login")] == [a.id for a in accounts.values()]


async def test_other_roles_unknown_and_unfit_accounts_are_refused(client, demo_on, make_user, audit):
    await make_user(Role.ADMIN, email="demo-admin@example.com")
    await make_user(Role.REGISTRAR, email="demo-registrar@example.com")
    await make_user(Role.DOCTOR, email=GUEST_ACCOUNTS[Role.DOCTOR], is_active=False)
    await make_user(Role.ADMIN, email=GUEST_ACCOUNTS[Role.DIRECTOR])  # the role in the database does not match

    for role in ("admin", "registrar", "doctor", "director", "coach", "", "demo-admin@example.com"):
        resp = await enter(client, role)
        assert resp.status_code == 403 and "access_token" not in client.cookies, role
    foreign = await client.post("/guest", data={"role": "athlete"}, headers={"Origin": "https://evil.example"})

    assert foreign.status_code == 403 and await audit("guest_login") == []


async def test_switched_off_there_is_no_entry_and_an_issued_token_is_dead(client, settings_env, make_guests, coach):
    settings_env(guest_view="demo")
    await make_guests()
    await enter(client, "coach")
    token = client.cookies.get("access_token")
    settings_env(guest_view="off")

    assert (await client.get("/")).text.count('name="role"') == 0
    assert (await client.post("/guest", data={"role": "coach"})).status_code == 404
    client.cookies.set("access_token", token, path="/")
    page = await client.get("/cabinet/team")
    assert page.status_code == 303 and page.headers["location"].startswith("/auth/session")
    client.cookies.clear()
    api = await client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert api.status_code == 401


# Sign-in and sign-out forms: they do not act as the visitor's account.
PUBLIC_WRITES = {
    "/guest",
    "/login",
    "/logout",
    "/auth/web-logout",
    "/auth/login",
    "/auth/refresh",
    "/auth/logout",
    "/register",
    "/mai/demo",
}


def unsafe_routes(routes=None, prefix=""):
    """Every (method, path) of the application that changes something, included routers too."""
    for route in app.routes if routes is None else routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from unsafe_routes(included.routes, prefix + route.include_context.prefix)
            continue
        for method in (getattr(route, "methods", None) or set()) & {"POST", "PUT", "PATCH", "DELETE"}:
            path = prefix + route.path
            if path not in PUBLIC_WRITES:
                yield method, re.sub(r"\{[^}]+\}", "1", path)


async def test_no_write_goes_through_by_cookie_or_bearer_and_the_database_stays(client, demo_on, make_guests, sql):
    accounts = await make_guests()
    routes = sorted(set(unsafe_routes()))
    assert {"/cabinet/approvals/1/approve", "/examinations/result", "/auth/change-password"} <= {p for _, p in routes}

    async def snapshot():
        return (
            await sql("SELECT id, password_hash, updated_at FROM users ORDER BY id"),
            await sql("SELECT count(*) FROM audit_log WHERE action <> 'guest_login'"),
        )

    before = await snapshot()
    password = {"old_password": accounts[Role.ATHLETE].password, "new_password": "An0ther-Passw0rd-x"}
    for role in accounts:
        await enter(client, role.value)
        token = client.cookies.get("access_token")
        sent = [({}, True), ({"HX-Request": "true"}, True), ({"Authorization": f"Bearer {token}"}, False)]
        for headers, by_cookie in sent:
            client.cookies.clear()
            if by_cookie:
                client.cookies.set("access_token", token, path="/")
            for method, path in routes:
                resp = await client.request(method, path, data=password, headers=headers)
                if not by_cookie and path.startswith("/cabinet"):  # pages take the cookie only
                    assert resp.headers["location"].startswith("/auth/session"), (role, path)
                    continue
                assert resp.status_code == 403, (role, method, path, resp.status_code, resp.text[:200])
                assert resp.json()["detail"] == REFUSED and resp.headers["x-view-only"] == "1"

    assert await snapshot() == before


async def test_logout_works_and_an_ordinary_sign_in_writes_as_before(client, demo_on, make_guests):
    accounts = await make_guests()
    await enter(client, "athlete")

    left = await client.post("/logout", follow_redirects=True)
    assert left.status_code == 200 and "access_token" not in client.cookies

    await enter(client, "athlete")
    form = await client.get("/login")
    assert form.status_code == 200 and "data-view-only" not in form.text
    athlete = accounts[Role.ATHLETE]
    signed = await client.post("/login", data={"email": athlete.email, "password": athlete.password})
    assert signed.status_code == 303
    claims = build_access_tokens(get_settings()).parse(client.cookies.get("access_token"))
    assert not claims.view_only
    changed = await client.post(
        "/auth/change-password",
        json={"old_password": athlete.password, "new_password": "An0ther-Passw0rd-x"},
        headers={"Authorization": f"Bearer {client.cookies.get('access_token')}"},
    )
    assert changed.status_code == 204


async def test_a_whole_audience_behind_one_address_gets_in(client, demo_on, make_guests):
    await make_guests()

    codes = [(await enter(client, "director")).status_code for _ in range(40)]

    assert codes == [303] * 40


async def test_an_expired_visit_ends(client, demo_on, make_guests):
    accounts = await make_guests()
    coach = accounts[Role.COACH]
    stale = build_access_tokens(get_settings()).issue_view_only(coach.id, "coach", timedelta(seconds=-1))
    client.cookies.set("access_token", stale, path="/")

    page = await client.get("/cabinet/team")

    assert page.status_code == 303
