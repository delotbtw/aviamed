"""Demo slot grid. Written through repositories and `StatusChanger`.

`SlotService` is not used on purpose: it refuses past slots. The data still follows the same rules (slot
transitions with the proper actor, status_history, audit, DB constraints). Callers own the clock and the session.
"""

from datetime import date, datetime, time, timedelta

from app.audit.service import AuditService
from app.core.local_time import LocalCalendar
from app.core.rbac import Role
from app.core.uow import UnitOfWork
from app.models.enums import SlotStatus
from app.models.schedule import Slot
from app.repositories.schedule import SlotRepository
from app.services.status import SLOT_TRANSITIONS, StatusChanger

DAYS_BACK = 14
DAYS_AHEAD = 14
SLOT_MINUTES = 30
WORK_WINDOWS = ((time(9, 0), time(12, 0)), (time(14, 0), time(17, 0)))  # Moscow wall clock
LONG_WINDOWS = ((time(8, 0), time(20, 0)),)
LONG_DAYS = (0, 1)  # offsets from today: the days of a demonstration, nothing is closed on them
CLOSED_EVERY = 5  # every 5th later slot is closed


class DemoSlots:
    """Slot grid of every doctor for [today - 14, today + 14] in the local zone.

    Doctors named in `long_day_ids` work 08:00-20:00 today and tomorrow. Idempotent: a cell overlapping any
    existing slot of the doctor (seeded or created by hand) is skipped.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        slots: SlotRepository,
        status: StatusChanger,
        audit: AuditService,
        calendar: LocalCalendar,
    ) -> None:
        self.uow = uow
        self.slots = slots
        self.status = status
        self.audit = audit
        self.calendar = calendar

    async def ensure(self, today: date, admin_id: int, doctor_ids: list[int], long_day_ids: set[int]) -> int:
        """Returns the number of created slots; one transaction per doctor."""
        created = 0
        for position, doctor_id in enumerate(doctor_ids):
            grid = self._grid(today, long_days=doctor_id in long_day_ids)
            taken = await self.slots.overlapping(doctor_id, grid[0][0], grid[-1][1])
            new = [(s, e, day, i) for s, e, day, i in grid if not any(t.start_at < e and t.end_at > s for t in taken)]
            slots = [
                Slot(doctor_id=doctor_id, start_at=s, end_at=e, status=SlotStatus.FREE, created_by=admin_id)
                for s, e, _, _ in new
            ]
            await self.slots.add_many(slots)
            for slot, (_, _, day, index) in zip(slots, new, strict=True):
                await self.audit.log(user_id=admin_id, action="slot_create", entity_type="slot", entity_id=slot.id)
                later = (day - today).days > max(LONG_DAYS)
                if later and (day.toordinal() * 12 + index + position) % CLOSED_EVERY == CLOSED_EVERY - 1:
                    await self._close(slot, admin_id)
            await self.uow.commit()
            created += len(slots)
        return created

    async def _close(self, slot: Slot, admin_id: int) -> None:
        slot.updated_by = admin_id
        await self.status.change(
            slot,
            entity_type="slot",
            to_status=SlotStatus.CLOSED,
            transitions=SLOT_TRANSITIONS,
            actor=Role.ADMIN,
            actor_id=admin_id,
        )
        await self.audit.log(user_id=admin_id, action="slot_close", entity_type="slot", entity_id=slot.id)

    def _grid(self, today: date, *, long_days: bool) -> list[tuple[datetime, datetime, date, int]]:
        """All (start, end, local day, index within the day) cells of the window, chronologically."""
        cells = []
        for offset in range(-DAYS_BACK, DAYS_AHEAD + 1):
            day = today + timedelta(days=offset)
            index = 0
            for begin, finish in LONG_WINDOWS if long_days and offset in LONG_DAYS else WORK_WINDOWS:
                moment = datetime.combine(day, begin)
                while moment.time() < finish:
                    nxt = moment + timedelta(minutes=SLOT_MINUTES)
                    cells.append((self.calendar.at(day, moment.time()), self.calendar.at(day, nxt.time()), day, index))
                    index += 1
                    moment = nxt
        return cells
