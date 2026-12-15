"""The athlete's route with booking by examination and time, and the case card."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from app.cases.service import CASE_NOT_CANCELLABLE
from app.composition import BookingServiceDep, CaseServiceDep, ConclusionServiceDep, ScheduleQueriesDep
from app.core.deps import CalendarDep, ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, InvalidInput, NotFound
from app.core.rbac import Action, roles_for, scope_for
from app.models.enums import CaseStatus, ExamResult, ExamStatus, StressProtocol
from app.models.user import User
from app.schedule import exceptions as codes
from app.schedule.schemas import StepAppointmentCreate, TimesQuery
from app.services.status import CASE_TRANSITIONS
from app.web import schedule_messages as texts
from app.web.admission_pages import DECISION_LABELS
from app.web.dates import local_time, page_date
from app.web.deps import ApprovalPendingDep, is_htmx, require_page_roles
from app.web.documents import document_links
from app.web.forms import ItemId, form_payload, redirect, reload_actor, render
from app.web.nav import CASES_PATH, PAGE_ACTIONS, ROUTE_PATH
from app.web.schedule_view import read_day

router = APIRouter(include_in_schema=False)

_athletes = require_page_roles(*roles_for(PAGE_ACTIONS[ROUTE_PATH]))
_viewers = require_page_roles(*roles_for(Action.CASE_VIEW))
_managers = require_page_roles(*roles_for(Action.CASE_OPEN))

TIMES_LIMIT = 200  # start times per answer (the API maximum)

STEP_LABELS = {
    ExamStatus.PENDING: "не пройдено",
    ExamStatus.DONE: "пройдено",
    ExamStatus.ADDITIONAL: "требует дополнительного обследования",
}
CASE_LABELS = {
    CaseStatus.REGISTERED: "Открыт",
    CaseStatus.IN_PROGRESS: "Идёт обследование",
    CaseStatus.AWAITING_APPROVAL: "Ожидает утверждения",
    CaseStatus.AWAITING_CONCLUSION: "Ожидает заключения",
    CaseStatus.COMPLETED: "Завершён",
    CaseStatus.CANCELLED: "Отменён",
    CaseStatus.EXPIRED: "Просрочен",
}
RESULT_LABELS = {
    ExamResult.NORMAL: "Норма",
    ExamResult.DEVIATION: "Есть отклонения",
    ExamResult.CONTRAINDICATION: "Есть противопоказания",
}
PROTOCOL_LABELS = {
    StressProtocol.ERGOMETRY_GAS: "Эргометрия с газоанализом",
    StressProtocol.PWC170_ECG: "PWC170 с контролем ЭКГ",
    StressProtocol.PWC170: "PWC170",
    StressProtocol.ECG_RUN_2MIN: "ЭКГ с нагрузкой: бег на месте 2 минуты",
    StressProtocol.ECG_SQUATS_20: "ЭКГ с нагрузкой: 20 приседаний за 30 секунд",
    StressProtocol.LETUNOV: "Проба Летунова",
}

CHOOSE_TIME = "Выберите время из списка"
_BOOKING = {
    **texts.BOOKING,
    codes.NO_FREE_TIME: "Это время уже занято, выберите другое",
    codes.STEP_NOT_OPEN: "На это исследование сейчас записаться нельзя",
    codes.STEP_ALREADY_BOOKED: "Вы уже записаны на это исследование",
    codes.ATHLETE_OVERLAP: "У вас уже есть запись на это время",
}


_CANCEL = {CASE_NOT_CANCELLABLE: "Отменить дело в этом статусе нельзя"}


async def _times(
    queries: ScheduleQueriesDep,
    calendar: CalendarDep,
    athlete_id: int,
    exam_type_id: int,
    date_from: date | None = None,
) -> dict[str, Any]:
    """Free times of one step by day. A full answer ends before its last day, which the next one starts with."""
    try:
        query = TimesQuery(exam_type_id=exam_type_id, date_from=date_from, limit=TIMES_LIMIT)
        found = await queries.free_times(query, athlete_id)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except InvalidInput:  # a first day beyond the booking horizon
        found = []
    days: dict[date, list[dict[str, str]]] = {}
    for item in found:
        option = {"value": item.start_at.isoformat(), "label": local_time(item.start_at)}
        days.setdefault(calendar.day_of(item.start_at), []).append(option)
    more_url = None
    if len(found) == TIMES_LIMIT and len(days) > 1:
        last, _ = days.popitem()
        more_url = f"{ROUTE_PATH}/{exam_type_id}/times?from={page_date(last)}"
    return {
        "times_step": exam_type_id,
        "days": [{"day": page_date(day), "times": options} for day, options in days.items()],
        "more_url": more_url,
    }


def _route_context(user: User, approval_pending: bool, **extra: Any) -> dict[str, Any]:
    return {
        "user": user,
        "route": None,
        "approval_pending": approval_pending,
        "booked": False,
        "times_step": None,
        "days": [],
        "more_url": None,
        "error": None,
        "conclusion": None,
        "documents": [],
        "decision_labels": DECISION_LABELS,
        **extra,
    }


@router.get(ROUTE_PATH)
async def route_page(
    request: Request,
    cases: CaseServiceDep,
    conclusions: ConclusionServiceDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_athletes)],
    approval_pending: ApprovalPendingDep,
    booked: bool = False,
):
    route = await cases.route(user, ip)
    context = _route_context(user, approval_pending, booked=booked, route=route)
    if route is not None:
        context["conclusion"] = await conclusions.get(user, route.case_id)
        context["documents"] = document_links(user, route.case_id, route.status, route.certificate_status)
    return render(request, "cabinet/route.html", "cabinet/route.html", context)


@router.get(f"{ROUTE_PATH}/{{exam_type_id}}/times")
async def step_times(
    request: Request,
    exam_type_id: ItemId,
    cases: CaseServiceDep,
    queries: ScheduleQueriesDep,
    calendar: CalendarDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_athletes)],
    approval_pending: ApprovalPendingDep,
):
    date_from, _ = read_day(request.query_params.get("from", ""))
    context = _route_context(
        user, approval_pending, **await _times(queries, calendar, user.id, exam_type_id, date_from)
    )
    if not is_htmx(request):
        context["route"] = await cases.route(user, ip)
    return render(request, "cabinet/route.html", "partials/route_times.html", context)


@router.post(f"{ROUTE_PATH}/{{exam_type_id}}/book")
async def book_step(
    request: Request,
    exam_type_id: ItemId,
    service: BookingServiceDep,
    cases: CaseServiceDep,
    queries: ScheduleQueriesDep,
    calendar: CalendarDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_athletes)],
    approval_pending: ApprovalPendingDep,
):
    payload = await form_payload(request)
    actor_id = user.id
    error, code = CHOOSE_TIME, 422
    try:
        data = StepAppointmentCreate(exam_type_id=exam_type_id, start_at=payload.get("start_at"))
        await service.book_step(data.exam_type_id, data.start_at, None, user, ip)
    except ValidationError:
        pass
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except DomainError as exc:
        error, code = texts.action_message(exc, _BOOKING), http_status_for(exc)
        await uow.rollback()
        user = await reload_actor(users, actor_id)
    else:
        return redirect(request, f"{ROUTE_PATH}?booked=1")
    times = await _times(queries, calendar, actor_id, exam_type_id)
    context = _route_context(user, approval_pending, error=error, **times)
    if not is_htmx(request):
        context["route"] = await cases.route(user, ip)
    return render(request, "cabinet/route.html", "partials/route_times.html", context, code)


# --------------------------------------------------------------------------- the case card


async def _card_page(
    request: Request,
    user: User,
    case_id: int,
    cases: CaseServiceDep,
    ip: str | None,
    *,
    cancelled: bool = False,
    error: str | None = None,
    code: int = status.HTTP_200_OK,
) -> Response:
    try:
        card = await cases.card(user, case_id, ip)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    context = {
        "user": user,
        "card": card,
        "can_cancel": (
            scope_for(Action.CASE_OPEN, user.role) is not None
            and (card.status, CaseStatus.CANCELLED) in CASE_TRANSITIONS
        ),
        "cancelled": cancelled,
        "error": error,
        "documents": document_links(user, card.id, card.status, card.certificate_status),
    }
    return render(request, "cabinet/case.html", "partials/case_card.html", context, code)


@router.get(f"{CASES_PATH}/{{case_id}}")
async def case_page(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_viewers)],
    cancelled: bool = False,
):
    return await _card_page(request, user, case_id, cases, ip, cancelled=cancelled)


@router.post(f"{CASES_PATH}/{{case_id}}/cancel")
async def cancel_case(
    request: Request,
    case_id: ItemId,
    cases: CaseServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_managers)],
):
    actor_id = user.id
    try:
        await cases.cancel(case_id, user, ip)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except DomainError as exc:
        error, code = texts.action_message(exc, _CANCEL), http_status_for(exc)
        await uow.rollback()
        user = await reload_actor(users, actor_id)
        return await _card_page(request, user, case_id, cases, ip, error=error, code=code)
    return redirect(request, f"{CASES_PATH}/{case_id}?cancelled=1")
