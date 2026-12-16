"""The sports doctor's decision, the two registration journals and the clearance status.

One decision writes the conclusion and both journal rows in one transaction under one record number.
Lock order: medical_cases -> health_certificates -> conclusions -> journals.
"""

from datetime import date

from app.audit.service import AuditService
from app.cases.service import case_visibility
from app.certificates.schemas import CertificateRow
from app.certificates.service import certificate_row
from app.conclusions.schemas import ClearanceStatus, ConclusionCreate, ConclusionRead, JournalRow
from app.core.clock import Clock
from app.core.config import Settings
from app.core.exceptions import Conflict, InvalidInput, NotFound, PermissionDenied
from app.core.local_time import LocalCalendar
from app.core.names import full_name
from app.core.rbac import Action, Scope, scope_for
from app.core.uow import UnitOfWork
from app.models.documents import AdmissionJournalEntry, CertificateJournalEntry, HealthCertificate
from app.models.enums import CaseStatus, CertificateStatus, Decision, JournalCategory
from app.models.medical import Conclusion, MedicalCase
from app.models.user import User
from app.repositories.conclusions import ConclusionRepository
from app.repositories.documents import CertificateRepository, JournalRepository
from app.repositories.medical import ExaminationRepository, MedicalCaseRepository
from app.repositories.user import UserRepository
from app.services.status import CASE_TRANSITIONS, StatusChanger

CASE_NOT_FOUND = "Case not found"
NOT_APPROVED = "The certificate is not approved"
STEPS_NOT_DONE = "Required examinations are not completed"
ALREADY_ISSUED = "The decision is already made"
TERM_REQUIRED = "An admission needs a term"
TERM_OUT_OF_RANGE = "The term is from tomorrow up to one year"
TERM_NOT_ALLOWED = "A refusal has no term"
RESTRICTIONS_REQUIRED = "Describe the restrictions"
SCOPE_REQUIRED = "Mark what the athlete is admitted to"

CERTIFICATE_JOURNAL = "certificates"
ADMISSION_JOURNAL = "admissions"
_JOURNALS = {
    CERTIFICATE_JOURNAL: (Action.CERTIFICATE_JOURNAL_VIEW, CertificateJournalEntry),
    ADMISSION_JOURNAL: (Action.ADMISSION_JOURNAL_VIEW, AdmissionJournalEntry),
}


def add_year(day: date) -> date:
    """The same day of the next year; 29 February becomes 28 February."""
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return day.replace(year=day.year + 1, day=28)


