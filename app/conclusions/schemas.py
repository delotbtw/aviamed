from dataclasses import dataclass
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import CaseStatus, Decision, JournalCategory
from app.schedule.schemas import Id


class ConclusionCreate(BaseModel):
    case_id: Id
    decision: Decision
    admitted_training: bool = False
    admitted_competitions: bool = False
    admitted_physical_events: bool = False
    admitted_gto: bool = False
    event_name: str | None = Field(default=None, max_length=255)
    sport_discipline: str | None = Field(default=None, max_length=255)
    restrictions_term: str | None = Field(default=None, max_length=128)
    restrictions: str | None = Field(default=None, max_length=2000)
    valid_until: date | None = None


class ConclusionRead(ConclusionCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    number: str
    doctor_id: int
    issued_at: datetime
    expired: bool = False


class ClearanceStatus(BaseModel):
    """What coach and registrar may see: status and term, no diagnoses."""

    case_id: int
    case_status: CaseStatus
    decision: Decision | None
    has_restrictions: bool | None
    valid_until: date | None


@dataclass(frozen=True, slots=True)
class JournalRow:
    ordinal: int
    number: str
    exam_date: date
    full_name: str
    birth_date: date
    health_group: int | None
    physical_group: str | None
    doctor_name: str
    category: JournalCategory
    note: str | None
