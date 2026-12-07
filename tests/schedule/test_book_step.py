"""Booking a route step by time, races for doctors' slots, editing and planning slots."""

from app.core.rbac import Role
from tests.schedule.support import arrive, at, cancel, gather, iso, no_show


async def active(sql) -> list[dict]:
    return await sql("SELECT slot_id, athlete_id FROM appointments WHERE status <> 'cancelled' ORDER BY athlete_id")


async def test_4_two_athletes_at_one_time_get_slots_of_two_doctors(clinic, client, athlete, athlete2, sql):
    await clinic.open_case(athlete)
    await clinic.open_case(athlete2)
    for hour in (10, 11, 12, 13, 14):
        slots = {
            await clinic.make_slot(clinic.doctors["therapist"], at(hour, days=hour - 9)),
            await clinic.make_slot(clinic.doctors["therapist2"], at(hour, days=hour - 9)),
        }

        resps = await gather(*(clinic.book_step(a, "therapist", at(hour, days=hour - 9)) for a in (athlete, athlete2)))

        assert [r.status_code for r in resps] == [201, 201], [r.text for r in resps]
        assert {r["slot_id"] for r in await active(sql)} == slots
        for resp in resps:
            assert (await cancel(client, clinic.registrar, resp.json()["id"])).status_code == 204


async def test_5_ten_athletes_for_one_slot_make_one_appointment(clinic, make_user, sql):
    athletes = [await make_user(Role.ATHLETE, last_name=f"Атлет{n}") for n in range(10)]
    for athlete in athletes:
        await clinic.open_case(athlete)
    await clinic.make_slot(clinic.doctors["therapist"], at(10))

    resps = await gather(*(clinic.book_step(a, "therapist", at(10)) for a in athletes))

    assert sorted(r.status_code for r in resps) == [201] + [409] * 9, [r.text for r in resps]
    assert all(r.json()["times"] == [] for r in resps if r.status_code == 409)
    assert len(await active(sql)) == 1


async def test_6_double_submit_leaves_one_active_appointment_for_the_step(clinic, athlete, sql):
    await clinic.open_case(athlete)
    await clinic.make_slot(clinic.doctors["therapist"], at(10))
    await clinic.make_slot(clinic.doctors["therapist2"], at(10))
    await clinic.make_slot(clinic.doctors["therapist"], at(12))

    resps = await gather(*(clinic.book_step(athlete, "therapist", at(h)) for h in (10, 10, 12)))

    assert sorted(r.status_code for r in resps) == [201, 409, 409], [r.text for r in resps]
    assert len(await active(sql)) == 1
    assert [r["status"] for r in await sql("SELECT status FROM slots ORDER BY status")].count("booked") == 1


async def test_EXTRA_after_a_no_show_the_step_is_booked_again(clinic, client, clock, athlete, sql):
    await clinic.open_case(athlete)
    missed = await clinic.appoint(athlete, "therapist", at(10))
    clock.set(at(10, 40))
    assert (await no_show(client, clinic.registrar, missed)).status_code == 204
    doctor = clinic.doctors["therapist"]
    assert (await clinic.submit(doctor, missed, "therapist")).status_code == 404

    again = await clinic.appoint(athlete, "therapist", at(10, days=2))

    assert again != missed
    assert (await arrive(client, clinic.registrar, missed)).status_code == 409
    rows = await sql("SELECT status FROM appointments ORDER BY id")
    assert [r["status"] for r in rows] == ["no_show", "booked"]


async def test_13_slot_with_an_appointment_can_be_neither_moved_nor_deleted(clinic, client, athlete, sql):
    await clinic.open_case(athlete)
    appointment_id = await clinic.appoint(athlete, "therapist", at(10))
    [booked] = await sql("SELECT id, start_at FROM slots")
    free = await clinic.make_slot(clinic.doctors["therapist"], at(12))
    headers = clinic.registrar.headers
    moved = {"start_at": iso(at(14)), "end_at": iso(at(14, 30))}

    for _ in ("booked", "cancelled appointment kept in history"):
        changed = await client.patch(f"/schedule/slots/{booked['id']}", json=moved, headers=headers)
        deleted = await client.delete(f"/schedule/slots/{booked['id']}", headers=headers)
        assert (changed.status_code, deleted.status_code) == (409, 409), (changed.text, deleted.text)
        [now] = await sql("SELECT start_at FROM slots WHERE id = :i", i=booked["id"])
        assert now["start_at"] == booked["start_at"]
        await cancel(client, clinic.registrar, appointment_id)

    changed = await client.patch(f"/schedule/slots/{free}", json=moved, headers=headers)
    assert changed.status_code == 200, changed.text
    [now] = await sql("SELECT start_at FROM slots WHERE id = :i", i=free)
    assert now["start_at"] == at(14)
    assert (await client.delete(f"/schedule/slots/{free}", headers=headers)).status_code == 204
    assert await sql("SELECT id FROM slots WHERE id = :i", i=free) == []


async def test_14_weeks_of_slots_are_created_and_an_overlap_creates_none(client, clock, registrar, doctor, sql):
    body = {
        "doctor_id": doctor.id,
        "start_date": "2026-11-09",
        "weekdays": [1, 3],
        "start_time": "10:00",
        "end_time": "11:00",
        "slot_minutes": 30,
        "weeks": 4,
    }

    created = await client.post("/schedule/slots/weeks", json=body, headers=registrar.headers)

    assert created.status_code == 201, created.text
    starts = [r["start_at"] for r in await sql("SELECT start_at FROM slots ORDER BY start_at")]
    assert len(starts) == 16 and len({s.date() for s in starts}) == 8
    assert {s.isoweekday() for s in starts} == {1, 3}
    overlapping = body | {"start_date": "2026-11-30"}  # only the first of its weeks collides
    refused = await client.post("/schedule/slots/weeks", json=overlapping, headers=registrar.headers)
    assert refused.status_code == 409, refused.text
    assert len(await sql("SELECT id FROM slots")) == 16
