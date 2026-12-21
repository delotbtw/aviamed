"""Pages "Решения о допуске": the sports doctor decides on the cases the director has approved."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from app.composition import CaseServiceDep, ConclusionServiceDep
from app.conclusions.schemas import ConclusionCreate
from app.core.deps import ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, NotFound
from app.core.rbac import Action, roles_for
from app.models.enums import CaseStatus, Decision
from app.models.user import User
from app.web import messages
from app.web import schedule_messages as texts
from app.web.dates import normalize_dates, show_dates
from app.web.deps import require_page_roles
from app.web.documents import document_links
from app.web.forms import ItemId, echo, form_payload, redirect, reload_actor, render
from app.web.nav import ADMISSIONS_PATH

router = APIRouter(include_in_schema=False)

_sports_doctors = require_page_roles(*roles_for(Action.CONCLUSION_ISSUE))

DECISION_LABELS = {
    Decision.ADMITTED: "Допущен",
    Decision.ADMITTED_RESTRICTED: "Допущен с ограничениями",
    Decision.NOT_ADMITTED: "Не допущен",
}
POINTS = (
    ("admitted_training", "К учебно-тренировочным мероприятиям"),
    ("admitted_competitions", "К спортивным соревнованиям"),
    ("admitted_physical_events", "К физкультурным мероприятиям"),
    ("admitted_gto", "К выполнению нормативов ГТО"),
)


@router.get(ADMISSIONS_PATH)
async def admissions_page(
    request: Request,
    service: ConclusionServiceDep,
    user: Annotated[User, Depends(_sports_doctors)],
    saved: bool = False,
):
    rows = await service.queue(user)
    sections = [
        ("Ждут решения", [r for r in rows if r.case_status is CaseStatus.AWAITING_CONCLUSION]),
        ("Решение принято", [r for r in rows if r.case_status is not CaseStatus.AWAITING_CONCLUSION]),
    ]
    found = {row.case_id: await service.get(user, row.case_id) for row in sections[1][1]}
    decisions = {case_id: conclusion for case_id, conclusion in found.items() if conclusion is not None}
    context = {"user": user, "sections": sections, "saved": saved}
    context |= {"decisions": decisions, "decision_labels": DECISION_LABELS}
    return render(request, "cabinet/admissions.html", "cabinet/admissions.html", context)


async def _admission_page(
    request: Request,
    user: User,
    case_id: int,
    cases: CaseServiceDep,
    service: ConclusionServiceDep,
    ip: str | None,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    code: int = status.HTTP_200_OK,
) -> Response:
    try:
        card = await cases.card(user, case_id, ip)
        conclusion = await service.get(user, case_id)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    context: dict[str, Any] = {
        "user": user,
        "card": card,
        "conclusion": conclusion,
        "documents": document_links(user, card.id, card.status, card.certificate_status),
        "can_cancel": False,
        "cancelled": False,
        "error": None,
        "values": values or {},
        "errors": errors or {},
        "decision_options": [(d.value, label) for d, label in DECISION_LABELS.items()],
        "decision_labels": DECISION_LABELS,
        "points": POINTS,
    }
    return render(request, "cabinet/admission.html", "cabinet/admission.html", context, code)


@router.get(f"{ADMISSIONS_PATH}/{{case_id}}")
async def admission_page(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    service: ConclusionServiceDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_sports_doctors)],
):
    return await _admission_page(request, user, case_id, cases, service, ip)


@router.post(f"{ADMISSIONS_PATH}/{{case_id}}")
async def decide(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    service: ConclusionServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_sports_doctors)],
):
    typed = await form_payload(request)
    payload, errors = normalize_dates(typed)
    actor_id = user.id
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    if not errors:
        try:
            data = ConclusionCreate.model_validate({**payload, "case_id": case_id})
            await service.issue(data, user, ip)
        except ValidationError as exc:
            errors = messages.validation_errors(exc)
        except NotFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND) from None
        except DomainError as exc:
            code = http_status_for(exc)
            errors = {messages.GENERAL: texts.action_message(exc, {})}
            await uow.rollback()
            user = await reload_actor(users, actor_id)
        else:
            return redirect(request, f"{ADMISSIONS_PATH}?saved=1")
    values = show_dates(echo(typed))
    return await _admission_page(request, user, case_id, cases, service, ip, values=values, errors=errors, code=code)
