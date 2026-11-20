"""A person as described by an external account system (the university personal account)."""

from datetime import date

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class ExternalProfile(BaseModel):
    """Field limits match the columns the values are stored in."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)

    subject: str = Field(min_length=1, max_length=64)
    last_name: str = Field(min_length=1, max_length=100)
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: str | None = Field(default=None, max_length=100)
    birth_date: date
    email: EmailStr = Field(max_length=255)
    faculty: str = Field(min_length=1, max_length=255)
    course: int = Field(ge=1, le=6)
    study_group: str = Field(min_length=1, max_length=64)
