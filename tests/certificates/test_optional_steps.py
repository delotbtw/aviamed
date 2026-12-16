"""Examinations done "when indicated" (full program only) still cannot break a certificate."""

import pytest_asyncio

from tests.schedule.support import NOW, at

OPTIONAL = "holter_monitoring"


@pytest_asyncio.fixture
async def full_route(office, pupil, settings_env):
    """A full-program case with the optional step booked: (case id, appointment id of that step)."""
    settings_env(route_program="umo")
    clinic = office.clinic
    case_id = await clinic.open_case(pupil)
    [row] = await office.sql("SELECT id FROM exam_types WHERE code = :c", c=OPTIONAL)
    clinic.exam[OPTIONAL] = row["id"]
    appointment_id = await clinic.appoint(pupil, OPTIONAL, at(15), doctor=clinic.doctors["ecg"])
    return case_id, appointment_id


async def _record_optional(office, appointment_id: int):
    body = {
        "appointment_id": appointment_id,
        "status": "done",
        "result": "normal",
        "indicators": {"mean_heart_rate": 64},
    }
    return await office.client.post("/examinations/result", json=body, headers=office.clinic.doctors["ecg"].headers)


async def _pass_required(office, pupil, case_id: int) -> None:
    """The therapist through the API, which submits the case; the other required steps straight in the database."""
    await office.sql(
        "UPDATE examinations SET status = 'done', performed_at = :now "
        "WHERE case_id = :c AND is_required AND exam_type_id <> :t",
        now=NOW,
        c=case_id,
        t=office.clinic.exam["therapist"],
    )
    await office.clinic.pass_step(pupil, "therapist")
    assert await office.clinic.case_status(case_id) == "awaiting_approval"


async def test_sent_back_optional_step_holds_the_certificate_until_repeated(office, pupil, full_route):
    case_id, appointment_id = full_route
    assert (await _record_optional(office, appointment_id)).status_code == 200
    await _pass_required(office, pupil, case_id)
    assert (await office.send_back(case_id, [OPTIONAL, "therapist"], "Повторить")).status_code == 303

    await office.repeat_step(pupil, "therapist")

    assert await office.clinic.case_status(case_id) == "in_progress"
    assert (await office.certificate(case_id))["status"] == "returned"
    assert (await office.approve(case_id)).status_code == 409

    repeated = await office.clinic.appoint(pupil, OPTIONAL, at(15, days=2), doctor=office.clinic.doctors["ecg"])
    assert (await _record_optional(office, repeated)).status_code == 200
    assert await office.clinic.case_status(case_id) == "awaiting_approval"
    assert (await office.certificate(case_id))["status"] == "awaiting"


async def test_optional_result_is_refused_once_the_certificate_is_approved(office, pupil, full_route):
    case_id, appointment_id = full_route
    await _pass_required(office, pupil, case_id)
    assert (await office.approve(case_id)).status_code == 303

    response = await _record_optional(office, appointment_id)

    assert response.status_code == 409, response.text
    [step] = await office.sql(
        "SELECT status, result FROM examinations WHERE case_id = :c AND exam_type_id = :t",
        c=case_id,
        t=office.clinic.exam[OPTIONAL],
    )
    assert step == {"status": "pending", "result": None}
