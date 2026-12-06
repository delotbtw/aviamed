"""Pages "Спортсмены": the list and the athlete card; the registrar edits and approves, the admin reads."""

from datetime import date
from enum import Enum
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from app.cases.service import CASE_ALREADY_ACTIVE, PROGRAM_NOT_SET_UP
from app.composition import AthleteCardDep, AuditJournalDep, CaseServiceDep
from app.core.deps import ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, InvalidInput, NotFound
from app.core.rbac import Action, roles_for, scope_for
from app.models.enums import ApprovalStatus, TrainingStage
from app.models.user import User
from app.repositories.medical import CLOSED_CASE_STATUSES
from app.users.schemas import AthleteCard, AthleteCardUpdate, AthletesQuery
from app.web import messages
from app.web import schedule_messages as texts
from app.web.dates import normalize_dates, page_date, show_dates
from app.web.deps import SportRepoDep, require_page_roles
from app.web.forms import ItemId, echo, form_payload, redirect, reload_actor, render
from app.web.nav import ATHLETE_LIST_ROLES, ATHLETES_PATH, CASES_PATH
from app.web.schedule_view import parse_id, parse_offset

router = APIRouter(include_in_schema=False)

PAGE_SIZE = 50
CHOOSE_COACH = "Выберите тренера"
_OPEN_ROUTE = {
    CASE_ALREADY_ACTIVE: "Маршрут уже открыт",
    PROGRAM_NOT_SET_UP: "Программа обследования не настроена",
}
# `:int` keeps "/cabinet/athletes/new" out of the card routes.
CARD_PATH = f"{ATHLETES_PATH}/{{athlete_id:int}}"
_CONSENT_FIELDS = ("consent_paper_number", "consent_signed_at")

_viewers = require_page_roles(*ATHLETE_LIST_ROLES)
_editors = require_page_roles(*roles_for(Action.ATHLETE_CARD_EDIT))
_approvers = require_page_roles(*roles_for(Action.ATHLETE_APPROVE))
_route_openers = require_page_roles(*roles_for(Action.CASE_OPEN))


@router.get(ATHLETES_PATH)
async def athletes_page(request: Request, service: AthleteCardDep, user: Annotated[User, Depends(_viewers)]):
    search = request.query_params.get("search", "").strip()
    pending = bool(request.query_params.get("pending"))
    offset = parse_offset(request.query_params.get("offset"))
    context: dict[str, Any] = {
        "user": user,
        "can_edit": user.role in roles_for(Action.ATHLETE_CARD_EDIT),
        "values": {"search": search, "pending": "1" if pending else ""},
        "errors": {},
        "athletes": [],
        "prev_url": None,
        "next_url": None,
    }
    try:
        query = AthletesQuery(search=search or None, pending_only=pending, limit=PAGE_SIZE + 1, offset=offset)
    except ValidationError as exc:
        context["errors"] = messages.validation_errors(exc)
        return render(request, "cabinet/athletes.html", "cabinet/athletes.html", context, 422)
    found = await service.list_athletes(user, query)

    def page_url(at: int) -> str:
        params = {k: v for k, v in {**context["values"], "offset": at or ""}.items() if v}
        return f"{ATHLETES_PATH}?{urlencode(params)}" if params else ATHLETES_PATH

    context["athletes"] = found[:PAGE_SIZE]
    context["prev_url"] = page_url(max(offset - PAGE_SIZE, 0)) if offset else None
    context["next_url"] = page_url(offset + PAGE_SIZE) if len(found) > PAGE_SIZE else None
    return render(request, "cabinet/athletes.html", "cabinet/athletes.html", context)


def _card_values(card: AthleteCard) -> dict[str, str]:
    """The stored data as the edit form shows it."""
    values = {}
    for name in AthleteCardUpdate.model_fields:
        value = getattr(card, name)
        if isinstance(value, date):
            values[name] = page_date(value)
        elif value is not None:
            values[name] = str(value.value if isinstance(value, Enum) else value)
    return values


