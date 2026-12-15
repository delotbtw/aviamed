"""Page "Моя группа": a coach's own list of athletes, one row at a time or from a spreadsheet."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from app.composition import RosterServiceDep, TeamSheetDep
from app.core.deps import ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, InvalidInput
from app.core.rbac import Action, roles_for
from app.models.user import User
from app.roster.schemas import RosterRowCreate
from app.roster.xlsx import MAX_FILE_BYTES
from app.web import messages
from app.web import schedule_messages as texts
from app.web.dates import normalize_dates, show_dates
from app.web.deps import require_page_roles
from app.web.forms import echo, form_payload, redirect, reload_actor, render
from app.web.nav import TEAM_PATH

router = APIRouter(include_in_schema=False)

CHOOSE_FILE = "Выберите файл .xlsx"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_coaches = require_page_roles(*roles_for(Action.ROSTER_MANAGE))


async def _team_page(
    request: Request,
    sheet: TeamSheetDep,
    user: User,
    *,
    code: int = status.HTTP_200_OK,
    **extra: Any,
) -> Response:
    context: dict[str, Any] = {
        "user": user,
        "rows": await sheet.rows(user),
        "values": {},
        "errors": {},
        "added": False,
        "report": None,
        **extra,
    }
    return render(request, "cabinet/team.html", "partials/team_panel.html", context, code)


@router.get(TEAM_PATH)
async def team_page(
    request: Request, sheet: TeamSheetDep, user: Annotated[User, Depends(_coaches)], added: bool = False
):
    return await _team_page(request, sheet, user, added=added)


@router.post(TEAM_PATH)
async def add_member(
    request: Request,
    service: RosterServiceDep,
    sheet: TeamSheetDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_coaches)],
):
    typed = await form_payload(request)
    payload, date_errors = normalize_dates(typed)
    payload = {k: v for k, v in payload.items() if k in RosterRowCreate.model_fields}
    actor_id = user.id
    errors: dict[str, str] = {}
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    try:
        data = RosterRowCreate.model_validate(payload)
        if not date_errors:
            await service.add_row(data, user, ip)
    except ValidationError as exc:
        errors = messages.validation_errors(exc)
    except DomainError as exc:
        code = http_status_for(exc)
        errors = {messages.GENERAL: texts.action_message(exc, {})}
        await uow.rollback()  # the page below must not show what was never saved
        user = await reload_actor(users, actor_id)
    else:
        if not date_errors:
            return redirect(request, f"{TEAM_PATH}?added=1")
    values, errors = show_dates(echo(typed)), {**errors, **date_errors}
    return await _team_page(request, sheet, user, values=values, errors=errors, code=code)


@router.get(f"{TEAM_PATH}/template.xlsx", dependencies=[Depends(_coaches)])
async def team_template(service: RosterServiceDep):
    headers = {"Content-Disposition": 'attachment; filename="team.xlsx"'}
    return Response(service.template(), media_type=XLSX_TYPE, headers=headers)


@router.post(f"{TEAM_PATH}/import")
async def import_team(
    request: Request,
    service: RosterServiceDep,
    sheet: TeamSheetDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_coaches)],
):
    upload = (await request.form()).get("file")
    if not isinstance(upload, UploadFile) or not upload.filename:
        return await _team_page(request, sheet, user, errors={"file": CHOOSE_FILE}, code=422)
    content = await upload.read(MAX_FILE_BYTES + 1)  # one byte more is enough to tell that the file is too big
    actor_id = user.id
    try:
        report = await service.import_file(upload.filename, content, user, ip)
    except DomainError as exc:
        # The reader of the file words its refusals for the coach already.
        text = str(exc) if isinstance(exc, InvalidInput) else texts.action_message(exc, {})
        await uow.rollback()  # rows added before the failure are not saved and must not be listed
        user = await reload_actor(users, actor_id)
        return await _team_page(request, sheet, user, errors={"file": text}, code=http_status_for(exc))
    return await _team_page(request, sheet, user, report=report)
