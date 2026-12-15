"""Health certificates, the two registration journals and the record number counter."""

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, SmallInteger, String, func
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.models.base import AuthorshipMixin, Base, IdMixin, TimestampMixin, enum_col
from app.models.enums import CertificateStatus, JournalCategory
from app.models.types import Encrypted, date_codec, int_codec, str_codec


class RecordCounter(Base):
    """Last record number of a year. The row stays locked until commit, so numbers have no gaps and no repeats."""

    __tablename__ = "record_counters"

    year: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    last_value: Mapped[int] = mapped_column()


class HealthCertificate(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    """Form 086/у of one case. It gets its record number when the director approves it."""

    __tablename__ = "health_certificates"
    __table_args__ = (
        CheckConstraint(
            "(status = 'approved') = (number IS NOT NULL) AND (status = 'approved') = (approved_at IS NOT NULL)",
            name="approval",
        ),
    )

    case_id: Mapped[int] = mapped_column(ForeignKey("medical_cases.id", ondelete="RESTRICT"), unique=True)
    status: Mapped[CertificateStatus] = mapped_column(
        enum_col(CertificateStatus, "certificate_status"), default=CertificateStatus.AWAITING, index=True
    )
    number: Mapped[str | None] = mapped_column(String(64), unique=True)
    health_group: Mapped[int | None] = mapped_column(Encrypted("health_certificates.health_group", int_codec))
    physical_group: Mapped[str | None] = mapped_column(Encrypted("health_certificates.physical_group", str_codec))
    return_comment: Mapped[str | None] = mapped_column(Encrypted("health_certificates.return_comment", str_codec))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class _JournalColumns(IdMixin):
    """A snapshot taken on the day of the decision; rows are never edited."""

    exam_date: Mapped[date] = mapped_column(Date, index=True)
    full_name: Mapped[str] = mapped_column(String(320))
    doctor_name: Mapped[str] = mapped_column(String(320))
    category: Mapped[JournalCategory] = mapped_column(
        enum_col(JournalCategory, "journal_category"), default=JournalCategory.SPORT
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @declared_attr
    def birth_date(cls) -> Mapped[date]:
        return mapped_column(Encrypted(f"{cls.__tablename__}.birth_date", date_codec))

    @declared_attr
    def health_group(cls) -> Mapped[int | None]:
        return mapped_column(Encrypted(f"{cls.__tablename__}.health_group", int_codec))

    @declared_attr
    def physical_group(cls) -> Mapped[str | None]:
        return mapped_column(Encrypted(f"{cls.__tablename__}.physical_group", str_codec))

    @declared_attr
    def note(cls) -> Mapped[str | None]:
        return mapped_column(Encrypted(f"{cls.__tablename__}.note", str_codec))


class CertificateJournalEntry(_JournalColumns, Base):
    __tablename__ = "certificate_journal"

    number: Mapped[str] = mapped_column(
        String(64), ForeignKey("health_certificates.number", ondelete="RESTRICT"), unique=True
    )


class AdmissionJournalEntry(_JournalColumns, Base):
    __tablename__ = "admission_journal"

    number: Mapped[str] = mapped_column(
        String(64), ForeignKey("certificate_journal.number", ondelete="RESTRICT"), unique=True
    )
