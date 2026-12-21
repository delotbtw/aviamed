"""Page "Анализы": the registrar types a code with the values, picks one of the proposed athletes and confirms."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError

from app.composition import LabServiceDep
from app.core.deps import ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, NotFound
from app.core.rbac import roles_for
from app.examinations.schemas import LabCandidate, LabConfirmIn, LabMatchIn
from app.examinations.service import InvalidIndicators
from app.models.user import User
from app.web import messages
from app.web import schedule_messages as texts
from app.web.deps import require_page_roles
from app.web.forms import echo, form_payload, redirect, reload_actor, render
from app.web.nav import LAB_PATH, PAGE_ACTIONS
from app.web.patient_pages import form_indicator_errors, indicator_errors, read_indicators
from app.web.schedule_view import parse_id

router = APIRouter(include_in_schema=False)

_registrars = require_page_roles(*roles_for(PAGE_ACTIONS[LAB_PATH]))

CHOOSE_ATHLETE = "Выберите спортсмена"
NO_MATCH = "У выбранного спортсмена нет открытого шага с этим шифром, ничего не сохранено"


async def _page(
    request: Request,
    user: User,
    service: LabServiceDep,
    *,
    exam_type_id: int | None,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    candidates: list[LabCandidate] | None = None,
    saved: bool = False,
    code: int = status.HTTP_200_OK,
) -> Response:
    exam_types = await service.exam_types(user)
    first = exam_types[0] if exam_types else None
    context: dict[str, Any] = {
        "user": user,
        "exam_types": exam_types,
        "exam_type": next((t for t in exam_types if t.id == exam_type_id), first),
        "values": values or {},
        "errors": errors or {},
        "candidates": candidates,  # None: nothing was searched yet; empty: no athlete has this code
        "saved": saved,
    }
    return render(request, "cabinet/lab.html", "partials/lab_form.html", context, code)


@router.get(LAB_PATH)
async def lab_page(
    request: Request, service: LabServiceDep, user: Annotated[User, Depends(_registrars)], saved: bool = False
):
    exam_type_id = parse_id(request.query_params.get("exam_type_id"))
    return await _page(request, user, service, exam_type_id=exam_type_id, saved=saved)


async def _submit(
    request: Request,
    user: User,
    service: LabServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: str | None,
    *,
    confirm: bool,
) -> Response:
    payload = await form_payload(request)
    actor_id = user.id
    exam_type_id = parse_id(payload.get("exam_type_id"))
    data = {name: payload.get(name) for name in ("exam_type_id", "lab_code") if name in payload}
    data["indicators"] = read_indicators(payload)
    errors: dict[str, str] = {}
    candidates: list[LabCandidate] | None = None
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    try:
        if not confirm:
            candidates = await service.match(LabMatchIn.model_validate(data), user, ip)
            code = status.HTTP_200_OK
        elif (athlete_id := parse_id(payload.get("athlete_id"))) is None:
            errors[messages.GENERAL] = CHOOSE_ATHLETE
        else:
            await service.confirm(LabConfirmIn.model_validate({**data, "athlete_id": athlete_id}), user, ip)
            return redirect(request, f"{LAB_PATH}?saved=1")  # the saved values are not shown again
    except ValidationError as exc:
        fields = [f for t in await service.exam_types(user) if t.id == exam_type_id for f in t.fields]
        errors = form_indicator_errors(fields, data["indicators"]) | messages.validation_errors(exc)
    except InvalidIndicators as exc:
        fields = [f for t in await service.exam_types(user) if t.id == exam_type_id for f in t.fields]
        errors = indicator_errors(exc, fields)
    except NotFound as exc:
        errors, code = {messages.GENERAL: NO_MATCH}, http_status_for(exc)
    except DomainError as exc:
        errors, code = {messages.GENERAL: texts.action_message(exc, {})}, http_status_for(exc)
    if errors:  # the locks of a refused save are released, which expires the loaded actor
        await uow.rollback()
        user = await reload_actor(users, actor_id)
    return await _page(
        request,
        user,
        service,
        exam_type_id=exam_type_id,
        values=echo(payload),
        errors=errors,
        candidates=candidates,
        code=code,
    )


@router.post(f"{LAB_PATH}/match")
async def match(
    request: Request,
    service: LabServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_registrars)],
):
    return await _submit(request, user, service, users, uow, ip, confirm=False)


@router.post(f"{LAB_PATH}/confirm")
async def confirm(
    request: Request,
    service: LabServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_registrars)],
):
    return await _submit(request, user, service, users, uow, ip, confirm=True)
