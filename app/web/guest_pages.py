"""The role buttons of the landing page: a view-only visit without a password."""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, status
from fastapi.responses import RedirectResponse
from starlette.exceptions import HTTPException

from app.auth.guest import GUEST_TTL
from app.composition import GuestSignInDep
from app.core.deps import ClientIp, SettingsDep
from app.core.rbac import Role
from app.core.web import DEFAULT_NEXT, set_view_cookie
from app.web.deps import require_same_origin
from app.web.nav import PATIENTS_PATH


def _require_enabled(settings: SettingsDep) -> None:
    if settings.guest_view == "off":
        raise HTTPException(status.HTTP_404_NOT_FOUND)


router = APIRouter(include_in_schema=False)


@router.post("/guest", dependencies=[Depends(_require_enabled), Depends(require_same_origin)])
async def guest_sign_in(guest: GuestSignInDep, settings: SettingsDep, ip: ClientIp, role: Annotated[str, Form()] = ""):
    token = await guest.sign_in(role, ip)
    start = PATIENTS_PATH if role == Role.DOCTOR.value else DEFAULT_NEXT  # the day's visits, not the free slots
    response = RedirectResponse(start, status_code=status.HTTP_303_SEE_OTHER)
    set_view_cookie(response, token, int(GUEST_TTL.total_seconds()), settings)
    return response
