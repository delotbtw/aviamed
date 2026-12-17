"""Printed forms. Access is checked by a restricted query before anything is rendered; downloads are audited."""

from app.audit.service import AuditService
from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import NotFound, PermissionDenied
from app.core.local_time import LocalCalendar
from app.core.names import full_name
from app.core.rbac import Action, Scope, scope_for
from app.core.uow import UnitOfWork
from app.documents.renderer import DocumentRenderer
from app.documents.schemas import (
    CertificateDocument,
    ConclusionDocument,
    ExamLine,
    Organisation,
    PdfFile,
    TeamSheetDocument,
)
from app.models.enums import CaseStatus, CertificateStatus, Decision, ExamResult, Sex, TrainingStage
from app.models.user import User
from app.repositories.conclusions import ConclusionRepository
from app.repositories.documents import CertificateRepository
from app.repositories.medical import MedicalCaseRepository
from app.roster.team import TeamSheetService

DOCUMENT_NOT_FOUND = "Document not found"
DEFAULT_ORG_NAME = "Медицинский центр МАИ"

_SEX = {Sex.MALE: "мужской", Sex.FEMALE: "женский"}
_OUTCOMES = {
    ExamResult.NORMAL: "норма",
    ExamResult.DEVIATION: "есть отклонения",
    ExamResult.CONTRAINDICATION: "есть противопоказания",
}
_PERFORMED = "выполнено"
_STAGES = {
    TrainingStage.MASS: "массовый спорт",
    TrainingStage.TRAINING: "учебно-тренировочный этап",
    TrainingStage.IMPROVEMENT: "совершенствование спортивного мастерства",
    TrainingStage.HIGHER_MASTERY: "высшее спортивное мастерство",
}


class DocumentService:
    def __init__(
        self,
        uow: UnitOfWork,
        cases: MedicalCaseRepository,
        certificates: CertificateRepository,
        conclusions: ConclusionRepository,
        team: TeamSheetService,
        renderer: DocumentRenderer,
        audit: AuditService,
        clock: Clock,
        calendar: LocalCalendar,
        settings: Settings,
    ) -> None:
        self.uow = uow
        self.cases = cases
        self.certificates = certificates
        self.conclusions = conclusions
        self.team = team
        self.renderer = renderer
        self.audit = audit
        self.clock = clock
        self.calendar = calendar
        self.settings = settings

    async def certificate_pdf(self, actor: User, case_id: int, ip: str | None = None) -> PdfFile:
        restrictions = self._owner(Action.CERTIFICATE_PDF, actor)
        case = await self.cases.find(case_id, certificate=CertificateStatus.APPROVED, **restrictions)
        if case is None:
            raise NotFound(DOCUMENT_NOT_FOUND)
        certificate = await self.certificates.by_case(case.id)
        person = await self.certificates.person(case.athlete_id)
        profile = await self.certificates.profile(case.athlete_id)
        document = CertificateDocument(
            org=self._org(),
            number=certificate.number,
            issued_on=self.calendar.day_of(certificate.approved_at),
            full_name=full_name(person.last_name, person.first_name, person.middle_name),
            birth_date=person.birth_date,
            sex=_SEX[person.sex],
            faculty=profile.faculty,
            study_group=profile.study_group,
            health_group=certificate.health_group,
            physical_group=certificate.physical_group,
            examinations=[
                ExamLine(
                    name=step.name,
                    performed_on=self.calendar.day_of(step.performed_at) if step.performed_at else None,
                    outcome=_OUTCOMES.get(step.result, _PERFORMED),
                )
                for step in await self.certificates.completed_steps(case.id)
            ],
        )
        await self._log(actor, "certificate_pdf", "case", case.id, ip)
        return PdfFile(
            f"certificate-{certificate.number}.pdf", await self.renderer.render("certificate.html", document)
        )

    async def conclusion_pdf(self, actor: User, case_id: int, ip: str | None = None) -> PdfFile:
        case = await self.cases.find(case_id, **self._owner(Action.CONCLUSION_PDF, actor))
        conclusion = None
        if case is not None and case.status is CaseStatus.COMPLETED:
            conclusion = await self.conclusions.by_case(case.id)
        if conclusion is None:
            raise NotFound(DOCUMENT_NOT_FOUND)
        person = await self.certificates.person(case.athlete_id)
        profile = await self.certificates.profile(case.athlete_id)
        document = ConclusionDocument(
            org=self._org(),
            number=conclusion.number,
            full_name=full_name(person.last_name, person.first_name, person.middle_name),
            birth_date=person.birth_date,
            registry_number=profile.registry_number,
            event_name=conclusion.event_name,
            sport=profile.sport_name,
            sport_discipline=conclusion.sport_discipline,
            training_stage=_STAGES.get(profile.training_stage),
            admitted=conclusion.decision is not Decision.NOT_ADMITTED,
            points=[
                ("к учебно-тренировочным мероприятиям", conclusion.admitted_training),
                ("к участию в спортивных соревнованиях", conclusion.admitted_competitions),
                ("к физкультурным мероприятиям", conclusion.admitted_physical_events),
                ("к выполнению нормативов комплекса ГТО", conclusion.admitted_gto),
            ],
            restricted=conclusion.decision is Decision.ADMITTED_RESTRICTED,
            restrictions_term=conclusion.restrictions_term,
            restrictions=conclusion.restrictions,
            issued_on=self.calendar.day_of(conclusion.issued_at),
            valid_until=conclusion.valid_until,
        )
        await self._log(actor, "conclusion_pdf", "case", case.id, ip)
        return PdfFile(f"conclusion-{conclusion.number}.pdf", await self.renderer.render("conclusion.html", document))

    async def team_pdf(self, actor: User, ip: str | None = None) -> PdfFile:
        rows = await self.team.rows(actor)  # refuses everybody but a coach
        document = TeamSheetDocument(
            org=self._org(),
            coach_name=full_name(actor.last_name, actor.first_name, actor.middle_name),
            sport=await self.team.sport_name(actor),
            made_on=self.calendar.day_of(self.clock.now()),
            rows=rows,
        )
        await self._log(actor, "team_pdf", "user", actor.id, ip)
        return PdfFile("team-sheet.pdf", await self.renderer.render("team_sheet.html", document))

    # ------------------------------------------------------------------ internals

    @staticmethod
    def _owner(action: Action, actor: User) -> dict[str, int]:
        """The athlete gets only their own document; the other roles of the matrix get any ready one."""
        match scope_for(action, actor.role):
            case None:
                raise PermissionDenied
            case Scope.OWN:
                return {"athlete_id": actor.id}
            case _:
                return {}

    def _org(self) -> Organisation:
        # OGRN is left out on purpose: a sample must not look like a registered organisation's blank.
        return Organisation(self.settings.org_name or DEFAULT_ORG_NAME, self.settings.org_address)

    async def _log(self, actor: User, action: str, entity_type: str, entity_id: int, ip: str | None) -> None:
        await self.audit.log(user_id=actor.id, action=action, entity_type=entity_type, entity_id=entity_id, ip=ip)
        await self.uow.commit()
