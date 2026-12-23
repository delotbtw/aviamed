"""Page-level dependencies: cookie authentication with redirects, role gates, HTML responses."""

from collections.abc import Callable
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.access_tokens import build_access_tokens
from app.core.config import get_settings
from app.core.db import get_database
from app.core.deps import AccessTokensDep, SessionDep, SettingsDep, UserRepoDep, get_current_user
from app.core.exceptions import AuthenticationFailed, PermissionDenied
from app.core.rbac import Role
from app.core.templating import templates
from app.models.enums import ApprovalStatus
from app.models.user import User
from app.repositories.reference import SpecialtyRepository, SportRepository
from app.repositories.user import AthleteProfileRepository, UserRepository

ROLE_LABELS = {
    Role.ADMIN: "Администратор",
    Role.REGISTRAR: "Регистратура",
    Role.DOCTOR: "Врач",
    Role.SPORTS_DOCTOR: "Спортивный врач",
    Role.DIRECTOR: "Директор",
    Role.COACH: "Тренер",
    Role.ATHLETE: "Спортсмен",
}


class PageResponse(Exception):
    """Raised by page dependencies to short-circuit the request with a ready response."""

    def __init__(self, response: Response) -> None:
        self.response = response


def is_htmx(request: Request) -> bool:
    """An HTMX request for a fragment (restoring a page from history carries HX-Request too, and wants the page)."""
    return request.headers.get("hx-request") == "true" and request.headers.get("hx-history-restore-request") != "true"


def session_url(request: Request) -> str:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return "/auth/session?" + urlencode({"next": target}, safe="/")


def forbidden_response(request: Request, user: User) -> Response:
    if is_htmx(request):  # a whole page must never land inside a form: send the browser to the cabinet instead
        return Response(status_code=status.HTTP_403_FORBIDDEN, headers={"HX-Redirect": "/cabinet"})
    return templates.TemplateResponse(request, "errors/forbidden.html", {"user": user}, status_code=403)


def is_view_only(request: Request) -> bool:
    """Set by `get_current_user` for a signed-in visitor who may only read."""
    return getattr(request.state, "view_only", False)


async def get_optional_page_user(
    request: Request, users: UserRepoDep, access_tokens: AccessTokensDep, settings: SettingsDep
) -> User | None:
    try:
        return await get_current_user(request, users, access_tokens, None, settings)
    except AuthenticationFailed:
        return None


OptionalPageUser = Annotated[User | None, Depends(get_optional_page_user)]


async def load_page_user(request: Request) -> User | None:
    """The page user for an exception handler, where FastAPI does not resolve dependencies."""
    if not request.cookies.get("access_token"):
        return None
    database = request.app.dependency_overrides.get(get_database, get_database)()
    async with database.sessions() as session:
        settings = get_settings()
        try:
            return await get_optional_page_user(
                request, UserRepository(session), build_access_tokens(settings), settings
            )
        except PermissionDenied:
            return None


async def get_page_user(request: Request, user: OptionalPageUser) -> User:
    """Authenticated page user; otherwise redirect through /auth/session (HX-Redirect for HTMX)."""
    if user is not None:
        return user
    if is_htmx(request):
        raise PageResponse(
            Response(status_code=status.HTTP_401_UNAUTHORIZED, headers={"HX-Redirect": session_url(request)})
        )
    raise PageResponse(RedirectResponse(session_url(request), status_code=status.HTTP_303_SEE_OTHER))


PageUser = Annotated[User, Depends(get_page_user)]


def require_page_roles(*roles: Role) -> Callable[..., User]:
    allowed = frozenset(roles)

    async def checker(request: Request, user: PageUser) -> User:
        if user.role not in allowed:
            raise PageResponse(forbidden_response(request, user))
        return user

    return checker


async def require_same_origin(request: Request) -> None:
    """The Origin check of signed-in forms, for public ones: they have no auth cookie that would trigger it."""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname != request.url.hostname:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-origin request rejected")


async def get_approval_pending(user: PageUser, session: SessionDep) -> bool:
    """An athlete still waiting for the registry: the page says that booking is not open yet."""
    if user.role is not Role.ATHLETE:
        return False
    profile = await AthleteProfileRepository(session).get(user.id)
    return profile is not None and profile.approval_status is ApprovalStatus.PENDING


ApprovalPendingDep = Annotated[bool, Depends(get_approval_pending)]


def get_sport_repo(session: SessionDep) -> SportRepository:
    return SportRepository(session)


def get_specialty_repo(session: SessionDep) -> SpecialtyRepository:
    return SpecialtyRepository(session)


SportRepoDep = Annotated[SportRepository, Depends(get_sport_repo)]
SpecialtyRepoDep = Annotated[SpecialtyRepository, Depends(get_specialty_repo)]
