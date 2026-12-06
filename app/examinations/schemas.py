from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.cases.schemas import IndicatorRead, StressTestRead
from app.models.enums import AppointmentStatus, ExamKind, ExamResult, ExamStatus, StressProtocol
from app.users.schemas import CodeText

EntityId = Annotated[int, Field(ge=1, le=2**31 - 1)]
# Checked against the result form of the examination type by the service.
IndicatorValues = Annotated[dict[str, str | int | float | None], Field(max_length=50)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
HeartRate = Annotated[int, Field(ge=30, le=250)]
BloodPressure = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{2,3}/\d{2,3}$")]


class ResultHeader(BaseModel):
    appointment_id: EntityId
    status: Literal[ExamStatus.DONE, ExamStatus.ADDITIONAL]
    result: ExamResult
    findings: LongText | None = None


class ExamResultIn(ResultHeader):
    indicators: IndicatorValues = Field(default_factory=dict)


class StressTestIn(ResultHeader):
    protocol: StressProtocol
    hr_rest: Annotated[int, Field(ge=30, le=220)]
    hr_peak: HeartRate
    hr_rec_1m: HeartRate | None = None
    hr_rec_3m: HeartRate | None = None
    bp_before: BloodPressure
    bp_after: BloodPressure
    spo2_min: Annotated[int, Field(ge=50, le=100)] | None = None
    power_w: Annotated[int, Field(ge=10, le=600)] | None = None
    duration_s: Annotated[int, Field(ge=1, le=7200)] | None = None
    pwc170: Annotated[Decimal, Field(ge=0, le=3000, max_digits=7, decimal_places=2)] | None = None
    borg_score: Annotated[int, Field(ge=6, le=20)] | None = None
    ecg_note: LongText | None = None
    vo2max: Annotated[Decimal, Field(ge=10, le=100, max_digits=5, decimal_places=1)] | None = None

    @field_validator("bp_before", "bp_after")
    @classmethod
    def pressure_in_range(cls, value: str) -> str:
        systolic, diastolic = (int(part) for part in value.split("/"))
        if not (60 <= systolic <= 260 and 30 <= diastolic <= 160 and systolic > diastolic):
            raise ValueError("blood pressure is out of range")
        return value

    @model_validator(mode="after")
    def peak_not_below_rest(self) -> "StressTestIn":
        if self.hr_peak < self.hr_rest:
            raise ValueError("hr_peak must not be lower than hr_rest")
        return self


class LabMatchIn(BaseModel):
    exam_type_id: EntityId
    lab_code: CodeText
    indicators: IndicatorValues = Field(default_factory=dict)


class LabConfirmIn(LabMatchIn):
    athlete_id: EntityId


class LabCandidate(BaseModel):
    athlete_id: int
    athlete_name: str
    birth_date: date


class LabSaved(BaseModel):
    """No values: the registrar does not see results once they are saved."""

    examination_id: int
    case_id: int
    athlete_id: int
    exam_type_id: int
    attempt: int


class FormField(BaseModel):
    key: str
    label: str
    unit: str | None = None
    kind: Literal["number", "text", "choice"]
    required: bool
    min: float | None = None
    max: float | None = None
    options: list[str] = Field(default_factory=list)


class LabExamType(BaseModel):
    id: int
    name: str
    fields: list[FormField]


class QueueItem(BaseModel):
    appointment_id: int
    case_id: int
    appointment_status: AppointmentStatus
    start_at: datetime
    end_at: datetime
    athlete_name: str
    exam_type_id: int
    exam_name: str
    step_status: ExamStatus


class ResultForm(QueueItem):
    kind: ExamKind
    is_stress_test: bool
    attempt: int
    """Number of the attempt the submitted result will become."""
    fields: list[FormField]


class ExaminationRead(BaseModel):
    """Nothing about the doctor: athletes read this too."""

    id: int
    case_id: int
    exam_type_id: int
    name: str
    attempt: int
    is_current: bool
    status: ExamStatus
    performed_at: datetime | None
    result: ExamResult | None
    findings: str | None
    indicators: list[IndicatorRead]
    stress_test: StressTestRead | None
