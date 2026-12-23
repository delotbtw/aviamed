"""Public pages: self-registration and the consent text; the printable application of a signed-in person."""

from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from app.composition import (
    AthleteCardDep,
    AthleteSelfRegistrationDep,
    AuthServiceDep,
    MaiServiceDep,
    RegisterLimiterDep,
)
from app.core.deps import ClientIp, ClockDep, SettingsDep, UserAgent
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, NotFound, RateLimited
from app.core.rbac import Action, Role, roles_for
from app.core.templating import templates
from app.core.web import DEFAULT_NEXT, set_auth_cookies
from app.mai.provider import MaiUnavailable
from app.mai.service import InvalidMaiTicket, MaiService
from app.models.user import User
from app.users.external import ExternalProfile
from app.users.registration import CONSENT_REQUIRED, CONSENT_TEXT_VERSION, REPRESENTATIVE_REQUIRED
from app.users.schemas import AthleteExternalRegistration, AthleteSelfRegistration
from app.web import messages
from app.web.dates import normalize_dates, page_date, show_dates
from app.web.deps import (
    ROLE_LABELS,
    OptionalPageUser,
    SportRepoDep,
    is_view_only,
    require_page_roles,
    require_same_origin,
)
from app.web.forms import echo, form_payload, redirect, render
from app.web.nav import APPLICATION_PATH
from app.web.schedule_view import parse_id

router = APIRouter(include_in_schema=False)

REGISTER_PATH = "/register"

_printers = require_page_roles(*roles_for(Action.APPLICATION_PRINT))
_ERROR_FIELDS = {
    CONSENT_REQUIRED: "consent",
    REPRESENTATIVE_REQUIRED: "representative_name",
    "Unknown sport_id": "sport_id",
}


async def _form(
    request: Request,
    sports: SportRepoDep,
    *,
    mai_enabled: bool,
    ticket: str = "",
    external: ExternalProfile | None = None,
    values: dict[str, str] | None = None,
    errors: dict[str, str] | None = None,
    code: int = status.HTTP_200_OK,
) -> Response:
    context: dict[str, Any] = {
        "user": None,
        "sports": [(o.id, o.name) for o in await sports.list_all()],
        "ticket": ticket if external else "",
        "external": external,
        "values": values or {},
        "errors": errors or {},
        "mai_enabled": mai_enabled,
        "consent_text_version": CONSENT_TEXT_VERSION,
    }
    return render(request, "register.html", "partials/register_form.html", context, code)


async def _read_ticket(mai: MaiService, ticket: str) -> tuple[ExternalProfile | None, dict[str, str], int]:
    """The profile behind the ticket, or the errors and the status of the page that says why there is none."""
    try:
        profile = await mai.read_ticket(ticket)
    except MaiUnavailable as exc:
        return None, {messages.GENERAL: messages.domain_message(exc)}, http_status_for(exc)
    except NotFound:  # the sign-in is switched off
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    if profile is None:
        error = InvalidMaiTicket()
        return None, {messages.GENERAL: messages.domain_message(error)}, http_status_for(error)
    return profile, {}, status.HTTP_200_OK


@router.get(REGISTER_PATH)
async def register_page(
    request: Request,
    mai: MaiServiceDep,
    sports: SportRepoDep,
    settings: SettingsDep,
    user: OptionalPageUser,
    ticket: str = "",
):
    if user is not None and not ticket and not is_view_only(request):
        return redirect(request, DEFAULT_NEXT)
    external, errors, code = await _read_ticket(mai, ticket) if ticket else (None, {}, status.HTTP_200_OK)
    mai_enabled = settings.mai_login != "off"
    return await _form(
        request, sports, mai_enabled=mai_enabled, ticket=ticket, external=external, errors=errors, code=code
    )


