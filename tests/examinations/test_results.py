"""Results entered by doctors: closing steps, repeated examinations, the end of the route."""

import pytest

from app.web.patient_pages import INDICATOR_PREFIX
from tests.cases.support import INDICATORS, SHORT_ROUTE, STRESS_VALUES
from tests.schedule.support import at, gather, iso

MARKER = "MARKER-findings-7731"


async def exam_rows(sql, exam_type_id: int) -> list[dict]:
    return await sql(
        "SELECT id, status, attempt, is_current, result, findings, indicators, doctor_id FROM examinations "
        "WHERE exam_type_id = :t ORDER BY attempt",
        t=exam_type_id,
    )


async def test_8_result_closes_the_step_and_the_appointment_and_is_stored_encrypted(clinic, athlete, sql, audit):
    case_id = await clinic.open_case(athlete)
    appointment_id = await clinic.appoint(athlete, "cardiologist")
    doctor = clinic.doctors["cardiologist"]

    resp = await clinic.submit(doctor, appointment_id, "cardiologist", findings=MARKER, result="deviation")

    assert resp.status_code == 200, resp.text
    [row] = await exam_rows(sql, clinic.exam["cardiologist"])
    assert (row["status"], row["doctor_id"]) == ("done", doctor.id)
    stored = " ".join(str(row[c]) for c in ("result", "findings", "indicators"))
    for plain in (MARKER, "deviation", "123/87", "blood_pressure"):
        assert plain not in stored, plain
    assert (await sql("SELECT status FROM appointments"))[0]["status"] == "done"
    assert await clinic.case_status(case_id) == "in_progress"
    seen = await clinic.step(athlete, case_id, "cardiologist")
    assert seen["attempts"][0]["findings"] == MARKER
    assert {i["key"]: i["value"] for i in seen["attempts"][0]["indicators"]} == INDICATORS["cardiologist"]
    [entry] = await audit("exam_result")
    assert (entry["user_id"], entry["entity_id"]) == (doctor.id, row["id"])
    journal = str(await audit())
    for plain in (MARKER, "deviation", "123/87"):
        assert plain not in journal, plain


async def test_7_result_for_another_doctors_appointment_is_404_and_saves_nothing(
    clinic, client, athlete, coach, web_session, sql
):
    await clinic.open_case(athlete)
    appointment_id = await clinic.appoint(athlete, "therapist")
    other = clinic.doctors["therapist2"]

    assert (await clinic.submit(other, appointment_id, "therapist")).status_code == 404
    for actor in (clinic.registrar, coach, athlete):
        assert (await clinic.submit(actor, appointment_id, "therapist")).status_code == 403, actor.role
    web_session(client, other)
    queue = await client.get("/cabinet/patients")
    form = await client.get(f"/cabinet/patients/{appointment_id}")
    posted = await client.post(f"/cabinet/patients/{appointment_id}", data={"status": "done", "result": "normal"})
    assert (queue.status_code, form.status_code, posted.status_code) == (200, 404, 404)
    assert athlete.email not in queue.text and f"/cabinet/patients/{appointment_id}" not in queue.text

    [row] = await exam_rows(sql, clinic.exam["therapist"])
    assert (row["status"], row["result"], row["indicators"]) == ("pending", None, None)
    web_session(client, clinic.doctors["therapist"])
    assert f"/cabinet/patients/{appointment_id}" in (await client.get("/cabinet/patients")).text


async def test_9_additional_examination_is_booked_again_and_both_attempts_stay(clinic, athlete, sql):
    case_id = await clinic.open_case(athlete)
    await clinic.pass_step(athlete, "therapist", status="additional", findings="first visit")

    step = await clinic.step(athlete, case_id, "therapist")
    assert (step["status"], step["can_book"], step["appointment"]) == ("additional", True, None)
    await clinic.pass_step(athlete, "therapist", at(10, days=2), findings="second visit")

    step = await clinic.step(athlete, case_id, "therapist")
    assert (step["status"], step["attempt"], step["can_book"]) == ("done", 2, False)
    assert [(a["attempt"], a["status"], a["is_current"], a["findings"]) for a in step["attempts"]] == [
        (1, "additional", False, "first visit"),
        (2, "done", True, "second visit"),
    ]
    assert len(await exam_rows(sql, clinic.exam["therapist"])) == 2


