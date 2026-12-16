"""The sports doctor's decision: atomic journals, the term, restrictions, access to the journals."""

from datetime import timedelta

from sqlalchemy.exc import DBAPIError

from tests.certificates.support import ADMISSION_JOURNAL, CERTIFICATE_JOURNAL, NOTHING_WRITTEN
from tests.schedule.support import NOW, gather


async def test_failed_second_journal_insert_rolls_everything_back(office, pupil, audit):
    # A-9
    case_id = await office.approved_case(pupil)
    await office.sql(
        "CREATE OR REPLACE FUNCTION test_journal_fails() RETURNS trigger LANGUAGE plpgsql AS "
        "$$ BEGIN RAISE EXCEPTION 'journal is broken'; END $$"
    )
    await office.sql(
        "CREATE TRIGGER test_fail BEFORE INSERT ON admission_journal FOR EACH ROW EXECUTE FUNCTION test_journal_fails()"
    )
    try:
        try:
            response = await office.decide(case_id)
            assert response.status_code >= 500, response.text
        except DBAPIError as error:
            assert "journal is broken" in str(error)
    finally:
        await office.sql("DROP TRIGGER IF EXISTS test_fail ON admission_journal")
        await office.sql("DROP FUNCTION IF EXISTS test_journal_fails()")

    assert await office.written() == NOTHING_WRITTEN
    assert await office.clinic.case_status(case_id) == "awaiting_conclusion"
    assert await audit("conclusion_issue") == []

    assert (await office.decide(case_id)).status_code == 201
    assert set((await office.written()).values()) == {1}


async def test_term_is_from_tomorrow_up_to_one_year(office, pupil):
    # A-10
    case_id = await office.approved_case(pupil)

    for wrong in ("2027-11-03", "2026-11-02"):
        response = await office.decide(case_id, valid_until=wrong)
        assert response.status_code == 422, (wrong, response.text)
    assert await office.written() == NOTHING_WRITTEN

    assert (await office.decide(case_id, valid_until="2027-11-02")).status_code == 201


async def test_restrictions_without_text_are_rejected(office, pupil):
    # A-10
    case_id = await office.approved_case(pupil)

    for text in (None, "   "):
        response = await office.decide(case_id, "admitted_restricted", restrictions=text)
        assert response.status_code == 422, (text, response.text)

    assert await office.written() == NOTHING_WRITTEN
    assert await office.clinic.case_status(case_id) == "awaiting_conclusion"


async def test_two_parallel_decisions_leave_one_record(office, pupil):
    # EXTRA: a double click of the sports doctor
    case_id = await office.approved_case(pupil)

    responses = await gather(office.decide(case_id), office.decide(case_id, "not_admitted"))

    assert sorted(r.status_code for r in responses) == [201, 409], [r.text for r in responses]
    assert set((await office.written()).values()) == {1}


async def test_each_journal_is_closed_to_the_other_role(office, pupil):
    # A-15
    await office.completed_case(pupil)

    for user, url in ((office.director, ADMISSION_JOURNAL), (office.sports_doctor, CERTIFICATE_JOURNAL)):
        response = await office.get(user, url)
        assert response.status_code == 403, (url, response.status_code)
        assert "Пловцов" not in response.text


async def test_refusal_has_no_term_and_admits_to_nothing(office, pupil):
    # EXTRA: spec sections 2 and 3, refusal
    case_id = await office.approved_case(pupil)

    assert (await office.decide(case_id, "not_admitted", valid_until="2027-05-02")).status_code == 422
    response = await office.decide(case_id, "not_admitted")

    assert response.status_code == 201, response.text
    assert response.json()["admitted_training"] is False and response.json()["valid_until"] is None
    [row] = await office.journal(office.sports_doctor, ADMISSION_JOURNAL)
    assert row["Примечание"] == "Не допущен"


async def test_term_expiry_is_computed_when_read(office, pupil, coach, clock):
    # EXTRA: spec section 3, the last day still counts
    await office.completed_case(pupil, valid_until="2026-11-10")

    clock.set(NOW + timedelta(days=8))
    assert "Срок истёк" not in (await office.get(coach, "/cabinet/team")).text
    clock.set(NOW + timedelta(days=9))
    assert "Срок истёк" in (await office.get(coach, "/cabinet/team")).text


async def test_admission_to_nothing_is_rejected_and_explained_on_the_page(office, pupil):
    case_id = await office.approved_case(pupil)

    for decision in ("admitted", "admitted_restricted"):
        assert (await office.decide(case_id, decision, admitted_training=False)).status_code == 422
    form = {"decision": "admitted", "valid_until": "02.05.2027"}
    page = await office.post(office.sports_doctor, f"/cabinet/admissions/{case_id}", form)

    assert page.status_code == 422 and "Отметьте, к чему допущен спортсмен" in page.text
    assert await office.written() == NOTHING_WRITTEN