@router.post(REGISTER_PATH, dependencies=[Depends(require_same_origin)])
async def register_submit(
    request: Request,
    service: AthleteSelfRegistrationDep,
    mai: MaiServiceDep,
    auth: AuthServiceDep,
    limiter: RegisterLimiterDep,
    sports: SportRepoDep,
    settings: SettingsDep,
    user_agent: UserAgent,
    ip: ClientIp,
):
    typed = await form_payload(request)
    ticket = typed.pop("ticket", "")
    mai_enabled = settings.mai_login != "off"
    values = show_dates(echo(typed))

    external: ExternalProfile | None = None
    errors: dict[str, str] = {}
    code = status.HTTP_200_OK
    if ticket:
        external, errors, code = await _read_ticket(mai, ticket)
    try:
        await limiter.check(ip)
    except RateLimited as exc:
        response = await _form(
            request,
            sports,
            mai_enabled=mai_enabled,
            ticket=ticket,
            external=external,
            values=values,
            errors={messages.GENERAL: messages.rate_limit_message(exc)},
            code=status.HTTP_429_TOO_MANY_REQUESTS,
        )
        response.headers["Retry-After"] = str(exc.retry_after)
        return response
    if errors:
        return await _form(request, sports, mai_enabled=mai_enabled, values=values, errors=errors, code=code)

    model = AthleteExternalRegistration if external else AthleteSelfRegistration
    payload, date_errors = normalize_dates(typed)
    if external:  # personal and study data come from the ticket, whatever the form says
        payload = {k: v for k, v in payload.items() if k in model.model_fields}
        date_errors = {}
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    account: User | None = None
    try:
        data = model.model_validate(payload)
        if not date_errors:
            if external:
                async with mai.consume_ticket(ticket) as profile:
                    account = await service.register(data, external=profile, ip=ip)
            else:
                account = await service.register(data, ip=ip)
    except ValidationError as exc:
        errors = messages.validation_errors(exc)
        if messages.GENERAL in errors:  # the only check of the whole model is the password policy
            errors["password"] = errors.pop(messages.GENERAL)
        # the model reports these only after every field is valid: show them together with the rest
        if external is None and "password" not in errors:
            if problem := messages.password_problem(typed.get("password", ""), typed.get("email", "")):
                errors["password"] = problem
        if typed.get("consent") != "on":
            errors.setdefault("consent", messages.domain_message(DomainError(CONSENT_REQUIRED)))
    except DomainError as exc:
        code = http_status_for(exc)
        errors = {_ERROR_FIELDS.get(str(exc), messages.GENERAL): messages.domain_message(exc)}
        if isinstance(exc, InvalidMaiTicket):
            external = None

    if account is not None:
        try:
            if isinstance(data, AthleteSelfRegistration):
                pair = await auth.login(data.email, data.password, user_agent, ip)
            else:
                pair = await auth.login_external(account, user_agent, ip)
        except DomainError:  # the account exists already: only the automatic sign-in did not happen
            return redirect(request, "/login?" + urlencode({"registered": 1}))
        response = redirect(request, DEFAULT_NEXT)
        set_auth_cookies(response, pair, settings)
        return response

    return await _form(
        request,
        sports,
        mai_enabled=mai_enabled,
        ticket=ticket,
        external=external,
        values=values,
        errors={**errors, **date_errors},
        code=code,
    )


@router.get("/consent")
async def consent_page(request: Request, user: OptionalPageUser):
    context = {"user": user, "role_labels": ROLE_LABELS, "consent_text_version": CONSENT_TEXT_VERSION}
    return templates.TemplateResponse(request, "consent.html", context)


@router.get(APPLICATION_PATH)
async def print_application(
    request: Request,
    service: AthleteCardDep,
    clock: ClockDep,
    user: Annotated[User, Depends(_printers)],
    athlete_id: str | None = None,
):
    if athlete_id is None:
        target = user.id if user.role is Role.ATHLETE else None
    else:
        target = parse_id(athlete_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        athlete = await service.application(user, target)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    context = {"user": user, "athlete": athlete, "today": page_date(clock.now().date())}
    return render(request, "print/application.html", "print/application.html", context)