class ConclusionService:
    def __init__(
        self,
        uow: UnitOfWork,
        users: UserRepository,
        cases: MedicalCaseRepository,
        examinations: ExaminationRepository,
        certificates: CertificateRepository,
        conclusions: ConclusionRepository,
        journals: JournalRepository,
        status: StatusChanger,
        audit: AuditService,
        clock: Clock,
        calendar: LocalCalendar,
        settings: Settings,
    ) -> None:
        self.uow = uow
        self.users = users
        self.cases = cases
        self.examinations = examinations
        self.certificates = certificates
        self.conclusions = conclusions
        self.journals = journals
        self.status = status
        self.audit = audit
        self.clock = clock
        self.calendar = calendar
        self.settings = settings

    def term_limits(self) -> tuple[date, date]:
        """First and last allowed day of a term decided today."""
        today = self.calendar.day_of(self.clock.now())
        return date.fromordinal(today.toordinal() + 1), add_year(today)

    async def issue(self, data: ConclusionCreate, actor: User, ip: str | None = None) -> ConclusionRead:
        if scope_for(Action.CONCLUSION_ISSUE, actor.role) is None:
            raise PermissionDenied
        self._check(data)
        if await self.cases.get(data.case_id) is None:
            raise NotFound(CASE_NOT_FOUND)
        await self.uow.set_lock_timeout(self.settings.schedule_lock_timeout_ms)
        case, certificate = await self._locked(data.case_id)

        restricted = data.decision is Decision.ADMITTED_RESTRICTED
        admitted = data.decision is not Decision.NOT_ADMITTED
        now = self.clock.now()
        conclusion = await self.conclusions.add(
            Conclusion(
                number=certificate.number,
                case_id=case.id,
                doctor_id=actor.id,
                decision=data.decision,
                admitted_training=admitted and data.admitted_training,
                admitted_competitions=admitted and data.admitted_competitions,
                admitted_physical_events=admitted and data.admitted_physical_events,
                admitted_gto=admitted and data.admitted_gto,
                event_name=data.event_name or None,
                sport_discipline=data.sport_discipline or None,
                restrictions_term=(data.restrictions_term or None) if restricted else None,
                restrictions=data.restrictions.strip() if restricted else None,
                issued_at=now,
                valid_until=data.valid_until,
                created_by=actor.id,
                updated_by=actor.id,
            )
        )
        await self._write_journals(case, certificate, conclusion, actor)

        case.valid_until = data.valid_until
        case.closed_at = now
        case.updated_by = actor.id
        await self.status.change(
            case,
            entity_type="case",
            to_status=CaseStatus.COMPLETED,
            transitions=CASE_TRANSITIONS,
            actor=actor.role,
            actor_id=actor.id,
        )
        await self.audit.log(user_id=actor.id, action="conclusion_issue", entity_type="case", entity_id=case.id, ip=ip)
        view = self._read(conclusion)
        await self.uow.commit()
        return view

    async def queue(self, actor: User) -> list[CertificateRow]:
        """Cases the director has passed on: waiting for a decision and already decided."""
        if scope_for(Action.CONCLUSION_ISSUE, actor.role) is None:
            raise PermissionDenied
        return [certificate_row(row) for row in await self.certificates.overview((CertificateStatus.APPROVED,))]

    async def get(self, actor: User, case_id: int) -> ConclusionRead | None:
        """The decision of a case the actor may view; None while there is none."""
        if await self.cases.find(case_id, **case_visibility(Action.CASE_VIEW, actor)) is None:
            raise NotFound(CASE_NOT_FOUND)
        conclusion = await self.conclusions.by_case(case_id)
        return None if conclusion is None else self._read(conclusion)

    async def clearance_status(self, case_id: int, actor: User) -> ClearanceStatus:
        match scope_for(Action.CLEARANCE_STATUS_VIEW, actor.role):
            case None:
                raise PermissionDenied
            case Scope.OWN:
                row = await self.conclusions.clearance(case_id, athlete_id=actor.id)
            case Scope.WARDS:
                row = await self.conclusions.clearance(case_id, coach_id=actor.id)
            case _:
                row = await self.conclusions.clearance(case_id)
        if row is None:
            raise NotFound(CASE_NOT_FOUND)
        return ClearanceStatus(
            case_id=case_id,
            case_status=row.case_status,
            decision=row.decision,
            has_restrictions=None if row.decision is None else row.decision is Decision.ADMITTED_RESTRICTED,
            valid_until=row.valid_until,
        )

    async def journal(
        self, actor: User, journal: str, date_from: date | None, date_to: date | None, ip: str | None = None
    ) -> list[JournalRow]:
        """The view is written to the audit log and committed before the data is returned."""
        action, model = _JOURNALS[journal]
        if scope_for(action, actor.role) is None:
            raise PermissionDenied
        rows = [
            JournalRow(
                ordinal=ordinal,
                number=entry.number,
                exam_date=entry.exam_date,
                full_name=entry.full_name,
                birth_date=entry.birth_date,
                health_group=entry.health_group,
                physical_group=entry.physical_group,
                doctor_name=entry.doctor_name,
                category=entry.category,
                note=entry.note,
            )
            for ordinal, entry in await self.journals.entries(model, date_from, date_to)
        ]
        await self.audit.log(user_id=actor.id, action="journal_view", entity_type=model.__tablename__, ip=ip)
        await self.uow.commit()
        return rows

    # ------------------------------------------------------------------ internals

    def _check(self, data: ConclusionCreate) -> None:
        if data.decision is Decision.NOT_ADMITTED:
            if data.valid_until is not None:
                raise InvalidInput(TERM_NOT_ALLOWED)
            return
        if data.valid_until is None:
            raise InvalidInput(TERM_REQUIRED)
        first, last = self.term_limits()
        if not first <= data.valid_until <= last:
            raise InvalidInput(TERM_OUT_OF_RANGE)
        if data.decision is Decision.ADMITTED_RESTRICTED and not (data.restrictions or "").strip():
            raise InvalidInput(RESTRICTIONS_REQUIRED)
        if not any(
            (data.admitted_training, data.admitted_competitions, data.admitted_physical_events, data.admitted_gto)
        ):
            raise InvalidInput(SCOPE_REQUIRED)

    async def _locked(self, case_id: int) -> tuple[MedicalCase, HealthCertificate]:
        """Everything the decision relies on, read again under the case lock."""
        case = await self.cases.get_for_update(case_id)
        if case is None:
            raise NotFound(CASE_NOT_FOUND)
        if case.status is CaseStatus.COMPLETED:
            raise Conflict(ALREADY_ISSUED)
        certificate = await self.certificates.by_case_for_update(case_id)
        if certificate is None or certificate.status is not CertificateStatus.APPROVED:
            raise Conflict(NOT_APPROVED)
        if case.status is not CaseStatus.AWAITING_CONCLUSION:
            raise Conflict(NOT_APPROVED)
        if not await self.examinations.required_steps_done(case_id):
            raise Conflict(STEPS_NOT_DONE)
        return case, certificate

    async def _write_journals(
        self, case: MedicalCase, certificate: HealthCertificate, conclusion: Conclusion, actor: User
    ) -> None:
        person = await self.certificates.person(case.athlete_id)
        director = await self.users.get(certificate.approved_by)
        performed = [s.performed_at for s in await self.certificates.completed_steps(case.id) if s.performed_at]
        common = {
            "number": certificate.number,
            "exam_date": self.calendar.day_of(max(performed, default=conclusion.issued_at)),
            "full_name": full_name(person.last_name, person.first_name, person.middle_name),
            "birth_date": person.birth_date,
            "health_group": certificate.health_group,
            "physical_group": certificate.physical_group,
            "category": JournalCategory.SPORT,
        }
        await self.journals.append(
            CertificateJournalEntry(
                **common, doctor_name=full_name(director.last_name, director.first_name, director.middle_name)
            )
        )
        await self.journals.append(
            AdmissionJournalEntry(
                **common,
                doctor_name=full_name(actor.last_name, actor.first_name, actor.middle_name),
                note=self._note(conclusion),
            )
        )

    @staticmethod
    def _note(conclusion: Conclusion) -> str:
        if conclusion.decision is Decision.NOT_ADMITTED:
            return "Не допущен"
        label = "Допущен" if conclusion.decision is Decision.ADMITTED else "Допущен с ограничениями"
        return f"{label} до {conclusion.valid_until:%d.%m.%Y}"

    def _read(self, conclusion: Conclusion) -> ConclusionRead:
        view = ConclusionRead.model_validate(conclusion)
        today = self.calendar.day_of(self.clock.now())
        view.expired = view.valid_until is not None and view.valid_until < today
        return view
