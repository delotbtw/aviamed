"""Who sees a case, what the athlete never learns, and cancelling."""

from tests.cases.support import DOCTOR_SURNAMES
from tests.schedule.support import assert_schedule_invariants, at, cancel, gather, iso


async def test_7_foreign_cases_and_results_are_404_and_coach_is_403(
    clinic, client, athlete, athlete2, coach, web_session
):
    case_id = await clinic.open_case(athlete)
    other_case = await clinic.open_case(athlete2)
    exam = await clinic.pass_step(athlete, "therapist")
    participant, stranger = clinic.doctors["therapist"], clinic.doctors["cardiologist"]
    cancelled = await clinic.appoint(athlete, "cardiologist", at(15))
    assert (await cancel(client, clinic.registrar, cancelled)).status_code == 204

    expected = [(athlete, 200), (participant, 200), (athlete2, 404), (stranger, 404), (coach, 403)]
    for actor, code in expected:
        for url in (f"/cases/{case_id}", f"/examinations/{exam['id']}"):
            resp = await client.get(url, headers=actor.headers)
            assert resp.status_code == code, (url, actor.role, actor.id, resp.status_code)
        web_session(client, actor)
        page = await client.get(f"/cabinet/cases/{case_id}")
        assert page.status_code == code, (actor.role, actor.id)
        client.cookies.clear()

    assert (await client.get(f"/cases/{case_id}")).status_code == 401
    for actor, visible in [(athlete, [case_id]), (athlete2, [other_case]), (participant, [case_id]), (stranger, [])]:
        listed = await client.get("/cases", headers=actor.headers)
        assert [c["id"] for c in listed.json()] == visible, actor.id


async def test_3_athlete_never_receives_the_doctor_name_or_id(clinic, client, athlete, web_session):
    case_id = await clinic.open_case(athlete)
    exam = await clinic.pass_step(athlete, "therapist")
    slot_id = await clinic.make_slot(clinic.doctors["cardiologist"], at(10))
    cardiologist = clinic.exam["cardiologist"]

    times = await client.get("/schedule/times", params={"exam_type_id": cardiologist}, headers=athlete.headers)
    assert times.json() == [{"start_at": times.json()[0]["start_at"]}]
    by_slot = await client.post("/schedule/appointments", json={"slot_id": slot_id}, headers=athlete.headers)
    listing = await client.get("/schedule/slots", headers=athlete.headers)
    assert (by_slot.status_code, listing.status_code) == (403, 403)

    web_session(client, athlete)
    route = await client.get("/cabinet/route")
    picker = await client.get(f"/cabinet/route/{cardiologist}/times")
    client.cookies.clear()
    booked = await clinic.book_step(athlete, "cardiologist", at(10))
    assert booked.status_code == 201, booked.text

    json_responses = [times, booked]
    for url in ("/schedule/appointments", "/cases", f"/cases/{case_id}", f"/examinations/{exam['id']}"):
        json_responses.append(await client.get(url, headers=athlete.headers))
    web_session(client, athlete)
    pages = [route, picker]
    for url in ("/cabinet", "/cabinet/route", "/cabinet/appointments", f"/cabinet/cases/{case_id}"):
        pages.append(await client.get(url, follow_redirects=True))

    for resp in json_responses + pages:
        assert resp.status_code in (200, 201), (resp.request.url, resp.status_code)
        for surname in DOCTOR_SURNAMES:
            assert surname not in resp.text, (str(resp.request.url), surname)
    for resp in json_responses:
        assert "doctor" not in resp.text and "slot_id" not in resp.text, str(resp.request.url)


async def test_EXTRA_cancelling_a_case_frees_its_slots(clinic, client, athlete, sql):
    case_id = await clinic.open_case(athlete)
    await clinic.appoint(athlete, "therapist")
    await clinic.appoint(athlete, "cardiologist")

    resp = await client.post(f"/cases/{case_id}/cancel", headers=clinic.registrar.headers)
    repeated = await client.post(f"/cases/{case_id}/cancel", headers=clinic.registrar.headers)

    assert (resp.status_code, repeated.status_code) == (204, 204)
    assert await clinic.case_status(case_id) == "cancelled"
    assert [r["status"] for r in await sql("SELECT status FROM slots")] == ["free", "free"]
    assert [r["status"] for r in await sql("SELECT status FROM appointments")] == ["cancelled", "cancelled"]
    await assert_schedule_invariants(sql)


async def test_EXTRA_booking_racing_with_case_cancel_leaves_no_active_appointment(clinic, client, athlete, sql):
    for n in range(5):
        case_id = await clinic.open_case(athlete)
        start = at(10, days=n + 1)
        await clinic.make_slot(clinic.doctors["therapist"], start)

        booked, cancelled = await gather(
            clinic.book_step(athlete, "therapist", start),
            client.post(f"/cases/{case_id}/cancel", headers=clinic.registrar.headers),
        )

        assert cancelled.status_code == 204, cancelled.text
        assert booked.status_code in (201, 404, 409), (booked.status_code, booked.text, iso(start))
        assert await sql("SELECT id FROM appointments WHERE status <> 'cancelled'") == []
    await assert_schedule_invariants(sql)


async def test_doctor_of_a_missed_appointment_does_not_see_the_case(clinic, athlete, sql):
    case_id = await clinic.open_case(athlete)
    appointment_id = await clinic.appoint(athlete, "therapist")
    doctor = clinic.doctor_of("therapist")
    assert (await clinic.client.get(f"/cases/{case_id}", headers=doctor.headers)).status_code == 200

    await sql("UPDATE appointments SET status = 'no_show' WHERE id = :i", i=appointment_id)

    assert (await clinic.client.get(f"/cases/{case_id}", headers=doctor.headers)).status_code == 404
