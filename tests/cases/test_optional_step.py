"""An optional step left for more examination after the case was submitted to the director."""

from tests.schedule.support import NOW, at

OPTIONAL = "holter_monitoring"


async def test_optional_step_needing_more_examination_reopens_the_case(office, pupil, settings_env):
    settings_env(route_program="umo")
    clinic = office.clinic
    case_id = await clinic.open_case(pupil)
    [row] = await office.sql("SELECT id FROM exam_types WHERE code = :c", c=OPTIONAL)
    clinic.exam[OPTIONAL] = row["id"]
    doctor = clinic.doctors["ecg"]
    appointment_id = await clinic.appoint(pupil, OPTIONAL, at(15), doctor=doctor)
    await office.sql(
        "UPDATE examinations SET status = 'done', performed_at = :now "
        "WHERE case_id = :c AND is_required AND exam_type_id <> :t",
        now=NOW,
        c=case_id,
        t=clinic.exam["therapist"],
    )
    await clinic.pass_step(pupil, "therapist")
    assert await clinic.case_status(case_id) == "awaiting_approval"

    async def record(appointment: int, status: str):
        body = {"appointment_id": appointment, "status": status, "result": "normal"}
        body["indicators"] = {"mean_heart_rate": 64}
        response = await office.client.post("/examinations/result", json=body, headers=doctor.headers)
        assert response.status_code == 200, response.text

    await record(appointment_id, "additional")

    assert await clinic.case_status(case_id) == "in_progress"
    assert (await office.approve(case_id)).status_code == 409
    queue = await office.get(office.director, "/cabinet/approvals")
    assert f"/cabinet/approvals/{case_id}" not in queue.text

    await record(await clinic.appoint(pupil, OPTIONAL, at(15, days=2), doctor=doctor), "done")

    assert await clinic.case_status(case_id) == "awaiting_approval"
    assert (await office.approve(case_id)).status_code == 303
