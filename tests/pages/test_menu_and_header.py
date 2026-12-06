"""M-1..M-8: side menu, user box, header without role."""

import pytest

from app.core.rbac import Role
from app.models.user import User
from app.web.deps import ROLE_LABELS
from app.web.nav import nav_links
from tests.pages.dom import by_id, parse
from tests.schedule.support import at, has_element

SCHEDULE, QUEUE, SLOTS = "Расписание и запись", "Очередь и приход", "Слоты врачей"
REGISTER, CREATE_USER = "Зарегистрировать спортсмена", "Создать пользователя"
ATHLETES, FORM, TEAM = "Спортсмены", "Анкета и согласие", "Моя группа"
LABELS = {  # in display order
    Role.ATHLETE: ["Маршрут", "Моя запись", FORM],
    Role.REGISTRAR: [SCHEDULE, QUEUE, SLOTS, "Анализы", ATHLETES, REGISTER],
    Role.ADMIN: [SCHEDULE, QUEUE, SLOTS, ATHLETES, REGISTER, CREATE_USER, "Журнал действий"],
    Role.DOCTOR: ["Мои пациенты", "Свободные слоты", "Моё расписание"],
    Role.COACH: [TEAM],
    Role.SPORTS_DOCTOR: [],
    Role.DIRECTOR: [],
}


async def cabinet(client, users_by_role, web_session, role, path="/cabinet"):
    web_session(client, users_by_role[role])
    resp = await client.get(path)
    assert resp.status_code == 200
    return parse(resp.text)


@pytest.mark.parametrize("role", list(Role))
async def test_M1_side_menu_holds_exactly_the_nav_links_without_notes(client, clock, users_by_role, web_session, role):
    root = await cabinet(client, users_by_role, web_session, role, "/cabinet/password")

    nav = by_id(root, "side-nav")
    assert nav is not None and nav.tag == "nav" and nav.attrs["aria-label"] == "Разделы"
    assert nav.parent.tag == "aside"
    links = nav.find_all("a")
    expected = nav_links(User(role=role))
    assert [a.attrs["href"] for a in links] == [x.href for x in expected]
    for a, x in zip(links, expected, strict=True):
        assert a.text == x.label and a.attrs["title"] == x.note
    assert by_id(root, "main").tag == "main"


@pytest.mark.parametrize("role", list(Role))
def test_M2_note_is_one_short_sentence_without_a_period(role):
    for link in nav_links(User(role=role)):
        assert 0 < len(link.note) <= 60 and not link.note.endswith(".")


@pytest.mark.parametrize("role", list(Role))
async def test_M2_menu_names_by_role(client, clock, users_by_role, web_session, role):
    root = await cabinet(client, users_by_role, web_session, role, "/cabinet/password")

    names = [a.text for a in by_id(root, "side-nav").find_all("a")]

    assert names == LABELS[role]


async def test_M2_doctor_sees_slots_as_my_schedule_not_my_slots(client, clock, users_by_role, web_session):
    root = await cabinet(client, users_by_role, web_session, Role.DOCTOR, "/cabinet/password")
    menu = by_id(root, "side-nav")

    assert menu.find("a", href="/cabinet/slots").text == "Моё расписание"
    assert "Мои слоты" not in menu.text and "Управление слотами" not in menu.text


async def test_M3_current_section_is_marked_only_on_its_link(client, clock, users_by_role, web_session):
    root = await cabinet(client, users_by_role, web_session, Role.REGISTRAR, "/cabinet/slots")

    marked = [a.attrs["href"] for a in by_id(root, "side-nav").find_all("a") if a.attrs.get("aria-current")]

    assert marked == ["/cabinet/slots"]
    assert by_id(root, "side-nav").find("a", href="/cabinet/slots").attrs["aria-current"] == "page"


async def test_M3_coach_cabinet_start_has_side_menu_and_marks_nothing(client, clock, users_by_role, web_session):
    root = await cabinet(client, users_by_role, web_session, Role.COACH)

    assert "shell__aside--bare" not in by_id(root, "drawer").attrs["class"]  # the menu has a section: desktop column
    assert by_id(root, "menu-toggle") is not None
    assert [a for a in root.find_all("a") if a.attrs.get("aria-current")] == []
    assert [a.attrs["href"] for a in by_id(root, "side-nav").find_all("a")] == ["/cabinet/team"]
    assert by_id(root, "drawer").find("a", href="/cabinet") is not None


@pytest.mark.parametrize("role", [Role.SPORTS_DOCTOR, Role.DIRECTOR])
async def test_M3_role_without_sections_has_drawer_only_menu(client, clock, users_by_role, web_session, role):
    root = await cabinet(client, users_by_role, web_session, role)

    assert "shell__aside--bare" in by_id(root, "drawer").attrs["class"]  # phone drawer, no desktop column
    assert [a for a in root.find_all("a") if a.attrs.get("aria-current")] == []
    assert by_id(root, "side-nav").find_all("a") == []


HOMES = [
    (Role.ADMIN, "/cabinet/schedule"),
    (Role.REGISTRAR, "/cabinet/schedule"),
    (Role.DOCTOR, "/cabinet/slots"),
    (Role.ATHLETE, "/cabinet/route"),
]


@pytest.mark.parametrize(("role", "home"), HOMES)
async def test_M3_cabinet_start_redirects_to_the_main_section(client, clock, users_by_role, web_session, role, home):
    web_session(client, users_by_role[role])

    resp = await client.get("/cabinet")

    assert resp.status_code == 303 and resp.headers["location"] == home
    root = parse((await client.get(home)).text)
    assert [a.attrs["href"] for a in by_id(root, "side-nav").find_all("a") if a.attrs.get("aria-current")] == [home]
    assert by_id(root, "drawer").find("a", href="/cabinet") is None  # no "Главная кабинета" in the phone menu


