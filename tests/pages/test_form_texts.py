"""F-1..F-3: no grey captions under headings, form callout, date fields."""

import pytest

from app.core.exceptions import RateLimited
from app.core.rbac import Role
from app.web.messages import rate_limit_message
from tests.helpers import athlete_payload
from tests.pages.dom import by_id, parse
from tests.schedule.support import HX

ATHLETES = "/cabinet/athletes/new"

PAGES = [
    (Role.ADMIN, "/cabinet/schedule"),
    (Role.ADMIN, "/cabinet/slots"),
    (Role.ADMIN, "/cabinet/appointments"),
    (Role.ATHLETE, "/cabinet/appointments"),
    (Role.ADMIN, ATHLETES),
    (Role.ADMIN, "/cabinet/users/new"),
    (Role.ADMIN, "/cabinet/password"),
]


@pytest.mark.parametrize(("role", "path"), PAGES)
async def test_F1_page_head_has_only_the_title(client, clock, users_by_role, web_session, role, path):
    web_session(client, users_by_role[role])

    root = parse((await client.get(path)).text)

    [head] = root.find_all("header", **{"class": "page-head"})
    assert [c.tag for c in head.children if not isinstance(c, str)] == ["h1"]
    assert not [n for n in root.walk() if "lead" in (n.attrs.get("class") or "") or "page-head__lead" in str(n.attrs)]


@pytest.mark.parametrize("path", ["/login", "/cabinet"])
async def test_F1_EXTRA_login_and_cabinet_start_have_no_caption(client, clock, users_by_role, web_session, path):
    if path == "/cabinet":
        web_session(client, users_by_role[Role.COACH])  # the only role whose cabinet start is a page

    root = parse((await client.get(path)).text)

    [head] = root.find_all("header", **{"class": "page-head"})
    assert [c.tag for c in head.children if not isinstance(c, str)] == ["h1"]


async def test_F2_athlete_form_has_no_format_hint_and_a_callout_before_the_form(client, registrar, web_session):
    web_session(client, registrar)

    resp = await client.get(ATHLETES)
    root = parse(resp.text)

    assert "Формат: дд.мм.гггг" not in resp.text
    callout = by_id(root, "form-callout")
    assert callout is not None and callout.tag == "aside" and callout.attrs.get("role") == "note"
    assert "парол" in callout.text.lower()
    order = [n for n in root.walk() if n.tag == "form" and n.find("input", name="last_name") or n is callout]
    assert order[0] is callout and order[-1].tag == "form"  # read before the form is filled in, on a phone too
    assert root.by_class("hint") == [] and root.find_all("small", **{"class": "hint"}) == []
    assert not [n for n in root.walk() if "h-" in (n.attrs.get("aria-describedby") or "")]


async def test_F2_errors_stay_linked_to_the_field(client, registrar, web_session):
    web_session(client, registrar)

    resp = await client.post(ATHLETES, data=athlete_payload(birth_date="31.02.2004"), headers=HX)

    root = parse(resp.text)
    assert resp.status_code == 422 and "Формат: дд.мм.гггг" not in resp.text
    assert by_id(root, "e-birth_date") is not None
    assert by_id(root, "f-birth_date").attrs["aria-describedby"] == "e-birth_date"


async def test_F3_date_field_is_a_masked_text_input(client, registrar, web_session):
    web_session(client, registrar)

    field = by_id(parse((await client.get(ATHLETES)).text), "f-birth_date")

    assert field.attrs["type"] == "text" and field.attrs["placeholder"] == "дд.мм.гггг"


@pytest.mark.parametrize(
    ("seconds", "tail"),
    [(30, "1 минуту"), (120, "2 минуты"), (300, "5 минут"), (660, "11 минут"), (900, "15 минут"), (1260, "21 минуту")],
)
def test_rate_limit_message_spells_the_minutes(seconds, tail):
    message = rate_limit_message(RateLimited(retry_after=seconds))

    assert message == f"Слишком много попыток, повторите через {tail}"
