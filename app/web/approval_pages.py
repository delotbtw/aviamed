"""Pages "Согласование справок": the director checks the results and approves the certificate or returns it."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from starlette.exceptions import HTTPException

from app.certificates.service import CHOOSE_STEPS, COMMENT_REQUIRED
from app.composition import CaseServiceDep, CertificateServiceDep
from app.core.deps import ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, InvalidInput, NotFound
from app.core.rbac import Action, roles_for
from app.models.enums import CaseStatus, CertificateStatus, ExamStatus
from app.models.user import User
from app.web import schedule_messages as texts
from app.web.deps import require_page_roles
from app.web.documents import document_links
from app.web.forms import ItemId, redirect, reload_actor, render
from app.web.nav import APPROVALS_PATH
from app.web.schedule_view import parse_id

router = APIRouter(include_in_schema=False)

_directors = require_page_roles(*roles_for(Action.CERTIFICATE_APPROVE))


@router.get(APPROVALS_PATH)
async def approvals_page(
    request: Request,
    service: CertificateServiceDep,
    user: Annotated[User, Depends(_directors)],
    approved: bool = False,
    returned: bool = False,
):
    grouped = await service.overview(user)
    # a case taken back for an optional step keeps its certificate awaiting, with nothing to decide yet
    waiting = [r for r in grouped[CertificateStatus.AWAITING] if r.case_status is CaseStatus.AWAITING_APPROVAL]
    sections = [
        ("Ждут согласования", waiting),
        ("Возвращены на дообследование", grouped[CertificateStatus.RETURNED]),
        ("Согласованы", grouped[CertificateStatus.APPROVED]),
    ]
    context = {"user": user, "sections": sections, "approved": approved, "returned": returned}
    return render(request, "cabinet/approvals.html", "cabinet/approvals.html", context)


async def _approval_page(
    request: Request,
    user: User,
    case_id: int,
    cases: CaseServiceDep,
    service: CertificateServiceDep,
    ip: str | None,
    *,
    error: str | None = None,
    chosen: list[int] | None = None,
    comment: str = "",
    errors: dict[str, str] | None = None,
    code: int = status.HTTP_200_OK,
) -> Response:
    try:
        card = await cases.card(user, case_id, ip)
        certificate = await service.get(user, case_id)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    context = {
        "user": user,
        "card": card,
        "certificate": certificate,
        "waiting": certificate.status is CertificateStatus.AWAITING and card.status is CaseStatus.AWAITING_APPROVAL,
        "returnable": [step for step in card.steps if step.status is ExamStatus.DONE],
        "documents": document_links(user, card.id, card.status, certificate.status),
        "can_cancel": False,
        "cancelled": False,
        "error": error,
        "chosen": chosen or [],
        "comment": comment,
        "errors": errors or {},
    }
    return render(request, "cabinet/approval.html", "cabinet/approval.html", context, code)


@router.get(f"{APPROVALS_PATH}/{{case_id}}")
async def approval_page(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    service: CertificateServiceDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_directors)],
):
    return await _approval_page(request, user, case_id, cases, service, ip)


@router.post(f"{APPROVALS_PATH}/{{case_id}}/approve")
async def approve(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    service: CertificateServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_directors)],
):
    actor_id = user.id
    try:
        await service.approve(user, case_id, ip)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except DomainError as exc:
        error, code = texts.action_message(exc, {}), http_status_for(exc)
        await uow.rollback()
        user = await reload_actor(users, actor_id)
        return await _approval_page(request, user, case_id, cases, service, ip, error=error, code=code)
    return redirect(request, f"{APPROVALS_PATH}?approved=1")


@router.post(f"{APPROVALS_PATH}/{{case_id}}/return")
async def send_back(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    service: CertificateServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_directors)],
):
    form = await request.form()  # several boxes share one name
    chosen = [id_ for value in form.getlist("step") if (id_ := parse_id(str(value))) is not None]
    comment = str(form.get("comment", ""))
    actor_id = user.id
    try:
        await service.send_back(user, case_id, chosen, comment, ip)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except DomainError as exc:
        error, code = texts.action_message(exc, {}), http_status_for(exc)
        await uow.rollback()
        user = await reload_actor(users, actor_id)
        errors = {}
        if not chosen:
            errors["step"] = texts.action_message(InvalidInput(CHOOSE_STEPS), {})
        if not comment.strip():
            errors["comment"] = texts.action_message(InvalidInput(COMMENT_REQUIRED), {})
        context = {"error": error, "chosen": chosen, "comment": comment, "errors": errors, "code": code}
        return await _approval_page(request, user, case_id, cases, service, ip, **context)
    return redirect(request, f"{APPROVALS_PATH}?returned=1")