@pytest.mark.parametrize("role", [Role.ADMIN, Role.REGISTRAR, Role.DOCTOR, Role.ATHLETE, Role.COACH])
async def test_M4_every_menu_link_opens_with_200(client, clock, users_by_role, web_session, role):
    web_session(client, users_by_role[role])

    for link in nav_links(User(role=role)):
        assert (await client.get(link.href)).status_code == 200, link.href


async def test_M5_toggle_button_on_inner_cabinet_pages(client, clock, users_by_role, web_session):
    root = await cabinet(client, users_by_role, web_session, Role.ADMIN, "/cabinet/password")

    button = by_id(root, "menu-toggle")
    assert button is not None and button.tag == "button"
    assert button.attrs["aria-controls"] == "drawer"
    assert "aria-expanded" in button.attrs or ":aria-expanded" in button.attrs


@pytest.mark.parametrize("path", ["/login", "/"])
async def test_M5_guest_pages_have_no_menu(client, path):
    html = (await client.get(path)).text

    assert not has_element(html, "side-nav") and not has_element(html, "menu-toggle")


@pytest.mark.parametrize("role", list(Role))
async def test_M6_cabinet_start_has_no_greeting_and_no_tiles(client, clock, users_by_role, web_session, role):
    web_session(client, users_by_role[role])

    resp = await client.get("/cabinet", follow_redirects=True)

    root = parse(resp.text)
    assert "Здравствуйте" not in by_id(root, "main").text and root.by_class("tile") == []
    assert by_id(root, "next-visit") is None


async def test_M6_coach_sees_a_stub_until_wards_page_exists(client, clock, users_by_role, web_session):
    root = await cabinet(client, users_by_role, web_session, Role.COACH)

    home = by_id(root, "coach-home")
    assert home is not None and "Раздел со статусом допуска подопечных появится позже" in home.text


@pytest.mark.parametrize(("role", "home"), HOMES)
async def test_M6_only_the_coach_has_the_stub(client, clock, users_by_role, web_session, role, home):
    root = await cabinet(client, users_by_role, web_session, role, home)

    assert by_id(root, "coach-home") is None


@pytest.mark.parametrize("role", list(Role))
async def test_M7_user_box_has_name_and_logout_and_header_has_no_role(client, clock, users_by_role, web_session, role):
    root = await cabinet(client, users_by_role, web_session, role, "/cabinet/password")

    header = root.find("header")  # the masthead is the first header of the page
    box = by_id(root, "user-box")
    assert box is not None and box.inside(header)
    assert "Иванов" in box.text and "Иван" in box.text
    out = [f for f in box.find_all("form") if f.attrs.get("action") == "/logout"]
    assert out and "Выйти" in out[0].text
    assert header.by_class("role-badge") == [] and header.by_class("site-nav__role") == []
    for label in ROLE_LABELS.values():
        assert label not in header.text
    assert role.value not in header.text.lower().split()  # no bare "admin"/"doctor" text


@pytest.mark.parametrize("role", list(Role))
async def test_M7_header_outside_the_user_box_has_only_the_brand_link(client, clock, users_by_role, web_session, role):
    root = await cabinet(client, users_by_role, web_session, role, "/cabinet/password")
    header = root.find("header")
    box = by_id(root, "user-box")

    outside = [a for a in header.find_all("a") if not a.inside(box)]

    assert [a.attrs["href"] for a in outside] == ["/cabinet"] and outside[0].text == "АвиаМед"
    assert box.find("a", href="/cabinet/password") is not None


@pytest.mark.parametrize("path", ["/cabinet", "/cabinet/slots", "/cabinet/schedule", "/cabinet/athletes/new"])
async def test_M8_no_inline_style_or_script_code(client, clock, admin, web_session, path):
    web_session(client, admin)

    root = parse((await client.get(path)).text)

    assert [n.tag for n in root.walk() if "style" in n.attrs] == []
    assert [n for n in root.find_all("script") if "src" not in n.attrs] == []


@pytest.mark.parametrize(("signed_in", "target"), [(False, "/"), (True, "/cabinet")])
async def test_unknown_page_is_html_for_a_browser(client, athlete, web_session, signed_in, target):
    if signed_in:
        web_session(client, athlete)

    resp = await client.get("/no-such-page", headers={"Accept": "text/html"})

    assert resp.status_code == 404 and "text/html" in resp.headers["content-type"]
    assert by_id(parse(resp.text), "main").find("a", href=target) is not None


async def test_unknown_path_stays_json_for_api_clients(client):
    resp = await client.get("/no-such-page")

    assert resp.status_code == 404 and resp.json() == {"detail": "Not Found"}


async def test_athlete_appointments_without_records_offer_booking(client, clock, athlete, web_session):
    web_session(client, athlete)

    resp = await client.get("/cabinet/appointments")

    block = by_id(parse(resp.text), "upcoming-appointments")
    assert "Предстоящих записей нет" in block.text and block.find("a", href="/cabinet/route") is not None


async def test_athlete_appointments_show_only_own_active_appointments_as_upcoming(
    client, clock, athlete, athlete2, doctor, make_slot, make_booking, force_status, web_session
):
    cancelled = await make_booking(await make_slot(doctor, at(9)), athlete)
    await force_status(cancelled, "cancelled")
    await make_booking(await make_slot(doctor, at(10)), athlete2)
    await make_booking(await make_slot(doctor, at(11)), athlete)
    web_session(client, athlete)

    resp = await client.get("/cabinet/appointments")

    block = by_id(parse(resp.text), "upcoming-appointments")
    assert "03.11.2026" in block.text and "11:00–" in block.text
    assert "09:00" not in block.text and "10:00" not in block.text
