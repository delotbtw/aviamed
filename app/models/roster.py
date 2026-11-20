from datetime import date

from sqlalchemy import CHAR, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuthorshipMixin, Base, IdMixin, TimestampMixin
from app.models.types import Encrypted, date_codec


class CoachRoster(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    """A coach's list of athletes; a row is linked to an account once that person registers."""

    __tablename__ = "coach_roster"
    __table_args__ = (UniqueConstraint("coach_id", "identity_hash", name="uq_coach_roster_coach_id_identity_hash"),)

    coach_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    last_name: Mapped[str] = mapped_column(String(100))
    first_name: Mapped[str] = mapped_column(String(100))
    middle_name: Mapped[str | None] = mapped_column(String(100))
    birth_date: Mapped[date] = mapped_column(Encrypted("coach_roster.birth_date", date_codec))
    identity_hash: Mapped[str] = mapped_column(CHAR(64), index=True)
    study_group: Mapped[str | None] = mapped_column(String(64))
    athlete_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), unique=True)
