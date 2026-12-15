"""Import all models so that Base.metadata is complete (Alembic, SQLAdmin)."""

from app.models.base import Base
from app.models.documents import AdmissionJournalEntry, CertificateJournalEntry, HealthCertificate, RecordCounter
from app.models.medical import Conclusion, Examination, MedicalCase, StressTest
from app.models.reference import ExamProgram, ExamProgramItem, ExamType, Specialty, Sport
from app.models.roster import CoachRoster
from app.models.schedule import Appointment, Slot
from app.models.system import AuditLog, Consent, RefreshToken, StatusHistory
from app.models.user import AthleteProfile, CoachProfile, DoctorProfile, StaffProfile, User

__all__ = [
    "AdmissionJournalEntry",
    "Appointment",
    "AthleteProfile",
    "AuditLog",
    "Base",
    "CertificateJournalEntry",
    "CoachProfile",
    "CoachRoster",
    "Conclusion",
    "Consent",
    "DoctorProfile",
    "ExamProgram",
    "ExamProgramItem",
    "ExamType",
    "Examination",
    "HealthCertificate",
    "MedicalCase",
    "RecordCounter",
    "RefreshToken",
    "Slot",
    "Specialty",
    "Sport",
    "StaffProfile",
    "StatusHistory",
    "StressTest",
    "User",
]
