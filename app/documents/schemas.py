"""Everything a printed form shows. There are no doctor names: the athlete downloads these documents."""

from dataclasses import dataclass
from datetime import date

from app.roster.team import TeamRow


@dataclass(frozen=True, slots=True)
class Organisation:
    name: str
    address: str


@dataclass(frozen=True, slots=True)
class ExamLine:
    name: str
    performed_on: date | None
    outcome: str


@dataclass(frozen=True, slots=True)
class CertificateDocument:
    org: Organisation
    number: str
    issued_on: date
    full_name: str
    birth_date: date
    sex: str
    faculty: str | None
    study_group: str | None
    health_group: int | None
    physical_group: str | None
    examinations: list[ExamLine]


@dataclass(frozen=True, slots=True)
class ConclusionDocument:
    org: Organisation
    number: str
    full_name: str
    birth_date: date
    registry_number: str | None
    event_name: str | None
    sport: str | None
    sport_discipline: str | None
    training_stage: str | None
    admitted: bool
    points: list[tuple[str, bool]]
    restricted: bool
    restrictions_term: str | None
    restrictions: str | None
    issued_on: date
    valid_until: date | None


@dataclass(frozen=True, slots=True)
class TeamSheetDocument:
    org: Organisation
    coach_name: str
    sport: str | None
    made_on: date
    rows: list[TeamRow]


@dataclass(frozen=True, slots=True)
class PdfFile:
    filename: str
    content: bytes
