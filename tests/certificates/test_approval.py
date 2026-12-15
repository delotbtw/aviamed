"""The director's approval: one record number per certificate, no repeated decisions."""

from app.core.rbac import Role
from tests.schedule.support import gather


async def test_two_parallel_approvals_give_one_number(office, pupil, audit):
    # A-4
    case_id = await office.submit(pupil)
    office.web_session(office.client, office.director)

    url = f"/cabinet/approvals/{case_id}/approve"
    responses = await gather(office.client.post(url), office.client.post(url))

    assert sorted(r.status_code for r in responses) == [303, 409], [r.text for r in responses]
    assert (await office.certificate(case_id))["number"] == "2026-000001"
    assert await office.sql("SELECT year, last_value FROM record_counters") == [{"year": 2026, "last_value": 1}]
    assert len(await audit("certificate_approve")) == 1


async def test_parallel_approvals_of_two_cases_give_consecutive_numbers(office, pupil, make_user):
    # A-5
    second = await make_user(Role.ATHLETE, last_name="Бегунов")
    first_case = await office.submit(pupil)
    office.clinic.doctors = {
        key: await make_user(Role.DOCTOR, specialty_id=await _specialty_of(office, user.id), last_name=f"Дежурный{key}")
        for key, user in office.clinic.doctors.items()
    }
    second_case = await office.submit(second)
    office.web_session(office.client, office.director)

    responses = await gather(
        *(office.client.post(f"/cabinet/approvals/{c}/approve") for c in (first_case, second_case))
    )

    assert [r.status_code for r in responses] == [303, 303], [r.text for r in responses]
    numbers = sorted([(await office.certificate(c))["number"] for c in (first_case, second_case)])
    assert numbers == ["2026-000001", "2026-000002"]


async def _specialty_of(office, user_id: int) -> int:
    [row] = await office.sql("SELECT specialty_id FROM doctor_profiles WHERE user_id = :u", u=user_id)
    return row["specialty_id"]


async def test_return_needs_a_step_and_a_comment(office, pupil):
    # spec section 3: at least one step and a comment
    case_id = await office.submit(pupil)

    for codes, comment in (([], "Повторить"), (["therapist"], "   ")):
        response = await office.send_back(case_id, codes, comment)
        assert response.status_code == 422, (codes, comment, response.text)

    assert (await office.certificate(case_id))["status"] == "awaiting"
    assert await office.clinic.case_status(case_id) == "awaiting_approval"
    assert (await office.clinic.step(office.clinic.registrar, case_id, "therapist"))["status"] == "done"


async def test_approved_certificate_cannot_be_returned_or_approved_again(office, pupil):
    # spec section 3: a repeated click is a conflict
    case_id = await office.approved_case(pupil)
    before = await office.certificate(case_id)

    assert (await office.send_back(case_id, ["therapist"], "Передумал")).status_code == 409
    assert (await office.approve(case_id)).status_code == 409

    assert await office.certificate(case_id) == before
    assert (await office.clinic.step(office.clinic.registrar, case_id, "therapist"))["status"] == "done"
