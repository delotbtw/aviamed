"""Form 086/у: assembled when the required steps are done, then approved or returned by the director.

Lock order: medical_cases -> examinations -> health_certificates -> record_counters.
"""

from typing import Any

from app.audit.service import AuditService
from app.certificates.schemas import CertificateRead, CertificateRow
from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import Conflict, InvalidInput, NotFound, PermissionDenied
from app.core.local_time import LocalCalendar
from app.core.names import full_name
from app.core.rbac import Action, scope_for
from app.core.uow import UnitOfWork
from app.models.documents import HealthCertificate
from app.models.enums import CaseStatus, CertificateStatus, ExamStatus
from app.models.medical import MedicalCase
from app.models.user import User
from app.repositories.documents import CertificateRepository
from app.repositories.examinations import ResultRepository
from app.repositories.medical import ExaminationRepository, MedicalCaseRepository
from app.services.status import (
    CASE_TRANSITIONS,
    CERTIFICATE_TRANSITIONS,
    EXAM_TRANSITIONS,
    SYSTEM,
    StatusChanger,
)

CERTIFICATE_NOT_FOUND = "Certificate not found"
ALREADY_DECIDED = "The certificate is not waiting for approval"
STEPS_NOT_DONE = "Required examinations are not completed"
CHOOSE_STEPS = "Choose the examinations to repeat"
COMMENT_REQUIRED = "A comment is required"
STEP_NOT_DONE = "Only a completed examination can be sent back"
MAX_COMMENT = 2000


def certificate_row(row: Any) -> CertificateRow:
    return CertificateRow(
        case_id=row.case_id,
        athlete_name=full_name(row.last_name, row.first_name, row.middle_name),
        program_name=row.program_name,
        status=row.status,
        case_status=row.case_status,
        number=row.number,
        approved_at=row.approved_at,
        updated_at=row.updated_at,
    )


async def health_groups(examinations: ExaminationRepository, case_id: int) -> tuple[int | None, str | None]:
    """(health group, physical group) from the current results of the case."""
    found: dict[str, str] = {}
    for step, _ in await examinations.attempts(case_id):
        if step.is_current and step.indicators:
            found.update(step.indicators)
    group = found.get("health_group")
    return None if group is None else int(group), found.get("physical_group")


class CertificateBuilder:
    """Writes into the caller's transaction, which has just moved the case to awaiting_approval."""

    def __init__(
        self, certificates: CertificateRepository, examinations: ExaminationRepository, status: StatusChanger
    ) -> None:
        self.certificates = certificates
        self.examinations = examinations
        self.status = status

    async def submit(self, case_id: int, actor: User) -> None:
        health_group, physical_group = await health_groups(self.examinations, case_id)

        certificate = await self.certificates.by_case_for_update(case_id)
        if certificate is None:
            certificate = await self.certificates.add(
                HealthCertificate(
                    case_id=case_id,
                    status=CertificateStatus.AWAITING,
                    health_group=health_group,
                    physical_group=physical_group,
                    created_by=actor.id,
                    updated_by=actor.id,
                )
            )
            await self.status.created(
                entity_type="certificate", entity_id=certificate.id, status=certificate.status, actor_id=None
            )
            return
        certificate.health_group, certificate.physical_group = health_group, physical_group
        certificate.updated_by = actor.id
        if certificate.status is CertificateStatus.RETURNED:
            await self.status.change(
                certificate,
                entity_type="certificate",
                to_status=CertificateStatus.AWAITING,
                transitions=CERTIFICATE_TRANSITIONS,
                actor=SYSTEM,
            )


