"""The university personal account as an identity provider; the demo one stands in for a real OAuth server."""

import logging
import secrets
from datetime import date
from typing import Protocol
from urllib.parse import urlencode

from redis.asyncio import Redis

from app.core.exceptions import NotFound
from app.core.redis import REDIS_ERRORS
from app.users.external import ExternalProfile

log = logging.getLogger(__name__)


class MaiUnavailable(NotFound):
    """Without Redis one-time codes and tickets cannot be trusted, so this sign-in is closed."""

    default_message = "Sign-in through the university account is unavailable"


class MaiProvider(Protocol):
    def authorize_url(self, state: str) -> str:
        """Where to send the browser; the provider must return `state` unchanged to the callback."""
        ...

    async def exchange(self, code: str) -> ExternalProfile | None:
        """One-time authorization code to the profile; None if the code is unknown, used or expired."""
        ...


def _demo_student(
    number: int, names: tuple[str, str, str | None], born: date, faculty: str, course: int, group: str
) -> ExternalProfile:
    last_name, first_name, middle_name = names
    return ExternalProfile(
        subject=f"demo-mai-{number}",
        last_name=last_name,
        first_name=first_name,
        middle_name=middle_name,
        birth_date=born,
        email=f"demo-mai-{number}@example.com",
        faculty=faculty,
        course=course,
        study_group=group,
    )


DEMO_STUDENTS: tuple[ExternalProfile, ...] = (
    _demo_student(1, ("Примерова", "Анна", "Тестовна"), date(2006, 3, 12), "Институт № 1", 3, "ДЕМО-301"),
    _demo_student(2, ("Образцов", "Пётр", "Демович"), date(2004, 7, 5), "Институт № 3", 5, "ДЕМО-502"),
    _demo_student(3, ("Макетова", "Мария", None), date(2009, 10, 21), "Институт № 8", 1, "ДЕМО-103"),
    _demo_student(4, ("Шаблонов", "Илья", "Примерович"), date(2007, 1, 30), "Институт № 4", 2, "ДЕМО-204"),
    _demo_student(5, ("Тестова", "Ольга", "Макетовна"), date(2002, 11, 17), "Институт № 6", 6, "ДЕМО-605"),
)


class DemoMaiProvider:
    """Fictional students and no passwords: choosing a student stands for signing in at the university."""

    CODE_PREFIX = "mai:code:"
    CODE_TTL_S = 120

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    def authorize_url(self, state: str) -> str:
        return f"/mai/demo?{urlencode({'state': state})}"

    def students(self) -> tuple[ExternalProfile, ...]:
        return DEMO_STUDENTS

    async def issue_code(self, subject: str) -> str | None:
        if all(student.subject != subject for student in DEMO_STUDENTS):
            return None
        code = secrets.token_urlsafe(32)
        try:
            await self.redis.set(self.CODE_PREFIX + code, subject, ex=self.CODE_TTL_S)
        except REDIS_ERRORS:
            log.warning("Redis unavailable: university sign-in is closed")
            raise MaiUnavailable from None
        return code

    async def exchange(self, code: str) -> ExternalProfile | None:
        try:
            subject = await self.redis.getdel(self.CODE_PREFIX + code)
        except REDIS_ERRORS:
            log.warning("Redis unavailable: university sign-in is closed")
            raise MaiUnavailable from None
        return next((student for student in DEMO_STUDENTS if student.subject == subject), None)
