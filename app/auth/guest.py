"""Passwordless view-only entry into a fixed demo account of a role."""

from datetime import timedelta

from app.audit.service import AuditJournal
from app.core.access_tokens import AccessTokenService
from app.core.exceptions import PermissionDenied
from app.core.rbac import Role
from app.repositories.user import UserRepository

GUEST_TTL = timedelta(hours=2)

# The server picks the account: a visitor names only the role. Registry and administrator are left out on purpose,
# they see the forms of everybody who registered.
GUEST_ACCOUNTS: dict[Role, str] = {
    Role.ATHLETE: "demo-athlete-6@example.com",
    Role.DOCTOR: "demo-doctor-2@example.com",
    Role.DIRECTOR: "demo-director@example.com",
    Role.SPORTS_DOCTOR: "demo-sports-doctor@example.com",
    Role.COACH: "demo-coach@example.com",
}


class GuestSignIn:
    def __init__(self, users: UserRepository, access_tokens: AccessTokenService, journal: AuditJournal) -> None:
        self.users = users
        self.access_tokens = access_tokens
        self.journal = journal

    async def sign_in(self, role: str, ip: str | None = None) -> str:
        """Returns a view-only access token."""
        chosen = next((r for r in GUEST_ACCOUNTS if r.value == role), None)
        user = await self.users.get_by_email(GUEST_ACCOUNTS[chosen]) if chosen else None
        if user is None or not user.is_active or user.role is not chosen:
            raise PermissionDenied("Forbidden")
        await self.journal.record_view(
            user_id=user.id, action="guest_login", entity_type="user", entity_id=user.id, ip=ip
        )
        return self.access_tokens.issue_view_only(user.id, user.role, GUEST_TTL)
