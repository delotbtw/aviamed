from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuthorshipMixin, Base, IdMixin, TimestampMixin
from app.models.types import Encrypted, str_codec


class Consent(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    """Consent registry: paper number and date and/or the online acceptance, no scans (docs/08)."""

    __tablename__ = "consents"
    __table_args__ = (
        CheckConstraint("(paper_number IS NULL) = (signed_at IS NULL)", name="paper_number_with_signed_at"),
        # One active paper consent number per consent type (revoked consents free the number).
        Index(
            "uq_consents_type_paper_number_active",
            "consent_type",
            "paper_number",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    consent_type: Mapped[str] = mapped_column(String(64))
    paper_number: Mapped[str | None] = mapped_column(String(64))
    signed_at: Mapped[date | None] = mapped_column(Date)
    revoked_at: Mapped[date | None] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    text_version: Mapped[str | None] = mapped_column(String(32))
    representative_name: Mapped[str | None] = mapped_column(Encrypted("consents.representative_name", str_codec))


class StatusHistory(IdMixin, Base):
    __tablename__ = "status_history"

    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    entity_id: Mapped[int] = mapped_column(index=True)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32))
    changed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    comment: Mapped[str | None] = mapped_column(Text)


class AuditLog(IdMixin, Base):
    """Only identifiers, never the data itself (GOST R ISO 27789)."""

    __tablename__ = "audit_log"

    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[int | None]
    ip: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class RefreshToken(IdMixin, Base):
    __tablename__ = "refresh_tokens"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
