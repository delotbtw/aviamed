from typing import Any

from sqlalchemy import select

from app.models.medical import Conclusion, MedicalCase
from app.models.user import AthleteProfile
from app.repositories.base import BaseRepository


class ConclusionRepository(BaseRepository[Conclusion]):
    model = Conclusion

    async def by_case(self, case_id: int) -> Conclusion | None:
        return await self.session.scalar(select(Conclusion).where(Conclusion.case_id == case_id))

    async def clearance(self, case_id: int, *, athlete_id: int | None = None, coach_id: int | None = None) -> Any:
        """Row (case_status, decision, valid_until) of a case the actor may see; no medical data is read."""
        stmt = (
            select(MedicalCase.status.label("case_status"), Conclusion.decision, Conclusion.valid_until)
            .outerjoin(Conclusion, Conclusion.case_id == MedicalCase.id)
            .where(MedicalCase.id == case_id)
        )
        if athlete_id is not None:
            stmt = stmt.where(MedicalCase.athlete_id == athlete_id)
        if coach_id is not None:
            stmt = stmt.join(AthleteProfile, AthleteProfile.user_id == MedicalCase.athlete_id).where(
                AthleteProfile.coach_id == coach_id
            )
        return (await self.session.execute(stmt)).first()
