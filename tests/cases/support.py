"""Route fixtures: the seeded catalog, one doctor per specialty of the short route, API helpers.

All people and medical values are fictional.
"""

from dataclasses import dataclass
from datetime import datetime

import pytest_asyncio

from app.core.rbac import Role
from app.reference.catalog import CARDIOLOGY, FUNCTIONAL_DIAGNOSTICS, LAB_DIAGNOSTICS, THERAPY, CatalogSync
from app.repositories.reference import (
    ExamProgramItemRepository,
    ExamProgramRepository,
    ExamTypeRepository,
    SpecialtyRepository,
)
from tests.schedule.support import at, iso

SHORT_ROUTE = ["therapist", "cardiologist", "ecg", "lab_tests", "stress_test"]
DOCTOR_SURNAMES = ("Терапевтов", "Запасной", "Сердечный", "Функционалов", "Лаборантов")
INDICATORS = {
    "therapist": {"health_group": "2", "physical_group": "основная"},
    "cardiologist": {"blood_pressure": "123/87", "heart_rate": 61},
    "ecg": {"heart_rate": 62, "rhythm": "синусовый"},
    "lab_tests": {"hemoglobin": 143, "leukocytes": 6.4, "glucose": 5.3},
}
STRESS_VALUES = {
    "protocol": "pwc170",
    "hr_rest": 60,
    "hr_peak": 167,
    "bp_before": "121/79",
    "bp_after": "153/86",
}


@pytest_asyncio.fixture
async def catalog(session_factory) -> dict[str, int]:
    """Seeds specialties, examination types and programs; returns exam type code -> id."""
    async with session_factory() as s:
        await CatalogSync(
            SpecialtyRepository(s), ExamTypeRepository(s), ExamProgramRepository(s), ExamProgramItemRepository(s)
        ).ensure()
        await s.commit()
        types = ExamTypeRepository(s)
        return {code: (await types.get_by_code(code)).id for code in SHORT_ROUTE}


@dataclass
class Clinic:
    client: object
    sql: object
    make_slot: object
    registrar: object
    exam: dict[str, int]
    doctors: dict[str, object]

    def doctor_of(self, code: str):
        return self.doctors["ecg" if code == "stress_test" else code]

    async def open_case(self, athlete) -> int:
        resp = await self.client.post("/cases", json={"athlete_id": athlete.id}, headers=self.registrar.headers)
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    async def book_step(self, athlete, code: str, start: datetime):
        body = {"exam_type_id": self.exam[code], "start_at": iso(start)}
        return await self.client.post("/schedule/appointments/step", json=body, headers=athlete.headers)

    async def appoint(self, athlete, code: str, start: datetime | None = None, *, doctor=None) -> int:
        """A new free slot of a suitable doctor plus the athlete's booking; returns the appointment id."""
        start = start or at(9 + SHORT_ROUTE.index(code))
        await self.make_slot(doctor or self.doctor_of(code), start)
        resp = await self.book_step(athlete, code, start)
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    async def submit(self, doctor, appointment_id: int, code: str, *, status: str = "done", **extra):
        body = {"appointment_id": appointment_id, "status": status, "result": "normal"}
        if code == "stress_test":
            body |= STRESS_VALUES | extra
            return await self.client.post("/examinations/stress-test", json=body, headers=doctor.headers)
        body |= {"indicators": INDICATORS[code]} | extra
        return await self.client.post("/examinations/result", json=body, headers=doctor.headers)

    async def pass_step(self, athlete, code: str, start: datetime | None = None, **extra) -> dict:
        appointment_id = await self.appoint(athlete, code, start)
        resp = await self.submit(self.doctor_of(code), appointment_id, code, **extra)
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def card(self, actor, case_id: int) -> dict:
        resp = await self.client.get(f"/cases/{case_id}", headers=actor.headers)
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def step(self, actor, case_id: int, code: str) -> dict:
        card = await self.card(actor, case_id)
        return next(s for s in card["steps"] if s["exam_type_id"] == self.exam[code])

    async def case_status(self, case_id: int) -> str:
        [row] = await self.sql("SELECT status FROM medical_cases WHERE id = :i", i=case_id)
        return row["status"]


@pytest_asyncio.fixture
async def clinic(client, clock, sql, make_slot, make_user, registrar, catalog) -> Clinic:
    async def specialty_id(name: str) -> int:
        [row] = await sql("SELECT id FROM specialties WHERE name = :n", n=name)
        return row["id"]

    doctors = {}
    for key, specialty, surname in zip(
        ("therapist", "therapist2", "cardiologist", "ecg", "lab_tests"),
        (THERAPY, THERAPY, CARDIOLOGY, FUNCTIONAL_DIAGNOSTICS, LAB_DIAGNOSTICS),
        DOCTOR_SURNAMES,
        strict=True,
    ):
        doctors[key] = await make_user(Role.DOCTOR, specialty_id=await specialty_id(specialty), last_name=surname)
    return Clinic(client, sql, make_slot, registrar, catalog, doctors)
