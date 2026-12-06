from dataclasses import dataclass
from datetime import datetime

from app.core.exceptions import PermissionDenied
from app.core.names import full_name
from app.core.rbac import Action, Role, scope_for
from app.core.uow import UnitOfWork
from app.models.system import AuditLog
from app.repositories.system import AuditLogRepository


class AuditService:
    """Only identifiers go to the log, never the data itself."""

    def __init__(self, repo: AuditLogRepository) -> None:
        self.repo = repo

    async def log(
        self,
        *,
        user_id: int | None,
        action: str,
        entity_type: str | None = None,
        entity_id: int | None = None,
        ip: str | None = None,
    ) -> None:
        # Written in the caller's transaction.
        await self.repo.add(
            AuditLog(user_id=user_id, action=action, entity_type=entity_type, entity_id=entity_id, ip=ip)
        )


@dataclass(frozen=True, slots=True)
class JournalEntry:
    id: int
    at: datetime
    user_id: int | None
    user_name: str
    role: Role | None
    action: str
    entity_type: str | None
    entity_id: int | None


class AuditJournal:
    """The log as its own transaction: views of pages that save nothing else, and reading it back."""

    def __init__(self, uow: UnitOfWork, repo: AuditLogRepository) -> None:
        self.uow = uow
        self.repo = repo

    async def record_view(
        self, *, user_id: int, action: str, entity_type: str, entity_id: int, ip: str | None = None
    ) -> None:
        """Committed here: call it before the data leaves the server."""
        await AuditService(self.repo).log(
            user_id=user_id, action=action, entity_type=entity_type, entity_id=entity_id, ip=ip
        )
        await self.uow.commit()

    async def entries(
        self,
        role: Role,
        *,
        starts_from: datetime | None = None,
        starts_before: datetime | None = None,
        action: str | None = None,
        before_id: int | None = None,
        limit: int = 50,
    ) -> list[JournalEntry]:
        """Newest first; `before_id` continues the list and is not shifted by entries added meanwhile."""
        if scope_for(Action.AUDIT_VIEW, role) is None:
            raise PermissionDenied
        rows = await self.repo.journal(
            starts_from=starts_from,
            starts_before=starts_before,
            action=action,
            before_id=before_id,
            limit=limit,
        )
        return [
            JournalEntry(
                id=row.id,
                at=row.created_at,
                user_id=row.user_id,
                user_name=full_name(row.last_name, row.first_name, row.middle_name) if row.last_name else "",
                role=row.role,
                action=row.action,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
            )
            for row in rows
        ]
