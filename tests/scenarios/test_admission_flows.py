"""The four end-to-end scenarios of the certificate and clearance cycle."""

from app.core.rbac import Role
from tests.cases.support import SHORT_ROUTE
from tests.certificates.support import (
    ADMISSION_JOURNAL,
    CERTIFICATE_JOURNAL,
    NOTHING_WRITTEN,
    TERM,
    pdf_pages,
    squeeze,
)
from tests.pages.dom import parse


async def test_scenario_1_full_cycle_with_two_journals(office, pupil, audit):
    # A-1, A-4, A-9
    case_id = await office.submit(pupil)
    certificate = await office.certificate(case_id)
    assert (certificate["status"], certificate["number"]) == ("awaiting", None)

    assert (await office.approve(case_id)).status_code == 303
    number = (await office.certificate(case_id))["number"]
    assert number == "2026-000001"
    assert await office.clinic.case_status(case_id) == "awaiting_conclusion"

    decided = await office.post(
        office.sports_doctor,
        f"/cabinet/admissions/{case_id}",
        {"decision": "admitted", "admitted_training": "true", "valid_until": "02.05.2027"},
    )
    assert decided.status_code == 303, decided.text
    assert await office.clinic.case_status(case_id) == "completed"
    [conclusion] = await office.sql("SELECT number, valid_until::text AS term FROM conclusions")
    assert conclusion == {"number": number, "term": TERM}

    [in_certificates] = await office.journal(office.director, CERTIFICATE_JOURNAL)
    [in_admissions] = await office.journal(office.sports_doctor, ADMISSION_JOURNAL)
    assert in_certificates["Учётный номер"] == in_admissions["Учётный номер"] == number
    assert in_certificates["ФИО"] == in_admissions["ФИО"] == "Пловцов Иван Иванович"
    assert in_certificates["ФИО врача"].startswith("Согласуев")
    assert in_admissions["ФИО врача"].startswith("Допускаев")
    assert in_admissions["Примечание"] == "Допущен до 02.05.2027"
    assert len(await audit("journal_view")) == 2


async def test_scenario_2_return_and_second_approval(office, pupil, audit):
    # A-6, A-7
    comment = "Повторить осмотр: жалобы на одышку"
    case_id = await office.submit(pupil)

    returned = await office.send_back(case_id, ["therapist"], comment)
    assert returned.status_code == 303, returned.text
    step = await office.clinic.step(office.clinic.registrar, case_id, "therapist")
    assert step["status"] == "additional"
    assert await office.clinic.case_status(case_id) == "in_progress"
    certificate = await office.certificate(case_id)
    assert certificate["status"] == "returned"
    stored = certificate["return_comment"]
    assert stored and "одышку" not in stored
    history = await office.sql("SELECT row_to_json(h)::text AS line FROM status_history h")
    assert history and not any("одышку" in row["line"] for row in history)
    assert not any("одышку" in str(row) for row in await audit())

    await office.repeat_step(pupil, "therapist")

    again = await office.certificate(case_id)
    assert (again["id"], again["status"]) == (certificate["id"], "awaiting")
    assert (await office.approve(case_id)).status_code == 303
    assert (await office.certificate(case_id))["number"] == "2026-000001"


async def test_scenario_3_unfinished_step_blocks_and_foreign_cards_hidden(office, pupil, make_user, doctor, admin):
    # A-2, A-3, A-8, A-11
    case_id = await office.submit(pupil, steps=SHORT_ROUTE[:-1])

    assert (await office.get(office.director, f"/cabinet/approvals/{case_id}")).status_code == 404
    early = await office.decide(case_id)
    assert early.status_code == 409, early.text
    assert await office.written() == NOTHING_WRITTEN

    await office.clinic.pass_step(pupil, SHORT_ROUTE[-1])

    listing = await office.get(office.sports_doctor, "/cabinet/admissions")
    assert listing.status_code == 200 and "Пловцов" not in listing.text
    for url in (
        f"/cabinet/admissions/{case_id}",
        f"/documents/{case_id}/certificate.pdf",
        f"/conclusions/{case_id}/pdf",
    ):
        assert (await office.get(office.sports_doctor, url)).status_code == 404, url

    assert (await office.approve(case_id)).status_code == 303
    assert "Пловцов" in (await office.get(office.sports_doctor, "/cabinet/admissions")).text

    await office.sql("UPDATE examinations SET status = 'additional' WHERE case_id = :c AND position = 1", c=case_id)
    blocked = await office.decide(case_id)
    assert blocked.status_code == 409, blocked.text
    assert await office.written() == NOTHING_WRITTEN
    await office.sql("UPDATE examinations SET status = 'done' WHERE case_id = :c AND position = 1", c=case_id)
    assert (await office.decide(case_id)).status_code == 201

    stranger = await make_user(Role.ATHLETE, last_name="Чужаков")
    for url in (f"/documents/{case_id}/certificate.pdf", f"/conclusions/{case_id}/pdf"):
        assert pdf_pages(await office.get(pupil, url))
        assert (await office.get(stranger, url)).status_code == 404, url
        for outsider in (doctor, admin):
            assert (await office.get(outsider, url)).status_code == 403, (url, outsider.role)


async def test_scenario_4_team_sheet_has_no_medical_data(office, pupil, coach, make_user):
    # A-13
    restriction = "Исключить ныряние на глубину"
    finding = "Шум в сердце на вдохе"
    case_id = await office.submit(pupil, findings=finding)
    assert (await office.approve(case_id)).status_code == 303
    decided = await office.decide(case_id, "admitted_restricted", restrictions=restriction)
    assert decided.status_code == 201, decided.text
    other_coach = await make_user(Role.COACH, last_name="Соседов")
    await make_user(Role.ATHLETE, coach_id=other_coach.id, last_name="Посторонних")

    page = await office.get(coach, "/cabinet/team")
    assert page.status_code == 200
    [row] = [r for t in parse(page.text).find_all("tbody") for r in t.find_all("tr")]
    assert [cell.text for cell in row.find_all("td")] == [
        "Пловцов Иван Иванович",
        "Допущен с ограничениями",
        "02.05.2027",
    ]
    printed = " ".join(pdf_pages(await office.get(coach, "/documents/team-sheet.pdf")))
    for part in ("Пловцов", "Допущен с ограничениями", "02.05.2027"):
        assert squeeze(part) in squeeze(printed), part

    forbidden = (restriction, finding, "Группа здоровья", "основная", "123/87", "синусовый", "Посторонних")
    for source in (page.text, printed):
        for secret in forbidden:
            assert squeeze(secret) not in squeeze(source), secret
    assert "143" not in printed and "167" not in printed
