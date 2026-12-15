"""The two registration journals: certificates for the director, admissions for the sports doctor."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status

from app.composition import ConclusionServiceDep
from app.conclusions.service import ADMISSION_JOURNAL, CERTIFICATE_JOURNAL
from app.core.deps import ClientIp
from app.core.rbac import roles_for
from app.models.enums import JournalCategory
from app.models.user import User
from app.web.deps import require_page_roles
from app.web.forms import render
from app.web.nav import ADMISSION_JOURNAL_PATH, CERTIFICATE_JOURNAL_PATH, PAGE_ACTIONS
from app.web.schedule_messages import DATES_REVERSED
from app.web.schedule_view import read_day

router = APIRouter(include_in_schema=False)

_directors = require_page_roles(*roles_for(PAGE_ACTIONS[CERTIFICATE_JOURNAL_PATH]))
_sports_doctors = require_page_roles(*roles_for(PAGE_ACTIONS[ADMISSION_JOURNAL_PATH]))

CATEGORY_LABELS = {JournalCategory.SPORT: "спорт", JournalCategory.PAID: "платные услуги", JournalCategory.DMS: "ДМС"}


async def _journal_page(
    request: Request, service: ConclusionServiceDep, user: User, ip: str | None, journal: str, path: str
):
    values = {name: request.query_params.get(name, "").strip() for name in ("date_from", "date_to")}
    errors: dict[str, str] = {}
    days = {}
    for name, value in values.items():
        if value:
            days[name], error = read_day(value)
            if error:
                errors[name] = error
    first, last = days.get("date_from"), days.get("date_to")
    if first and last and first > last:
        errors["date_to"] = DATES_REVERSED
    context: dict[str, Any] = {
        "user": user,
        "path": path,
        "values": values,
        "errors": errors,
        "with_note": journal == ADMISSION_JOURNAL,
        "category_labels": CATEGORY_LABELS,
        "rows": [] if errors else await service.journal(user, journal, first, last, ip),
    }
    code = status.HTTP_422_UNPROCESSABLE_CONTENT if errors else status.HTTP_200_OK
    return render(request, "cabinet/journal.html", "cabinet/journal.html", context, code)


@router.get(CERTIFICATE_JOURNAL_PATH)
async def certificate_journal(
    request: Request, service: ConclusionServiceDep, ip: ClientIp, user: Annotated[User, Depends(_directors)]
):
    return await _journal_page(request, service, user, ip, CERTIFICATE_JOURNAL, CERTIFICATE_JOURNAL_PATH)


@router.get(ADMISSION_JOURNAL_PATH)
async def admission_journal(
    request: Request, service: ConclusionServiceDep, ip: ClientIp, user: Annotated[User, Depends(_sports_doctors)]
):
    return await _journal_page(request, service, user, ip, ADMISSION_JOURNAL, ADMISSION_JOURNAL_PATH)
