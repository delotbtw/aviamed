from sqlalchemy import select

from app.models.user import AthleteProfile, User
from app.repositories.base import BaseRepository


class ExternalIdentityRepository(BaseRepository[User]):
    """Accounts linked to an external identity. The link is the provider's subject, never the email."""

    model = User

    async def get_by_mai_subject(self, subject: str) -> User | None:
        stmt = select(User).join(AthleteProfile, AthleteProfile.user_id == User.id)
        return await self.session.scalar(stmt.where(AthleteProfile.mai_subject == subject))