class CertificateService:
    def __init__(
        self,
        uow: UnitOfWork,
        certificates: CertificateRepository,
        cases: MedicalCaseRepository,
        examinations: ExaminationRepository,
        steps: ResultRepository,
        status: StatusChanger,
        audit: AuditService,
        clock: Clock,
        calendar: LocalCalendar,
        settings: Settings,
    ) -> None:
        self.uow = uow
        self.certificates = certificates
        self.cases = cases
        self.examinations = examinations
        self.steps = steps
        self.status = status
        self.audit = audit
        self.clock = clock
        self.calendar = calendar
        self.settings = settings

    async def overview(self, actor: User) -> dict[CertificateStatus, list[CertificateRow]]:
        self._require(actor)
        grouped: dict[CertificateStatus, list[CertificateRow]] = {status: [] for status in CertificateStatus}
        for row in await self.certificates.overview(tuple(CertificateStatus)):
            grouped[row.status].append(certificate_row(row))
        return grouped

    async def get(self, actor: User, case_id: int) -> CertificateRead:
        self._require(actor)
        certificate = await self.certificates.by_case(case_id)
        if certificate is None:
            raise NotFound(CERTIFICATE_NOT_FOUND)
        return CertificateRead(
            case_id=certificate.case_id,
            status=certificate.status,
            number=certificate.number,
            health_group=certificate.health_group,
            physical_group=certificate.physical_group,
            return_comment=certificate.return_comment,
            approved_at=certificate.approved_at,
        )

    async def approve(self, actor: User, case_id: int, ip: str | None = None) -> str:
        """Gives the record number and passes the case to the sports doctor. Returns the number."""
        self._require(actor)
        case, certificate = await self._locked(case_id)
        if not await self.examinations.required_steps_done(case_id):
            raise Conflict(STEPS_NOT_DONE)
        now = self.clock.now()
        year = self.calendar.day_of(now).year
        number = f"{year}-{await self.certificates.next_number(year):06d}"
        # read before the number is set: the query flushes, and a numbered certificate must already be approved
        certificate.health_group, certificate.physical_group = await health_groups(self.examinations, case_id)
        certificate.number = number
        certificate.approved_by = actor.id
        certificate.approved_at = now
        certificate.updated_by = actor.id
        await self._move_certificate(certificate, CertificateStatus.APPROVED, actor)
        await self._move_case(case, CaseStatus.AWAITING_CONCLUSION, actor)
        await self.audit.log(
            user_id=actor.id, action="certificate_approve", entity_type="case", entity_id=case_id, ip=ip
        )
        await self.uow.commit()
        return number

    async def send_back(
        self, actor: User, case_id: int, exam_type_ids: list[int], comment: str, ip: str | None = None
    ) -> None:
        """The chosen passed steps need more examination; the certificate waits for their new results."""
        self._require(actor)
        comment = comment.strip()
        if not exam_type_ids:
            raise InvalidInput(CHOOSE_STEPS)
        if not comment or len(comment) > MAX_COMMENT:
            raise InvalidInput(COMMENT_REQUIRED)
        case, certificate = await self._locked(case_id)
        for exam_type_id in sorted(set(exam_type_ids)):
            step = await self.steps.current_for_update(case_id, exam_type_id)
            if step is None or step.status is not ExamStatus.DONE:
                raise InvalidInput(STEP_NOT_DONE)
            step.updated_by = actor.id
            await self.status.change(
                step,
                entity_type="examination",
                to_status=ExamStatus.ADDITIONAL,
                transitions=EXAM_TRANSITIONS,
                actor=actor.role,
                actor_id=actor.id,
            )
        certificate.return_comment = comment  # encrypted; status_history holds plain text and gets no comment
        certificate.updated_by = actor.id
        await self._move_certificate(certificate, CertificateStatus.RETURNED, actor)
        await self._move_case(case, CaseStatus.IN_PROGRESS, actor)
        await self.audit.log(
            user_id=actor.id, action="certificate_return", entity_type="case", entity_id=case_id, ip=ip
        )
        await self.uow.commit()

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _require(actor: User) -> None:
        if scope_for(Action.CERTIFICATE_APPROVE, actor.role) is None:
            raise PermissionDenied

    async def _locked(self, case_id: int) -> tuple[MedicalCase, HealthCertificate]:
        """Case and certificate under row locks, both waiting for the director."""
        if await self.cases.find(case_id, submitted=True) is None:
            raise NotFound(CERTIFICATE_NOT_FOUND)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        case = await self.cases.get_for_update(case_id)
        certificate = await self.certificates.by_case_for_update(case_id)
        if case is None or certificate is None:
            raise NotFound(CERTIFICATE_NOT_FOUND)
        if certificate.status is not CertificateStatus.AWAITING or case.status is not CaseStatus.AWAITING_APPROVAL:
            raise Conflict(ALREADY_DECIDED)
        return case, certificate

    async def _move_certificate(self, certificate: HealthCertificate, to: CertificateStatus, actor: User) -> None:
        await self.status.change(
            certificate,
            entity_type="certificate",
            to_status=to,
            transitions=CERTIFICATE_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )

    async def _move_case(self, case: MedicalCase, to: CaseStatus, actor: User) -> None:
        case.updated_by = actor.id
        await self.status.change(
            case,
            entity_type="case",
            to_status=to,
            transitions=CASE_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )
