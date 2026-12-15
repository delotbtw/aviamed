from fastapi import APIRouter, Depends, Response

from app.composition import DocumentServiceDep
from app.core.deps import ClientIp, require_action
from app.core.rbac import Action
from app.documents.schemas import PdfFile
from app.schedule.schemas import Id

router = APIRouter(prefix="/documents", tags=["documents"])


def pdf_response(pdf: PdfFile) -> Response:
    headers = {"Content-Disposition": f'inline; filename="{pdf.filename}"', "Cache-Control": "no-store"}
    return Response(pdf.content, media_type="application/pdf", headers=headers)


@router.get("/team-sheet.pdf")
async def team_sheet(service: DocumentServiceDep, ip: ClientIp, actor=Depends(require_action(Action.TEAM_SHEET))):
    return pdf_response(await service.team_pdf(actor, ip))


@router.get("/{case_id}/certificate.pdf")
async def certificate(
    case_id: Id, service: DocumentServiceDep, ip: ClientIp, actor=Depends(require_action(Action.CERTIFICATE_PDF))
):
    return pdf_response(await service.certificate_pdf(actor, case_id, ip))
