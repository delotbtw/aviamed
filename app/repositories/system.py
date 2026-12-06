from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import Conflict
from app.models.system import AuditLog, Consent, RefreshToken, StatusHistory
from app.models.user import User
from app.repositories.base import BaseRepository, violated_constraint

CONSENT_NUMBER_CONSTRAINT = "uq_consents_type_paper_number_active"


class ConsentRepository(BaseRepository[Consent]):
    model = Consent

    async def paper_number_taken(self, consent_type: str, paper_number: str) -> bool:
        stmt = select(Consent.id).where(
            Consent.consent_type == consent_type,
            Consent.paper_number == paper_number,
            Consent.revoked_at.is_(None),
        )
        return await self.session.scalar(stmt.limit(1)) is not None

    async def active_for(self, user_id: int, consent_type: str) -> Consent | None:
        stmt = (
            select(Consent)
            .where(Consent.user_id == user_id, Consent.consent_type == consent_type, Consent.revoked_at.is_(None))
            .order_by(Consent.id.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def save(self, consent: Consent) -> Consent:
        """Insert or update; a paper number taken concurrently is a Conflict (the caller rolls back)."""
        try:
            return await self.add(consent)
        except IntegrityError as e:
            if violated_constraint(e) != CONSENT_NUMBER_CONSTRAINT:
                raise
            raise Conflict("Consent paper number is already used") from None


class StatusHistoryRepository(BaseRepository[StatusHistory]):
    model = StatusHistory

    async def list_for(self, entity_type: str, entity_id: int) -> list[StatusHistory]:
        stmt = (
            select(StatusHistory)
            .where(StatusHistory.entity_type == entity_type, StatusHistory.entity_id == entity_id)
            .order_by(StatusHistory.changed_at)
        )
        return list(await self.session.scalars(stmt))


class AuditLogRepository(BaseRepository[AuditLog]):
    model = AuditLog

    async def list_recent(self, *, limit: int = 100, offset: int = 0) -> list[AuditLog]:
        stmt = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
        return list(await self.session.scalars(stmt))

    async def journal(
        self,
        *,
        starts_from: datetime | None,
        starts_before: datetime | None,
        action: str | None,
        before_id: int | None,
        limit: int,
    ) -> list[Any]:
        """Entries with the name of who acted, newest first."""
        stmt = select(
            AuditLog.id,
            AuditLog.created_at,
            AuditLog.user_id,
            AuditLog.action,
            AuditLog.entity_type,
            AuditLog.entity_id,
            User.last_name,
            User.first_name,
            User.middle_name,
            User.role,
        ).outerjoin(User, User.id == AuditLog.user_id)
        if starts_from is not None:
            stmt = stmt.where(AuditLog.created_at >= starts_from)
        if starts_before is not None:
            stmt = stmt.where(AuditLog.created_at < starts_before)
        if action is not None:
            stmt = stmt.where(AuditLog.action == action)
        if before_id is not None:
            stmt = stmt.where(AuditLog.id < before_id)
        return list((await self.session.execute(stmt.order_by(AuditLog.id.desc()).limit(limit))).all())


class RefreshTokenRepository(BaseRepository[RefreshToken]):
    model = RefreshToken

    async def get_by_hash(self, token_hash: str, *, for_update: bool = False) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.session.scalar(stmt)

    async def revoke_all_for_user(self, user_id: int, now: datetime) -> list[RefreshToken]:
        """Mark every active token of the user as revoked; returns them (for the Redis blacklist)."""
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .with_for_update()
        )
        tokens = list(await self.session.scalars(stmt))
        for token in tokens:
            token.revoked_at = now
        await self.session.flush()
        return tokens
