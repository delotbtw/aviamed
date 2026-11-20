from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ExamResult, ExamStatus, StressProtocol

# The columns are encrypted text, so the database no longer limits these values.
SmallCount = Annotated[int, Field(ge=0, le=32767)]
BloodPressure = Annotated[str, Field(max_length=16)]


class ExamResultIn(BaseModel):
    result: ExamResult
    findings: str | None = None


class StressTestIn(BaseModel):
    protocol: StressProtocol
    hr_rest: SmallCount | None = None
    hr_peak: SmallCount | None = None
    hr_rec_1m: SmallCount | None = None
    hr_rec_3m: SmallCount | None = None
    bp_before: BloodPressure | None = None
    bp_after: BloodPressure | None = None
    spo2_min: SmallCount | None = None
    power_w: SmallCount | None = None
    duration_s: int | None = Field(default=None, ge=0, le=2**31 - 1)
    pwc170: Decimal | None = Field(default=None, ge=0, max_digits=7, decimal_places=2)
    borg_score: SmallCount | None = None
    ecg_note: str | None = None
    vo2max: Decimal | None = Field(default=None, ge=0, max_digits=5, decimal_places=1)


class ExaminationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_id: int
    exam_type_id: int
    doctor_id: int | None
    status: ExamStatus
    result: ExamResult | None
    findings: str | None
    performed_at: datetime | None
