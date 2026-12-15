"""Roles and the permission matrix (docs/03-matrix.md) as data in one place.

Ownership checks ("own", "own specialty", "participating cases") are NOT done here:
they belong to the service layer. The matrix only says which scope a role gets.
"""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    REGISTRAR = "registrar"
    DOCTOR = "doctor"
    SPORTS_DOCTOR = "sports_doctor"
    DIRECTOR = "director"
    ATHLETE = "athlete"
    COACH = "coach"


class Scope(StrEnum):
    FULL = "full"  # ✓
    OWN = "own"  # "свои": only own data
    READ = "read"  # "чтение": view only
    PROXY = "proxy"  # registrar acts on behalf of an athlete
    WARDS = "wards"  # coach: assigned athletes only
    PARTICIPATING = "participating"  # doctor: cases where participates
    OWN_SPECIALTY = "own_specialty"  # doctor: own specialty only
    SUBMITTED = "submitted"  # director: cases that have a certificate
    APPROVED = "approved"  # cases whose certificate the director has approved


class Action(StrEnum):
    USER_CREATE = "user_create"
    USER_DEACTIVATE = "user_deactivate"
    ATHLETE_REGISTER = "athlete_register"
    PROFILE_EDIT = "profile_edit"
    REFERENCE_READ = "reference_read"
    REFERENCE_WRITE = "reference_write"
    SLOT_CREATE = "slot_create"
    SLOT_VIEW = "slot_view"
    SLOT_VIEW_FREE = "slot_view_free"
    APPOINTMENT_BOOK = "appointment_book"
    APPOINTMENT_CANCEL = "appointment_cancel"
    APPOINTMENT_VIEW = "appointment_view"
    STEP_TIMES_VIEW = "step_times_view"
    CASE_OPEN = "case_open"
    CASE_VIEW = "case_view"
    ARRIVAL_MARK = "arrival_mark"
    EXAM_RESULT_WRITE = "exam_result_write"
    STRESS_TEST_WRITE = "stress_test_write"
    LAB_RESULT_WRITE = "lab_result_write"
    CERTIFICATE_APPROVE = "certificate_approve"
    CERTIFICATE_PDF = "certificate_pdf"
    CERTIFICATE_JOURNAL_VIEW = "certificate_journal_view"
    ADMISSION_JOURNAL_VIEW = "admission_journal_view"
    TEAM_SHEET = "team_sheet"
    CONCLUSION_ISSUE = "conclusion_issue"
    EXAM_RESULT_VIEW = "exam_result_view"
    CLEARANCE_STATUS_VIEW = "clearance_status_view"
    CONCLUSION_PDF = "conclusion_pdf"
    AUDIT_VIEW = "audit_view"
    ADMIN_PANEL = "admin_panel"
    ATHLETE_CARD_VIEW = "athlete_card_view"
    ATHLETE_CARD_EDIT = "athlete_card_edit"
    ATHLETE_APPROVE = "athlete_approve"
    APPLICATION_PRINT = "application_print"
    ROSTER_MANAGE = "roster_manage"


F, OWN, R = Scope.FULL, Scope.OWN, Scope.READ

