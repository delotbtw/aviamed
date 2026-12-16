"""Single entry point for status changes (docs/05 section 2): `StatusChanger`.

Checks the transition and the actor, updates the entity and writes status_history
in the caller's transaction. The caller should load the entity with get_for_update().
"""

from enum import StrEnum
from typing import Literal, Protocol

from app.core.rbac import Role
from app.models.enums import (
    AppointmentStatus,
    ApprovalStatus,
    CaseStatus,
    CertificateStatus,
    ExamStatus,
    SlotStatus,
)
from app.models.system import StatusHistory
from app.repositories.system import StatusHistoryRepository

Actor = Role | Literal["system"]
SYSTEM: Literal["system"] = "system"

_DOCTORS = frozenset({Role.DOCTOR, Role.SPORTS_DOCTOR})

type Transitions[S] = dict[tuple[S, S], frozenset[Actor]]

CASE_TRANSITIONS: Transitions[CaseStatus] = {
    (CaseStatus.REGISTERED, CaseStatus.IN_PROGRESS): _DOCTORS | {Role.REGISTRAR},
    (CaseStatus.IN_PROGRESS, CaseStatus.AWAITING_APPROVAL): frozenset({SYSTEM}),
    (CaseStatus.AWAITING_APPROVAL, CaseStatus.AWAITING_CONCLUSION): frozenset({Role.DIRECTOR}),
    (CaseStatus.AWAITING_APPROVAL, CaseStatus.IN_PROGRESS): frozenset({Role.DIRECTOR, SYSTEM}),
    (CaseStatus.AWAITING_CONCLUSION, CaseStatus.COMPLETED): frozenset({Role.SPORTS_DOCTOR}),
    (CaseStatus.REGISTERED, CaseStatus.CANCELLED): frozenset({Role.REGISTRAR, Role.ADMIN}),
    (CaseStatus.IN_PROGRESS, CaseStatus.CANCELLED): frozenset({Role.REGISTRAR, Role.ADMIN}),
    (CaseStatus.COMPLETED, CaseStatus.EXPIRED): frozenset({SYSTEM}),
}

APPOINTMENT_TRANSITIONS: Transitions[AppointmentStatus] = {
    (AppointmentStatus.BOOKED, AppointmentStatus.ARRIVED): frozenset({Role.REGISTRAR}),
    # The registrar closes laboratory appointments by entering their results.
    (AppointmentStatus.BOOKED, AppointmentStatus.DONE): _DOCTORS | {Role.REGISTRAR},
    (AppointmentStatus.ARRIVED, AppointmentStatus.DONE): _DOCTORS | {Role.REGISTRAR},
    (AppointmentStatus.BOOKED, AppointmentStatus.CANCELLED): frozenset({Role.ATHLETE, Role.REGISTRAR, Role.ADMIN}),
    # Only cancelling the whole case releases an appointment of an athlete who has already arrived.
    (AppointmentStatus.ARRIVED, AppointmentStatus.CANCELLED): frozenset({Role.REGISTRAR, Role.ADMIN}),
    (AppointmentStatus.BOOKED, AppointmentStatus.NO_SHOW): frozenset({Role.REGISTRAR, SYSTEM}),
}

_ATHLETE_STAFF = frozenset({Role.ATHLETE, Role.REGISTRAR, Role.ADMIN})
_SLOT_MANAGERS = frozenset({Role.REGISTRAR, Role.ADMIN})

SLOT_TRANSITIONS: Transitions[SlotStatus] = {
    (SlotStatus.FREE, SlotStatus.BOOKED): _ATHLETE_STAFF,
    (SlotStatus.BOOKED, SlotStatus.FREE): _ATHLETE_STAFF,
    (SlotStatus.FREE, SlotStatus.CLOSED): _SLOT_MANAGERS,
    (SlotStatus.CLOSED, SlotStatus.FREE): _SLOT_MANAGERS,
}

EXAM_TRANSITIONS: Transitions[ExamStatus] = {
    # The registrar enters laboratory results, which can only complete a step.
    (ExamStatus.PENDING, ExamStatus.DONE): _DOCTORS | {Role.REGISTRAR},
    (ExamStatus.PENDING, ExamStatus.ADDITIONAL): _DOCTORS,
    (ExamStatus.DONE, ExamStatus.ADDITIONAL): frozenset({Role.DIRECTOR}),
}


# SYSTEM: every required step of the case is done (again).
CERTIFICATE_TRANSITIONS: Transitions[CertificateStatus] = {
    (CertificateStatus.AWAITING, CertificateStatus.APPROVED): frozenset({Role.DIRECTOR}),
    (CertificateStatus.AWAITING, CertificateStatus.RETURNED): frozenset({Role.DIRECTOR}),
    (CertificateStatus.RETURNED, CertificateStatus.AWAITING): frozenset({SYSTEM}),
}

# SYSTEM: the athlete is found on a coach's list. There is no way back.
APPROVAL_TRANSITIONS: Transitions[ApprovalStatus] = {
    (ApprovalStatus.PENDING, ApprovalStatus.APPROVED): frozenset({SYSTEM, Role.REGISTRAR}),
}


class InvalidTransition(Exception):
    pass


class _HasStatus(Protocol):
    id: int
    status: StrEnum


class StatusChanger:
    """Checks the transition and the actor, updates the entity and writes status_history in the caller's transaction."""

    def __init__(self, history: StatusHistoryRepository) -> None:
        self.history = history

    async def change(
        self,
        entity: _HasStatus,
        *,
        entity_type: str,
        to_status: StrEnum,
        transitions: Transitions,
        actor: Actor,
        actor_id: int | None = None,
        comment: str | None = None,
    ) -> None:
        key = (entity.status, to_status)
        allowed = transitions.get(key)
        if allowed is None:
            raise InvalidTransition(f"{entity.status} -> {to_status} is not allowed")
        if actor not in allowed:
            raise InvalidTransition(f"{actor} cannot do {entity.status} -> {to_status}")
        from_status = str(entity.status)
        entity.status = to_status
        await self.history.add(
            StatusHistory(
                entity_type=entity_type,
                entity_id=entity.id,
                from_status=from_status,
                to_status=str(to_status),
                changed_by=actor_id,
                comment=comment,
            )
        )  # the flush also writes the entity

    async def created(self, *, entity_type: str, entity_id: int, status: StrEnum, actor_id: int | None) -> None:
        """First history row of an entity (NULL -> status): there is no "from" state to check."""
        await self.history.add(
            StatusHistory(
                entity_type=entity_type,
                entity_id=entity_id,
                from_status=None,
                to_status=str(status),
                changed_by=actor_id,
            )
        )