async def test_10_short_route_passed_through_the_pages_waits_for_approval(clinic, client, athlete, web_session, sql):
    case_id = await clinic.open_case(athlete)
    for n, code in enumerate(SHORT_ROUTE):
        start = at(9 + n)
        await clinic.make_slot(clinic.doctor_of(code), start)
        web_session(client, athlete)
        booked = await client.post(f"/cabinet/route/{clinic.exam[code]}/book", data={"start_at": iso(start)})
        assert booked.status_code == 303, (code, booked.text)
        [appointment] = await sql("SELECT id FROM appointments WHERE exam_type_id = :t", t=clinic.exam[code])
        assert await clinic.case_status(case_id) != "awaiting_approval"

        web_session(client, clinic.doctor_of(code))
        url = f"/cabinet/patients/{appointment['id']}"
        assert (await client.get(url)).status_code == 200
        form = {"status": "done", "result": "normal"}
        if code == "stress_test":
            form |= {name: str(value) for name, value in STRESS_VALUES.items()}
        else:
            form |= {INDICATOR_PREFIX + key: str(value) for key, value in INDICATORS[code].items()}
        saved = await client.post(url, data=form)
        assert saved.status_code == 303, (code, saved.text)

    assert await clinic.case_status(case_id) == "awaiting_approval"
    card = await clinic.card(athlete, case_id)
    assert [(s["status"], s["can_book"]) for s in card["steps"]] == [("done", False)] * 5
    [profile] = await sql("SELECT health_group FROM athlete_profiles WHERE user_id = :u", u=athlete.id)
    assert profile["health_group"] is not None
    web_session(client, athlete)
    assert (await client.get("/cabinet/route")).status_code == 200


async def test_11_stress_test_out_of_range_is_422_and_a_valid_one_is_stored(clinic, athlete, sql):
    await clinic.open_case(athlete)
    appointment_id = await clinic.appoint(athlete, "stress_test")
    doctor = clinic.doctor_of("stress_test")

    invalid = [
        {"hr_rest": 29},
        {"hr_peak": 251},
        {"hr_peak": 59},  # below the resting rate
        {"bp_before": "80/120"},
        {"bp_after": "400/90"},
        {"protocol": "unknown"},
        {"borg_score": 21},
    ]
    for bad in invalid:
        resp = await clinic.submit(doctor, appointment_id, "stress_test", **bad)
        assert resp.status_code == 422, (bad, resp.status_code)
    assert await sql("SELECT id FROM stress_tests") == []
    assert (await sql("SELECT status FROM appointments"))[0]["status"] == "booked"
    no_form = await clinic.submit(doctor, appointment_id, "ecg")
    assert no_form.status_code == 422, no_form.text

    resp = await clinic.submit(doctor, appointment_id, "stress_test")

    assert resp.status_code == 200, resp.text
    assert resp.json()["stress_test"]["hr_peak"] == 167
    [row] = await sql("SELECT examination_id, hr_peak, bp_after FROM stress_tests")
    assert row["examination_id"] == resp.json()["id"]
    assert str(row["hr_peak"]) not in ("167", "b'167'") and "153/86" not in str(row["bp_after"])


@pytest.mark.parametrize("status", ["done", "additional"])
async def test_EXTRA_doubled_result_submit_writes_one_attempt(clinic, athlete, sql, audit, status):
    await clinic.open_case(athlete)
    appointment_id = await clinic.appoint(athlete, "therapist")
    doctor = clinic.doctors["therapist"]

    resps = await gather(*(clinic.submit(doctor, appointment_id, "therapist", status=status) for _ in range(2)))

    assert sorted(r.status_code for r in resps) == [200, 404], [r.text for r in resps]
    assert [r["status"] for r in await exam_rows(sql, clinic.exam["therapist"])] == [status]
    assert len(await audit("exam_result")) == 1


async def test_EXTRA_last_two_results_saved_at_once_still_finish_the_route(clinic, athlete):
    case_id = await clinic.open_case(athlete)
    for code in SHORT_ROUTE[:3]:
        await clinic.pass_step(athlete, code)
    lab = await clinic.appoint(athlete, "lab_tests")
    stress = await clinic.appoint(athlete, "stress_test")

    resps = await gather(
        clinic.submit(clinic.doctor_of("lab_tests"), lab, "lab_tests"),
        clinic.submit(clinic.doctor_of("stress_test"), stress, "stress_test"),
    )

    assert [r.status_code for r in resps] == [200, 200], [r.text for r in resps]
    assert await clinic.case_status(case_id) == "awaiting_approval"
