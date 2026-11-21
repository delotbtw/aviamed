import unicodedata
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator

from app.core.validators import StrictModel
from app.users.schemas import MAX_AGE_YEARS

NAME_MAX = 100
STUDY_GROUP_MAX = 64


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


def _text(limit: int) -> AfterValidator:
    def check(value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("не заполнено")
        if len(value) > limit:
            raise ValueError(f"длиннее {limit} символов")
        if any(unicodedata.category(char) in ("Cc", "Cs") for char in value):
            raise ValueError("есть недопустимые символы")
        return value

    return AfterValidator(check)


def _birth_date_range(value: date) -> date:
    today = date.today()
    if value > today:
        raise ValueError("дата в будущем")
    if (today.year - value.year, today.month, today.day) > (MAX_AGE_YEARS, value.month, value.day):
        raise ValueError(f"дата раньше, чем {MAX_AGE_YEARS} лет назад")
    return value


class RosterRowCreate(StrictModel):
    last_name: Annotated[str, _text(NAME_MAX)]
    first_name: Annotated[str, _text(NAME_MAX)]
    middle_name: Annotated[Annotated[str, _text(NAME_MAX)] | None, BeforeValidator(_blank_to_none)] = None
    birth_date: Annotated[date, AfterValidator(_birth_date_range)]
    study_group: Annotated[Annotated[str, _text(STUDY_GROUP_MAX)] | None, BeforeValidator(_blank_to_none)] = None


class TeamMember(BaseModel):
    """What a coach may know about an athlete of the team: nothing medical."""

    last_name: str
    first_name: str
    middle_name: str | None
    birth_date: date
    study_group: str | None
    registered: bool


class RowError(BaseModel):
    row: int  # the row number as the spreadsheet shows it
    reason: str

    def __str__(self) -> str:
        return f"строка {self.row}: {self.reason}"


class ImportReport(BaseModel):
    added: int
    errors: list[RowError]
