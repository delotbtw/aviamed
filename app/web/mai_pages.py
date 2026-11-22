"""Sign-in through the university account; the demo provider's page stands in for the university's one."""

from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import RedirectResponse
from starlette.exceptions import HTTPException

from app.composition import MaiServiceDep
from app.core.config import Settings
from app.core.deps import ClientIp, SettingsDep, UserAgent
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, NotFound, RateLimited
from app.core.templating import templates
from app.core.web import DEFAULT_NEXT, set_auth_cookies
from app.mai.provider import MaiUnavailable
from app.mai.service import MaiService
from app.web import messages
from app.web.deps import require_same_origin
from app.web.forms import form_payload, login_context, redirect, render

STATE_COOKIE = "mai_state"
STATE_COOKIE_PATH = "/mai"
STATE_TTL_S = 600
CHOOSE_STUDENT = "Выберите студента"


def _require_enabled(settings: SettingsDep) -> None:
    if settings.mai_login == "off":
        raise HTTPException(status.HTTP_404_NOT_FOUND)


router = APIRouter(prefix="/mai", include_in_schema=False, dependencies=[Depends(_require_enabled)])


def _failed(request: Request, settings: Settings, exc: DomainError) -> Response:
    """Back to the sign-in page with the reason."""
    context = login_context(settings, error=messages.domain_message(exc))
    return templates.TemplateResponse(request, "login.html", context, status_code=http_status_for(exc))


def _demo_page(
    request: Request, mai: MaiService, state: str, errors: dict[str, str] | None = None, code: int = 200
) -> Response:
    context: dict[str, Any] = {"user": None, "students": mai.demo_students(), "state": state, "errors": errors or {}}
    return render(request, "mai_demo.html", "mai_demo.html", context, code)


@router.get("/login")
async def mai_login(mai: MaiServiceDep, settings: SettingsDep):
    state, url = mai.start()
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_TTL_S,
        path=STATE_COOKIE_PATH,
        httponly=True,
        secure=not settings.debug,
        samesite="lax",
    )
    return response


@router.get("/demo")
async def demo_page(request: Request, mai: MaiServiceDep, state: str = ""):
    return _demo_page(request, mai, state)


@router.post("/demo", dependencies=[Depends(require_same_origin)])
async def demo_submit(request: Request, mai: MaiServiceDep, settings: SettingsDep, ip: ClientIp):
    payload = await form_payload(request)
    state = payload.get("state", "")
    try:
        code = await mai.issue_demo_code(payload.get("subject", ""), ip)
    except RateLimited as exc:
        errors = {messages.GENERAL: messages.rate_limit_message(exc)}
        response = _demo_page(request, mai, state, errors, status.HTTP_429_TOO_MANY_REQUESTS)
        response.headers["Retry-After"] = str(exc.retry_after)
        return response
    except MaiUnavailable as exc:
        return _failed(request, settings, exc)
    except NotFound:
        return _demo_page(request, mai, state, {"subject": CHOOSE_STUDENT}, status.HTTP_422_UNPROCESSABLE_CONTENT)
    return redirect(request, "/mai/callback?" + urlencode({"code": code, "state": state}))


@router.get("/callback")
async def callback(
    request: Request,
    mai: MaiServiceDep,
    settings: SettingsDep,
    user_agent: UserAgent,
    ip: ClientIp,
    code: str | None = None,
    state: str | None = None,
):
    cookie_state = request.cookies.get(STATE_COOKIE)
    try:
        result = await mai.callback(code, state, cookie_state, user_agent=user_agent, ip=ip)
    except DomainError as exc:
        response = _failed(request, settings, exc)
    else:
        if result.tokens is not None:
            response = redirect(request, DEFAULT_NEXT)
            set_auth_cookies(response, result.tokens, settings)
        else:
            response = redirect(request, "/register?" + urlencode({"ticket": result.ticket}))
    response.delete_cookie(
        STATE_COOKIE, path=STATE_COOKIE_PATH, httponly=True, secure=not settings.debug, samesite="lax"
    )
    return response
