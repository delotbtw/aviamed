from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import AppointmentStatus, CaseStatus, CertificateStatus, ExamResult, ExamStatus, StressProtocol


class CaseCreate(BaseModel):
    athlete_id: int = Field(ge=1, le=2**31 - 1)


class CaseRead(BaseModel):
    """Status view only: no medical details."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    athlete_id: int
    program_id: int
    status: CaseStatus
    opened_at: datetime
    closed_at: datetime | None
    valid_until: date | None


class CaseAppointment(BaseModel):
    """Time only: athletes must not learn who the doctor is."""

    id: int
    start_at: datetime
    end_at: datetime
    status: AppointmentStatus


class IndicatorRead(BaseModel):
    key: str
    label: str
    unit: str | None
    value: str | int | float | bool | None


class StressTestRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    protocol: StressProtocol
    hr_rest: int | None
    hr_peak: int | None
    hr_rec_1m: int | None
    hr_rec_3m: int | None
    bp_before: str | None
    bp_after: str | None
    spo2_min: int | None
    power_w: int | None
    duration_s: int | None
    pwc170: Decimal | None
    borg_score: int | None
    ecg_note: str | None
    vo2max: Decimal | None


class AttemptRead(BaseModel):
    """The result fields stay empty for those who may not see results."""

    examination_id: int
    attempt: int
    is_current: bool
    status: ExamStatus
    performed_at: datetime | None
    result: ExamResult | None = None
    findings: str | None = None
    indicators: list[IndicatorRead] = Field(default_factory=list)
    stress_test: StressTestRead | None = None


class RouteStep(BaseModel):
    exam_type_id: int
    name: str
    position: int
    is_required: bool
    status: ExamStatus
    attempt: int
    can_book: bool
    appointment: CaseAppointment | None


class CaseStep(RouteStep):
    attempts: list[AttemptRead]


class RouteRead(BaseModel):
    case_id: int
    program_name: str
    status: CaseStatus
    steps: list[RouteStep]
    certificate_status: CertificateStatus | None = None


class CaseCard(CaseRead):
    athlete_name: str
    program_name: str
    results_visible: bool
    steps: list[CaseStep]
    other_appointments: list[CaseAppointment]
    certificate_status: CertificateStatus | None = None
    certificate_number: str | None = None
    # The director's comment of the latest return; only for those who act on it.
    return_comment: str | None = None
