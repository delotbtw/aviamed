"""The group clearance sheet of a coach: name, status and term, nothing else."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from app.core.clock import Clock
from app.core.exceptions import PermissionDenied
from app.core.local_time import LocalCalendar
from app.core.names import full_name
from app.core.rbac import Action, scope_for
from app.models.enums import CaseStatus, Decision
from app.models.user import User
from app.repositories.roster import CoachRosterRepository


class TeamState(StrEnum):
    ADMITTED = "admitted"
    ADMITTED_RESTRICTED = "admitted_restricted"
    NOT_ADMITTED = "not_admitted"
    IN_PROGRESS = "in_progress"
    EXPIRED = "expired"
    NOT_REGISTERED = "not_registered"


TEAM_STATE_LABELS = {
    TeamState.ADMITTED: "Допущен",
    TeamState.ADMITTED_RESTRICTED: "Допущен с ограничениями",
    TeamState.NOT_ADMITTED: "Не допущен",
    TeamState.IN_PROGRESS: "Оформляется",
    TeamState.EXPIRED: "Срок истёк",
    TeamState.NOT_REGISTERED: "Не зарегистрирован",
}

_CLOSED = (CaseStatus.COMPLETED, CaseStatus.CANCELLED, CaseStatus.EXPIRED)


@dataclass(frozen=True, slots=True)
class TeamRow:
    full_name: str
    state: TeamState
    valid_until: date | None

    @property
    def label(self) -> str:
        return TEAM_STATE_LABELS[self.state]


class TeamSheetService:
    def __init__(self, roster: CoachRosterRepository, clock: Clock, calendar: LocalCalendar) -> None:
        self.roster = roster
        self.clock = clock
        self.calendar = calendar

    async def rows(self, actor: User) -> list[TeamRow]:
        """The coach's athletes and the listed people who are not registered, by name."""
        if scope_for(Action.TEAM_SHEET, actor.role) is None:
            raise PermissionDenied
        cases: dict[int, list[Any]] = {}
        for row in await self.roster.ward_clearance(actor.id):
            cases.setdefault(row.athlete_id, []).append(row)
        today = self.calendar.day_of(self.clock.now())
        rows = [self._ward(history, today) for history in cases.values()]
        hashes = {history[0].identity_hash for history in cases.values()}
        rows += [
            TeamRow(full_name(r.last_name, r.first_name, r.middle_name), TeamState.NOT_REGISTERED, None)
            for r in await self.roster.list_for_coach(actor.id)
            if r.athlete_id not in cases and r.identity_hash not in hashes
        ]
        return sorted(rows, key=lambda r: r.full_name.casefold())

    async def sport_name(self, actor: User) -> str | None:
        return await self.roster.sport_name(actor.id)

    @staticmethod
    def _ward(history: list[Any], today: date) -> TeamRow:
        """A decision that still holds wins over a newer unfinished case."""
        first = history[0]
        name = full_name(first.last_name, first.first_name, first.middle_name)
        decided = next((row for row in history if row.decision is not None), None)
        open_case = any(row.case_status is not None and row.case_status not in _CLOSED for row in history)
        if decided is not None:
            expired = decided.valid_until is not None and decided.valid_until < today
            refused = decided.decision is Decision.NOT_ADMITTED
            if not (open_case and (expired or refused)):
                state = TeamState.EXPIRED if expired else TeamState(decided.decision.value)
                return TeamRow(name, state, decided.valid_until)
        return TeamRow(name, TeamState.IN_PROGRESS, None)
