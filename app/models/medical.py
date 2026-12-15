from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuthorshipMixin, Base, IdMixin, TimestampMixin, enum_col
from app.models.enums import CaseStatus, Decision, ExamResult, ExamStatus, StressProtocol
from app.models.types import Encrypted, decimal_codec, enum_codec, int_codec, json_codec, str_codec


class MedicalCase(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    __tablename__ = "medical_cases"
    __table_args__ = (
        # One active case per athlete and program.
        Index(
            "uq_medical_cases_active",
            "athlete_id",
            "program_id",
            unique=True,
            postgresql_where=text("status NOT IN ('completed', 'cancelled', 'expired')"),
        ),
    )

    athlete_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    program_id: Mapped[int] = mapped_column(ForeignKey("exam_programs.id", ondelete="RESTRICT"))
    status: Mapped[CaseStatus] = mapped_column(
        enum_col(CaseStatus, "case_status"), default=CaseStatus.REGISTERED, index=True
    )
    opened_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[date | None] = mapped_column(Date)
    # Optimistic locking against concurrent edits.
    version: Mapped[int] = mapped_column(default=1, server_default="1")

    __mapper_args__ = {"version_id_col": version}


class Examination(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    __tablename__ = "examinations"
    __table_args__ = (
        # A repeated examination is a new row; only the latest attempt of a step is current.
        Index(
            "uq_examinations_current",
            "case_id",
            "exam_type_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    case_id: Mapped[int] = mapped_column(ForeignKey("medical_cases.id", ondelete="RESTRICT"), index=True)
    exam_type_id: Mapped[int] = mapped_column(ForeignKey("exam_types.id", ondelete="RESTRICT"))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id", ondelete="RESTRICT"))
    status: Mapped[ExamStatus] = mapped_column(enum_col(ExamStatus, "exam_status"), default=ExamStatus.PENDING)
    result: Mapped[ExamResult | None] = mapped_column(Encrypted("examinations.result", enum_codec(ExamResult)))
    findings: Mapped[str | None] = mapped_column(Encrypted("examinations.findings", str_codec))
    performed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_required: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    position: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    attempt: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    indicators: Mapped[dict[str, Any] | None] = mapped_column(Encrypted("examinations.indicators", json_codec))
    lab_code: Mapped[str | None] = mapped_column(Encrypted("examinations.lab_code", str_codec))


class StressTest(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    __tablename__ = "stress_tests"

    examination_id: Mapped[int] = mapped_column(ForeignKey("examinations.id", ondelete="RESTRICT"), unique=True)
    protocol: Mapped[StressProtocol] = mapped_column(enum_col(StressProtocol, "stress_protocol"))
    hr_rest: Mapped[int | None] = mapped_column(Encrypted("stress_tests.hr_rest", int_codec))
    hr_peak: Mapped[int | None] = mapped_column(Encrypted("stress_tests.hr_peak", int_codec))
    hr_rec_1m: Mapped[int | None] = mapped_column(Encrypted("stress_tests.hr_rec_1m", int_codec))
    hr_rec_3m: Mapped[int | None] = mapped_column(Encrypted("stress_tests.hr_rec_3m", int_codec))
    bp_before: Mapped[str | None] = mapped_column(Encrypted("stress_tests.bp_before", str_codec))
    bp_after: Mapped[str | None] = mapped_column(Encrypted("stress_tests.bp_after", str_codec))
    spo2_min: Mapped[int | None] = mapped_column(Encrypted("stress_tests.spo2_min", int_codec))
    power_w: Mapped[int | None] = mapped_column(Encrypted("stress_tests.power_w", int_codec))
    duration_s: Mapped[int | None] = mapped_column(Encrypted("stress_tests.duration_s", int_codec))
    pwc170: Mapped[Decimal | None] = mapped_column(Encrypted("stress_tests.pwc170", decimal_codec))
    borg_score: Mapped[int | None] = mapped_column(Encrypted("stress_tests.borg_score", int_codec))
    ecg_note: Mapped[str | None] = mapped_column(Encrypted("stress_tests.ecg_note", str_codec))
    vo2max: Mapped[Decimal | None] = mapped_column(Encrypted("stress_tests.vo2max", decimal_codec))


class Conclusion(IdMixin, TimestampMixin, AuthorshipMixin, Base):
    __tablename__ = "conclusions"
    __table_args__ = (
        # A refusal has no term; an admission always has one.
        CheckConstraint("(valid_until IS NULL) = (decision = 'not_admitted')", name="term"),
        CheckConstraint("decision <> 'admitted_restricted' OR restrictions IS NOT NULL", name="restrictions_text"),
    )

    # The record number given when the certificate was approved.
    number: Mapped[str] = mapped_column(
        String(64), ForeignKey("health_certificates.number", ondelete="RESTRICT"), unique=True
    )
    # One conclusion per case.
    case_id: Mapped[int] = mapped_column(ForeignKey("medical_cases.id", ondelete="RESTRICT"), unique=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    decision: Mapped[Decision] = mapped_column(enum_col(Decision, "decision"))
    admitted_training: Mapped[bool] = mapped_column(Boolean, default=False)
    admitted_competitions: Mapped[bool] = mapped_column(Boolean, default=False)
    admitted_physical_events: Mapped[bool] = mapped_column(Boolean, default=False)
    admitted_gto: Mapped[bool] = mapped_column(Boolean, default=False)
    event_name: Mapped[str | None] = mapped_column(String(255))
    sport_discipline: Mapped[str | None] = mapped_column(String(255))
    restrictions_term: Mapped[str | None] = mapped_column(Encrypted("conclusions.restrictions_term", str_codec))
    restrictions: Mapped[str | None] = mapped_column(Encrypted("conclusions.restrictions", str_codec))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[date | None] = mapped_column(Date)
