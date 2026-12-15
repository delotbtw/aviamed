from dataclasses import dataclass
from datetime import datetime

from app.models.enums import CaseStatus, CertificateStatus


@dataclass(frozen=True, slots=True)
class CertificateRow:
    case_id: int
    athlete_name: str
    program_name: str
    status: CertificateStatus
    case_status: CaseStatus
    number: str | None
    approved_at: datetime | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class CertificateRead:
    case_id: int
    status: CertificateStatus
    number: str | None
    health_group: int | None
    physical_group: str | None
    return_comment: str | None
    approved_at: datetime | None
