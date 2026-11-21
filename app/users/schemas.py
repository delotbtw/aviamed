from datetime import date, datetime
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.rbac import Role
from app.core.validators import Name, NormalizedEmail, Phone, StrictModel, check_password_policy
from app.models.enums import ApprovalStatus, Sex, TrainingStage

MAX_AGE_YEARS = 120

PaperNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
BranchName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
CodeText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Course = Annotated[int, Field(ge=1, le=6)]


def _birth_date_range(v: date) -> date:
    today = date.today()
    if v > today:
        raise ValueError("birth_date must not be in the future")
    if v.year < today.year - MAX_AGE_YEARS or (
        v.year == today.year - MAX_AGE_YEARS and (v.month, v.day) < (today.month, today.day)
    ):
        raise ValueError(f"birth_date must not be older than {MAX_AGE_YEARS} years")
    return v


def _not_future(v: date) -> date:
    if v > date.today():
        raise ValueError("consent_signed_at must not be in the future")
    return v


BirthDate = Annotated[date, AfterValidator(_birth_date_range)]
PastDate = Annotated[date, AfterValidator(_not_future)]


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    role: Role
    last_name: str
    first_name: str
    middle_name: str | None
    phone: str | None
    is_active: bool


class _NewAccount(StrictModel):
    """Fields shared by every account created by staff."""

    email: NormalizedEmail
    password: str
    last_name: Name
    first_name: Name
    middle_name: Name | None = None
    phone: Phone | None = None

    @model_validator(mode="after")
    def _password_policy(self) -> Self:
        check_password_policy(self.password, self.email)
        return self


# Profile fields allowed per role of the created user.
_DOCTOR_FIELDS = frozenset({"specialty_id", "cabinet"})
_STAFF_FIELDS = frozenset({"position", "workplace"})
_COACH_FIELDS = frozenset({"sport_id"})
_ROLE_FIELDS: dict[Role, frozenset[str]] = {
    Role.DOCTOR: _DOCTOR_FIELDS,
    Role.SPORTS_DOCTOR: _DOCTOR_FIELDS,
    Role.DIRECTOR: _STAFF_FIELDS,
    Role.REGISTRAR: _STAFF_FIELDS,
    Role.ADMIN: _STAFF_FIELDS,
    Role.COACH: _COACH_FIELDS,
}


class UserCreate(_NewAccount):
    role: Role
    # doctor, sports doctor
    specialty_id: int | None = None
    cabinet: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None = None
    # registrar, director, admin
    position: Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)] | None = None
    workplace: Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)] | None = None
    # coach
    sport_id: int | None = None

    @model_validator(mode="after")
    def _role_profile(self) -> Self:
        if self.role not in _ROLE_FIELDS:
            raise ValueError("Athletes are registered via /users/athletes")
        allowed = _ROLE_FIELDS[self.role]
        foreign = (_DOCTOR_FIELDS | _STAFF_FIELDS | _COACH_FIELDS) & self.model_fields_set - allowed
        if foreign:
            raise ValueError(f"Fields not allowed for role {self.role.value}: {', '.join(sorted(foreign))}")
        if _ROLE_FIELDS[self.role] is _DOCTOR_FIELDS and self.specialty_id is None:
            raise ValueError("specialty_id is required for a doctor")
        return self


class AthleteRegister(_NewAccount):
    """Registration by registrar at a personal visit, incl. paper consent number."""

    birth_date: BirthDate
    sex: Sex
    sport_id: int | None = None
    coach_id: int | None = None
    faculty: ShortText | None = None
    study_group: CodeText | None = None
    training_stage: TrainingStage | None = None
    registry_number: CodeText | None = None
    consent_paper_number: PaperNumber
    consent_signed_at: PastDate


class AthleteExternalRegistration(StrictModel):
    """Self-registration when names, birth date, email and studies come from the external account."""

    sex: Sex
    sport_id: int | None = None
    phone: Phone | None = None
    branch: BranchName | None = None
    lab_code: CodeText | None = None
    consent: bool = False
    representative_name: ShortText | None = None


class AthleteSelfRegistration(AthleteExternalRegistration):
    """Self-registration by the public form."""

    email: NormalizedEmail
    password: str
    last_name: Name
    first_name: Name
    middle_name: Name | None = None
    birth_date: BirthDate
    faculty: ShortText | None = None
    course: Course | None = None
    study_group: CodeText | None = None

    @model_validator(mode="after")
    def _password_policy(self) -> Self:
        check_password_policy(self.password, self.email)
        return self


class AthletesQuery(BaseModel):
    search: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    pending_only: bool = False
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    offset: Annotated[int, Field(ge=0, le=1_000_000)] = 0


class AthleteCardUpdate(StrictModel):
    """Only the fields that are sent are changed. The two consent fields go together."""

    last_name: Name | None = None
    first_name: Name | None = None
    middle_name: Name | None = None
    phone: Phone | None = None
    birth_date: BirthDate | None = None
    sex: Sex | None = None
    sport_id: int | None = None
    faculty: ShortText | None = None
    branch: BranchName | None = None
    course: Course | None = None
    study_group: CodeText | None = None
    training_stage: TrainingStage | None = None
    registry_number: CodeText | None = None
    lab_code: CodeText | None = None
    health_group: Annotated[int, Field(ge=1, le=4)] | None = None
    consent_paper_number: PaperNumber | None = None
    consent_signed_at: PastDate | None = None

    @field_validator("last_name", "first_name", "birth_date", "sex")
    @classmethod
    def _not_null(cls, v: object) -> object:
        if v is None:
            raise ValueError("must not be null")
        return v

    @model_validator(mode="after")
    def _consent_pair(self) -> Self:
        sent = {"consent_paper_number", "consent_signed_at"} & self.model_fields_set
        if sent and (len(sent) == 1 or (self.consent_paper_number is None) != (self.consent_signed_at is None)):
            raise ValueError("consent_paper_number and consent_signed_at go together")
        return self


class AthleteListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    last_name: str
    first_name: str
    middle_name: str | None
    is_active: bool
    faculty: str | None
    study_group: str | None
    approval_status: ApprovalStatus


class CoachHint(BaseModel):
    coach_id: int
    coach_name: str


class AthleteCard(BaseModel):
    """Profile and consent of one athlete. `lab_code` and `health_group` stay None for those who may not see them."""

    id: int
    email: str
    last_name: str
    first_name: str
    middle_name: str | None
    phone: str | None
    is_active: bool
    birth_date: date
    is_minor: bool
    sex: Sex
    sport_id: int | None
    sport_name: str | None
    coach_id: int | None
    coach_name: str | None
    faculty: str | None
    branch: str | None
    course: int | None
    study_group: str | None
    training_stage: TrainingStage | None
    registry_number: str | None
    lab_code: str | None
    health_group: int | None
    approval_status: ApprovalStatus
    approved_at: datetime | None
    consent_paper_number: str | None
    consent_signed_at: date | None
    consent_accepted_at: datetime | None
    consent_text_version: str | None
    representative_name: str | None


class ProfileUpdate(StrictModel):
    phone: Phone | None = None
    first_name: Name | None = None
    last_name: Name | None = None
    middle_name: Name | None = None

    @model_validator(mode="after")
    def _non_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        for field in ("first_name", "last_name"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} must not be null")
        return self