# action -> role -> scope. A missing role means "—" (no access).
PERMISSIONS: dict[Action, dict[Role, Scope]] = {
    Action.USER_CREATE: {Role.ADMIN: F},
    Action.USER_DEACTIVATE: {Role.ADMIN: F},
    Action.ATHLETE_REGISTER: {Role.ADMIN: F, Role.REGISTRAR: F},
    Action.PROFILE_EDIT: {
        Role.ADMIN: F,
        Role.REGISTRAR: F,
        Role.DOCTOR: F,
        Role.SPORTS_DOCTOR: F,
        Role.DIRECTOR: F,
        Role.ATHLETE: OWN,
        Role.COACH: F,
    },
    Action.REFERENCE_READ: {
        Role.ADMIN: F,
        Role.REGISTRAR: R,
        Role.DOCTOR: R,
        Role.SPORTS_DOCTOR: R,
        Role.DIRECTOR: R,
        Role.ATHLETE: R,
        Role.COACH: R,
    },
    Action.REFERENCE_WRITE: {Role.ADMIN: F},
    Action.SLOT_CREATE: {Role.ADMIN: F, Role.REGISTRAR: F},
    Action.SLOT_VIEW: {Role.ADMIN: F, Role.REGISTRAR: F, Role.DOCTOR: OWN},
    # Free slots name the doctor, so athletes pick a time without them (STEP_TIMES_VIEW).
    Action.SLOT_VIEW_FREE: {Role.ADMIN: F, Role.REGISTRAR: F, Role.DOCTOR: F},
    Action.STEP_TIMES_VIEW: {Role.ATHLETE: OWN},
    Action.APPOINTMENT_BOOK: {Role.ADMIN: F, Role.REGISTRAR: Scope.PROXY, Role.ATHLETE: OWN},
    Action.APPOINTMENT_CANCEL: {Role.ADMIN: F, Role.REGISTRAR: F, Role.ATHLETE: OWN},
    Action.APPOINTMENT_VIEW: {Role.ADMIN: F, Role.REGISTRAR: F, Role.ATHLETE: OWN},
    Action.CASE_OPEN: {Role.ADMIN: F, Role.REGISTRAR: F},
    Action.CASE_VIEW: {
        Role.ADMIN: F,
        Role.REGISTRAR: F,
        Role.DOCTOR: Scope.PARTICIPATING,
        Role.SPORTS_DOCTOR: Scope.APPROVED,
        Role.DIRECTOR: Scope.SUBMITTED,
        Role.ATHLETE: OWN,
    },
    Action.ARRIVAL_MARK: {Role.REGISTRAR: F},
    Action.EXAM_RESULT_WRITE: {Role.DOCTOR: OWN},
    Action.STRESS_TEST_WRITE: {Role.DOCTOR: OWN},
    Action.LAB_RESULT_WRITE: {Role.REGISTRAR: F},
    Action.CONCLUSION_ISSUE: {Role.SPORTS_DOCTOR: F},
    Action.EXAM_RESULT_VIEW: {
        Role.DOCTOR: Scope.PARTICIPATING,
        Role.SPORTS_DOCTOR: Scope.APPROVED,
        Role.DIRECTOR: Scope.SUBMITTED,
        Role.ATHLETE: OWN,
    },
    Action.CERTIFICATE_APPROVE: {Role.DIRECTOR: F},
    Action.CERTIFICATE_PDF: {
        Role.REGISTRAR: F,
        Role.SPORTS_DOCTOR: Scope.APPROVED,
        Role.DIRECTOR: F,
        Role.ATHLETE: OWN,
    },
    Action.CERTIFICATE_JOURNAL_VIEW: {Role.DIRECTOR: F},
    Action.ADMISSION_JOURNAL_VIEW: {Role.SPORTS_DOCTOR: F},
    Action.TEAM_SHEET: {Role.COACH: Scope.WARDS},
    Action.CLEARANCE_STATUS_VIEW: {
        Role.ADMIN: F,
        Role.REGISTRAR: F,
        Role.DOCTOR: F,
        Role.SPORTS_DOCTOR: F,
        Role.DIRECTOR: F,
        Role.ATHLETE: OWN,
        Role.COACH: Scope.WARDS,
    },
    Action.CONCLUSION_PDF: {Role.REGISTRAR: F, Role.SPORTS_DOCTOR: F, Role.ATHLETE: OWN},
    Action.AUDIT_VIEW: {Role.ADMIN: F},
    Action.ADMIN_PANEL: {Role.ADMIN: F},
    Action.ATHLETE_CARD_VIEW: {Role.ADMIN: R, Role.REGISTRAR: F, Role.ATHLETE: OWN},
    Action.ATHLETE_CARD_EDIT: {Role.REGISTRAR: F},
    Action.ATHLETE_APPROVE: {Role.REGISTRAR: F},
    Action.APPLICATION_PRINT: {Role.REGISTRAR: F, Role.ATHLETE: OWN},
    Action.ROSTER_MANAGE: {Role.COACH: OWN},
}


def roles_for(action: Action) -> frozenset[Role]:
    """Roles that have any access to the action (scope is checked in services)."""
    return frozenset(PERMISSIONS[action])


def scope_for(action: Action, role: Role) -> Scope | None:
    return PERMISSIONS[action].get(role)
