"""«Показать ещё» on /cabinet/schedule after a shown slot has been booked."""

from datetime import timedelta

from tests.pages.dom import by_id, parse
from tests.schedule.support import HX, at

URL = "/cabinet/schedule"


async def test_show_more_skips_nothing_after_a_shown_slot_was_booked(
    client, clock, registrar, athlete, doctor, make_slot, web_session
):
    slots = [await make_slot(doctor, at(8) + timedelta(minutes=10 * i), minutes=10) for i in range(53)]
    web_session(client, registrar)
    first = await client.get(URL)

    booked = await client.post(f"{URL}/book", data={"slot_id": slots[0], "athlete_id": athlete.id}, headers=HX)
    more = await client.get(by_id(parse(first.text), "load-more").attrs["hx-get"], headers=HX)

    assert booked.status_code == 200 and more.status_code == 200
    assert [slot_id for slot_id in slots[50:] if f'<tr id="slot-{slot_id}"' in more.text] == slots[50:]
    assert more.text.count('<tr id="slot-') == 3
