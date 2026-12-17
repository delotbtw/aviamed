"""Printed forms: the sample mark, what must never be printed, access and the audit of downloads."""

from tests.cases.support import DOCTOR_SURNAMES, SHORT_ROUTE
from tests.certificates.support import SAMPLE_MARK, pdf_pages, squeeze

OGRN = "1027700000001"


def _urls(case_id: int) -> dict[str, str]:
    return {
        "certificate_pdf": f"/documents/{case_id}/certificate.pdf",
        "conclusion_pdf": f"/conclusions/{case_id}/pdf",
        "team_pdf": "/documents/team-sheet.pdf",
    }


async def _download_all(office, case_id: int, pupil, coach) -> dict:
    readers = {"certificate_pdf": pupil, "conclusion_pdf": pupil, "team_pdf": coach}
    return {name: await office.get(readers[name], url) for name, url in _urls(case_id).items()}


async def test_every_page_is_marked_as_a_sample_and_cyrillic_is_readable(office, pupil, coach):
    # A-12
    case_id = await office.completed_case(pupil)

    for name, response in (await _download_all(office, case_id, pupil, coach)).items():
        pages = pdf_pages(response)
        assert pages and all(SAMPLE_MARK in page for page in pages), (name, pages)
        assert "Пловцов" in " ".join(pages), name
        assert response.headers["cache-control"] == "no-store", name
        assert response.headers["content-disposition"].isascii(), name


async def test_no_ogrn_and_no_doctor_surname_in_any_pdf(office, pupil, coach, settings_env):
    # A-12
    settings_env(org_ogrn=OGRN)
    case_id = await office.completed_case(pupil)

    for name, response in (await _download_all(office, case_id, pupil, coach)).items():
        text = squeeze(" ".join(pdf_pages(response)))
        for secret in (OGRN, "ОГРН", *DOCTOR_SURNAMES, "Согласуев", "Допускаев"):
            assert squeeze(secret) not in text, (name, secret)


async def test_each_download_is_audited(office, pupil, coach, audit):
    # A-14
    case_id = await office.completed_case(pupil)

    await _download_all(office, case_id, pupil, coach)

    expected = {
        "certificate_pdf": (pupil.id, case_id),
        "conclusion_pdf": (pupil.id, case_id),
        "team_pdf": (coach.id, coach.id),
    }
    for action, (user_id, entity_id) in expected.items():
        [row] = await audit(action)
        assert (row["user_id"], row["entity_id"]) == (user_id, entity_id), action


async def test_coach_and_director_get_no_document_outside_their_rights(office, pupil, coach, audit):
    # A-11
    case_id = await office.completed_case(pupil)
    urls = _urls(case_id)

    for user, name in ((coach, "certificate_pdf"), (coach, "conclusion_pdf"), (office.director, "conclusion_pdf")):
        response = await office.get(user, urls[name])
        assert response.status_code == 403, (user.role, name, response.status_code)

    assert await audit("certificate_pdf") == [] and await audit("conclusion_pdf") == []


async def test_documents_that_are_not_ready_are_not_found(office, pupil, registrar, audit):
    # A-3, spec section 4: only approved / only completed
    case_id = await office.submit(pupil)
    urls = _urls(case_id)

    for user in (pupil, registrar, office.director):
        assert (await office.get(user, urls["certificate_pdf"])).status_code == 404, user.role
    assert await audit("certificate_pdf") == []

    assert (await office.approve(case_id)).status_code == 303
    assert pdf_pages(await office.get(registrar, urls["certificate_pdf"]))
    assert (await office.get(pupil, urls["conclusion_pdf"])).status_code == 404


async def test_step_without_an_overall_result_is_printed_as_performed(office, pupil, registrar):
    case_id = await office.submit(pupil)
    lab = office.clinic.exam["lab_tests"]
    await office.sql("UPDATE examinations SET result = NULL WHERE case_id = :c AND exam_type_id = :t", c=case_id, t=lab)
    assert (await office.approve(case_id)).status_code == 303
    [exam] = await office.sql("SELECT name FROM exam_types WHERE id = :t", t=lab)

    url = _urls(case_id)["certificate_pdf"]
    text = squeeze(" ".join(pdf_pages(await office.get(registrar, url))))

    assert squeeze(f"{exam['name']} 02.11.2026 выполнено") in text, text
    assert text.count("выполнено") == 1, text
    assert text.count("норма") == len(SHORT_ROUTE) - 1, text
