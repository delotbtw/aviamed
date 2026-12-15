from fastapi import APIRouter, Depends, status

from app.composition import ConclusionServiceDep, DocumentServiceDep
from app.conclusions.schemas import ClearanceStatus, ConclusionCreate, ConclusionRead
from app.core.deps import ClientIp, require_action
from app.core.rbac import Action
from app.documents.router import pdf_response
from app.schedule.schemas import Id

router = APIRouter(prefix="/conclusions", tags=["conclusions"])


@router.post("", response_model=ConclusionRead, status_code=status.HTTP_201_CREATED)
async def issue(
    data: ConclusionCreate,
    service: ConclusionServiceDep,
    ip: ClientIp,
    actor=Depends(require_action(Action.CONCLUSION_ISSUE)),
):
    return await service.issue(data, actor, ip)


@router.get("/{case_id}/status", response_model=ClearanceStatus)
async def clearance_status(
    case_id: Id, service: ConclusionServiceDep, actor=Depends(require_action(Action.CLEARANCE_STATUS_VIEW))
):
    return await service.clearance_status(case_id, actor)


@router.get("/{case_id}/pdf")
async def download_pdf(
    case_id: Id,
    service: DocumentServiceDep,
    ip: ClientIp,
    actor=Depends(require_action(Action.CONCLUSION_PDF)),
):
    return pdf_response(await service.conclusion_pdf(actor, case_id, ip))
