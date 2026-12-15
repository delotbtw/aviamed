"""Which printed forms of a case the viewer may download, for the pages that link to them."""

from app.core.rbac import Action, scope_for
from app.models.enums import CaseStatus, CertificateStatus
from app.models.user import User


def document_links(
    user: User, case_id: int, case_status: CaseStatus, certificate_status: CertificateStatus | None
) -> list[tuple[str, str]]:
    """(address, label); the download itself checks access again."""
    links = []
    if certificate_status is CertificateStatus.APPROVED and scope_for(Action.CERTIFICATE_PDF, user.role):
        links.append((f"/documents/{case_id}/certificate.pdf", "Справка 086/у (PDF)"))
    if case_status is CaseStatus.COMPLETED and scope_for(Action.CONCLUSION_PDF, user.role):
        links.append((f"/conclusions/{case_id}/pdf", "Заключение о допуске (PDF)"))
    return links
