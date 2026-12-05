"""Domain errors of the schedule. The `detail` texts are part of the API contract."""

from app.core.exceptions import Conflict

SLOT_TAKEN = "Slot is already taken"
SLOT_CLOSED = "Slot is closed"
SLOT_STARTED = "Slot has already started"
SLOT_TOO_FAR = "Slot is too far ahead"
DOCTOR_NOT_ACTIVE = "Doctor is not active"
SLOT_BOOKED = "Slot is booked"
SLOT_HAS_APPOINTMENTS = "Slot has appointments"
SLOT_NOT_ENDED = "Slot has not ended"
SLOTS_OVERLAP = "Slots overlap"
ATHLETE_OVERLAP = "Athlete has an overlapping appointment"
TOO_MANY_ACTIVE = "Too many active appointments"
INVALID_APPOINTMENT_STATUS = "Invalid appointment status"
NOT_DUE_TODAY = "Appointment is not due today"
CASE_CHANGED = "Case was changed concurrently, repeat the request"
STEP_NOT_OPEN = "Route step is not open for booking"
STEP_ALREADY_BOOKED = "Route step is already booked"
NO_FREE_TIME = "No free slot at this time"
ATHLETE_NOT_APPROVED = "Запись откроется после подтверждения спортсмена регистратурой"


class SlotTaken(Conflict):
    """The slot already has an active appointment (lost the race, or booked earlier)."""

    default_message = SLOT_TAKEN


class SlotUnavailable(Conflict):
    """The slot cannot be used for this action in its current state (closed, started, too far, doctor inactive...)."""

    default_message = "Slot is unavailable"


class SlotOverlap(Conflict):
    """The new slot intersects an existing slot of the same doctor."""

    default_message = SLOTS_OVERLAP


class AppointmentConflict(Conflict):
    """The appointment (or the athlete's other appointments) does not allow the action."""

    default_message = "Appointment conflict"


class AthleteNotApproved(Conflict):
    """The athlete's registration is still pending: nobody can book for them."""

    default_message = ATHLETE_NOT_APPROVED


class StepAlreadyBooked(AppointmentConflict):
    """The route step already has an active appointment."""

    default_message = STEP_ALREADY_BOOKED


class NoFreeTime(Conflict):
    """Every suitable doctor is busy at the requested time."""

    default_message = NO_FREE_TIME
