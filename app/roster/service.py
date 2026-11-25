import asyncio

from app.audit.service import AuditService
from app.core.config import Settings
from app.core.crypto import identity_fingerprint
from app.core.exceptions import Conflict, PermissionDenied
from app.core.rbac import Action, roles_for
from app.core.uow import UnitOfWork
from app.models.roster import CoachRoster
from app.models.user import User
from app.repositories.roster import CoachRosterRepository
from app.roster import xlsx
from app.roster.schemas import ImportReport, RosterRowCreate, RowError, TeamMember

ALREADY_LISTED = "Этот спортсмен уже есть в вашем списке"
# One file at a time: parsing is the only memory-hungry request.
_PARSING = asyncio.Semaphore(1)


class RosterService:
    """A coach works with his own list only; nobody else has access to it."""

    def __init__(
        self,
        uow: UnitOfWork,
        roster: CoachRosterRepository,
        audit: AuditService,
        settings: Settings,
    ) -> None:
        self.uow = uow
        self.roster = roster
        self.audit = audit
        self.settings = settings

    async def team(self, actor: User) -> list[TeamMember]:
        """List rows plus the coach's athletes who are not listed; never says more than the coach may know."""
        coach_id = self._coach_id(actor)
        rows = await self.roster.list_for_coach(coach_id)
        wards = await self.roster.unlisted_wards(coach_id)
        # An own athlete typed into the list but not linked yet is shown once, as registered.
        ward_hashes = {ward.identity_hash for ward in wards}
        row_hashes = {row.identity_hash for row in rows}
        members = [self._member(row, row.athlete_id is not None or row.identity_hash in ward_hashes) for row in rows]
        members += [self._member(ward, True) for ward in wards if ward.identity_hash not in row_hashes]
        return sorted(members, key=lambda m: (m.last_name.casefold(), m.first_name.casefold(), m.birth_date))

    async def add_row(self, data: RosterRowCreate, actor: User, ip: str | None = None) -> TeamMember:
        coach_id = self._coach_id(actor)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        row = await self._save(data, coach_id, ip)
        if row is None:
            raise Conflict(ALREADY_LISTED)  # the savepoint is already rolled back and the actor stays loaded
        member = self._member(row, row.athlete_id is not None)
        await self.uow.commit()
        return member

    async def import_file(self, filename: str, content: bytes, actor: User, ip: str | None = None) -> ImportReport:
        """Valid rows are saved, the rest are reported; a file that breaks a limit is rejected as a whole."""
        coach_id = self._coach_id(actor)
        async with _PARSING:
            parsed = await asyncio.to_thread(xlsx.parse, filename, content)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        errors = list(parsed.errors)
        added = 0
        for number, data in parsed.rows:
            if await self._save(data, coach_id, ip) is None:
                errors.append(RowError(row=number, reason=ALREADY_LISTED))
            else:
                added += 1
        await self.audit.log(user_id=coach_id, action="roster_import", entity_type="coach_roster", ip=ip)
        await self.uow.commit()
        return ImportReport(added=added, errors=sorted(errors, key=lambda e: e.row))

    def template(self) -> bytes:
        return xlsx.template()

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _coach_id(actor: User) -> int:
        if actor.role not in roles_for(Action.ROSTER_MANAGE):
            raise PermissionDenied("The team list belongs to a coach")
        return actor.id

    async def _save(self, data: RosterRowCreate, coach_id: int, ip: str | None) -> CoachRoster | None:
        fingerprint = identity_fingerprint(data.last_name, data.first_name, data.middle_name, data.birth_date)
        row = CoachRoster(
            coach_id=coach_id,
            identity_hash=fingerprint,
            athlete_id=await self.roster.linkable_athlete_id(coach_id, fingerprint),
            created_by=coach_id,
            **data.model_dump(),
        )
        if not await self.roster.add_unique(row):
            return None
        await self.audit.log(user_id=coach_id, action="roster_add", entity_type="coach_roster", entity_id=row.id, ip=ip)
        return row

    @staticmethod
    def _member(source: object, registered: bool) -> TeamMember:
        fields = ("last_name", "first_name", "middle_name", "birth_date", "study_group")
        return TeamMember(registered=registered, **{name: getattr(source, name) for name in fields})
