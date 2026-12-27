"""SQLAdmin: admin only. Bypasses the service layer, so working tables are read-only."""

from fastapi import FastAPI
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.requests import Request

from app.core.access_tokens import AccessTokenService
from app.core.exceptions import AuthenticationFailed
from app.core.rbac import Role
from app.models import (
    AuditLog,
    Conclusion,
    Examination,
    ExamProgram,
    ExamType,
    MedicalCase,
    Specialty,
    Sport,
    User,
)
from app.repositories.user import UserRepository


class AdminAuth(AuthenticationBackend):
    def __init__(
        self, secret_key: str, access_tokens: AccessTokenService, sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        super().__init__(secret_key=secret_key)
        self.access_tokens = access_tokens
        self.sessions = sessions

    async def login(self, request: Request) -> bool:
        # No separate form: administrators sign in on the site, authenticate() reads its access_token cookie.
        return False

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        token = request.cookies.get("access_token") or request.session.get("token")
        if not token:
            return False
        try:
            claims = self.access_tokens.parse(token)
        except AuthenticationFailed:
            return False
        if claims.view_only:
            return False
        user_id = claims.user_id
        async with self.sessions() as session:  # the token may outlive a deactivation or a role change
            user = await UserRepository(session).get(user_id)
        return user is not None and user.is_active and user.role == Role.ADMIN


class UserAdmin(ModelView, model=User):
    column_list = [User.id, User.email, User.role, User.last_name, User.is_active]
    column_details_exclude_list = [User.password_hash, User.phone]
    form_excluded_columns = [User.password_hash, User.phone]  # the password is changed in the cabinet
    can_delete = False  # users are deactivated, not deleted


class SportAdmin(ModelView, model=Sport):
    column_list = [Sport.id, Sport.name]


class SpecialtyAdmin(ModelView, model=Specialty):
    column_list = [Specialty.id, Specialty.name]


class ExamTypeAdmin(ModelView, model=ExamType):
    column_list = [ExamType.id, ExamType.code, ExamType.name, ExamType.kind]


class ExamProgramAdmin(ModelView, model=ExamProgram):
    column_list = [ExamProgram.id, ExamProgram.code, ExamProgram.name]


class _ReadOnly:
    can_create = False
    can_edit = False
    can_delete = False


class MedicalCaseAdmin(_ReadOnly, ModelView, model=MedicalCase):
    column_list = [MedicalCase.id, MedicalCase.athlete_id, MedicalCase.status]


class ExaminationAdmin(_ReadOnly, ModelView, model=Examination):
    column_list = [Examination.id, Examination.case_id, Examination.status]
    # Service fields only: the medical data must not be decrypted here.
    column_details_list = [
        Examination.id,
        Examination.case_id,
        Examination.exam_type_id,
        Examination.doctor_id,
        Examination.appointment_id,
        Examination.status,
        Examination.performed_at,
        Examination.created_at,
        Examination.updated_at,
    ]
    can_export = False


class ConclusionAdmin(_ReadOnly, ModelView, model=Conclusion):
    column_list = [Conclusion.id, Conclusion.number, Conclusion.case_id]
    column_details_list = [
        Conclusion.id,
        Conclusion.number,
        Conclusion.case_id,
        Conclusion.doctor_id,
        Conclusion.issued_at,
        Conclusion.valid_until,
        Conclusion.created_at,
        Conclusion.updated_at,
    ]
    can_export = False


class AuditLogAdmin(_ReadOnly, ModelView, model=AuditLog):
    column_list = [AuditLog.id, AuditLog.user_id, AuditLog.action, AuditLog.created_at]


def setup_admin(app: FastAPI, engine: AsyncEngine, secret_key: str, access_tokens: AccessTokenService) -> Admin:
    admin = Admin(
        app,
        engine,
        base_url="/admin",
        authentication_backend=AdminAuth(secret_key, access_tokens, async_sessionmaker(engine, expire_on_commit=False)),
    )
    for view in (
        UserAdmin,
        SportAdmin,
        SpecialtyAdmin,
        ExamTypeAdmin,
        ExamProgramAdmin,
        MedicalCaseAdmin,
        ExaminationAdmin,
        ConclusionAdmin,
        AuditLogAdmin,
    ):
        admin.add_view(view)
    # Edits made here are not written to audit_log yet: medical tables are read-only for that reason.
    return admin