async def _card_page(
    request: Request,
    user: User,
    athlete_id: int,
    service: AthleteCardDep,
    sports: SportRepoDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    *,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    saved: bool = False,
    approved: bool = False,
    code: int = status.HTTP_200_OK,
) -> Response:
    try:
        athlete = await service.card(user, athlete_id)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    pending = athlete.approval_status is ApprovalStatus.PENDING
    can_approve = pending and user.role in roles_for(Action.ATHLETE_APPROVE)
    hints = await service.coach_hints(user, athlete_id) if can_approve else []
    coaches = await users.list_active_coaches() if can_approve else []
    case_list = await cases.list_for(user, athlete_id=athlete_id) if scope_for(Action.CASE_VIEW, user.role) else []
    context: dict[str, Any] = {
        "user": user,
        "athlete": athlete,
        "can_edit": user.role in roles_for(Action.ATHLETE_CARD_EDIT),
        "can_approve": can_approve,
        "can_print": user.role in roles_for(Action.APPLICATION_PRINT),
        "hints": hints,
        "coaches": [(c.id, f"{c.last_name} {c.first_name}") for c in coaches],
        "approve_values": {"coach_id": str(hints[0].coach_id)} if len(hints) == 1 else {},
        "sports": [(o.id, o.name) for o in await sports.list_all()],
        "stages": list(TrainingStage),
        "values": _card_values(athlete) if values is None else values,
        "errors": errors or {},
        "saved": saved,
        "approved": approved,
        "cases": case_list,
        "cases_path": CASES_PATH,
        "can_open_route": (
            athlete.approval_status is ApprovalStatus.APPROVED
            and user.role in roles_for(Action.CASE_OPEN)
            and all(case.status in CLOSED_CASE_STATUSES for case in case_list)
        ),
    }
    return render(request, "cabinet/athlete_card.html", "partials/athlete_card.html", context, code)


@router.get(CARD_PATH)
async def athlete_card(
    request: Request,
    athlete_id: ItemId,
    service: AthleteCardDep,
    sports: SportRepoDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    journal: AuditJournalDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_viewers)],
    saved: bool = False,
    approved: bool = False,
):
    page = await _card_page(
        request, user, athlete_id, service, sports, users, cases, saved=saved, approved=approved
    )  # a foreign or missing athlete ends here with 404: only a shown card is logged
    await journal.record_view(
        user_id=user.id, action="athlete_card_view", entity_type="user", entity_id=athlete_id, ip=ip
    )
    return page


@router.post(f"{CARD_PATH}/open-route")
async def open_route(
    request: Request,
    athlete_id: ItemId,
    service: AthleteCardDep,
    sports: SportRepoDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_route_openers)],
):
    actor_id = user.id
    try:
        case = await cases.open_case(athlete_id, user, ip)
    except DomainError as exc:
        code = http_status_for(exc)
        errors = {messages.GENERAL: texts.action_message(exc, _OPEN_ROUTE)}
        await uow.rollback()
        user = await reload_actor(users, actor_id)
        return await _card_page(
            request, user, athlete_id, service, sports, users, cases, errors=errors, code=code
        )  # an unknown athlete is a 404 here
    return redirect(request, f"{CASES_PATH}/{case.id}")


@router.post(CARD_PATH)
async def update_athlete(
    request: Request,
    athlete_id: ItemId,
    service: AthleteCardDep,
    sports: SportRepoDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_editors)],
):
    typed = await form_payload(request)
    sent = set(await request.form()) & set(AthleteCardUpdate.model_fields)
    payload, date_errors = normalize_dates(typed)
    if set(date_errors) & set(_CONSENT_FIELDS):  # the pair is checked once both values can be read
        sent -= set(_CONSENT_FIELDS)
    # A field that is sent empty is cleared; one that is not in the form stays as it is.
    changes = {name: payload.get(name) for name in sent if name not in date_errors}
    actor_id = user.id
    errors: dict[str, str] = {}
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    try:
        data = AthleteCardUpdate.model_validate(changes)
        if not date_errors:
            await service.update_card(user, athlete_id, data, ip)
    except ValidationError as exc:
        errors = messages.validation_errors(exc)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except DomainError as exc:
        code = http_status_for(exc)
        errors = {messages.GENERAL: texts.action_message(exc, {})}
        user = await reload_actor(users, actor_id)
    else:
        if not date_errors:
            return redirect(request, f"{ATHLETES_PATH}/{athlete_id}?saved=1")
    values = show_dates(echo(typed))
    errors = {**errors, **date_errors}
    return await _card_page(
        request, user, athlete_id, service, sports, users, cases, values=values, errors=errors, code=code
    )


@router.post(f"{CARD_PATH}/approve")
async def approve_athlete(
    request: Request,
    athlete_id: ItemId,
    service: AthleteCardDep,
    sports: SportRepoDep,
    users: UserRepoDep,
    cases: CaseServiceDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_approvers)],
):
    coach_id = parse_id((await form_payload(request)).get("coach_id"))
    actor_id = user.id
    errors = {"coach_id": CHOOSE_COACH}
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    if coach_id is not None:
        try:
            await service.approve(user, athlete_id, coach_id, ip)
        except NotFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND) from None
        except DomainError as exc:
            code = http_status_for(exc)
            field = "coach_id" if isinstance(exc, InvalidInput) else messages.GENERAL
            errors = {field: texts.action_message(exc, {})}
            user = await reload_actor(users, actor_id)
        else:
            return redirect(request, f"{ATHLETES_PATH}/{athlete_id}?approved=1")
    return await _card_page(request, user, athlete_id, service, sports, users, cases, errors=errors, code=code)
