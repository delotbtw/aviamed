from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.cases.schemas import CaseCard, CaseCreate, CaseRead
from app.composition import CaseServiceDep
from app.core.deps import ClientIp, require_action
from app.core.rbac import Action
from app.models.medical import MedicalCase
from app.models.user import User

router = APIRouter(prefix="/cases", tags=["cases"])

PathId = Annotated[int, Path(ge=1, le=2**31 - 1)]
CaseViewer = Annotated[User, Depends(require_action(Action.CASE_VIEW))]
CaseOpener = Annotated[User, Depends(require_action(Action.CASE_OPEN))]


@router.post("", response_model=CaseRead, status_code=status.HTTP_201_CREATED)
async def open_case(data: CaseCreate, service: CaseServiceDep, ip: ClientIp, actor: CaseOpener) -> MedicalCase:
    return await service.open_case(data.athlete_id, actor, ip)


@router.get("", response_model=list[CaseRead])
async def list_cases(
    service: CaseServiceDep,
    actor: CaseViewer,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> list[MedicalCase]:
    return await service.list_for(actor, limit=limit, offset=offset)


@router.get("/{case_id}", response_model=CaseCard)
async def case_card(case_id: PathId, service: CaseServiceDep, ip: ClientIp, actor: CaseViewer) -> CaseCard:
    return await service.card(actor, case_id, ip)


@router.post("/{case_id}/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_case(case_id: PathId, service: CaseServiceDep, ip: ClientIp, actor: CaseOpener) -> None:
    await service.cancel(case_id, actor, ip)
