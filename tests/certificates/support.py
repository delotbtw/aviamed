"""The director's and the sports doctor's desk on top of the route fixtures. All people are fictional."""

import io
from dataclasses import dataclass

import pytest_asyncio
from pypdf import PdfReader

from app.core.rbac import Role
from tests.cases.support import SHORT_ROUTE
from tests.pages.dom import parse
from tests.schedule.support import at

SAMPLE_MARK = "Образец. Данные вымышленные"
TERM = "2027-05-02"
CERTIFICATE_JOURNAL = "/cabinet/journals/certificates"
ADMISSION_JOURNAL = "/cabinet/journals/admissions"


def pdf_pages(response) -> list[str]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    return [" ".join(page.extract_text().split()) for page in PdfReader(io.BytesIO(response.content)).pages]


def squeeze(text: str) -> str:
    """Text without whitespace and case: a line break in a PDF must not hide a forbidden word."""
    return "".join(text.split()).casefold()


@dataclass
class Office:
    clinic: object
    web_session: object
    director: object
    sports_doctor: object

    @property
    def client(self):
        return self.clinic.client

    @property
    def sql(self):
        return self.clinic.sql

    async def get(self, user, url: str):
        self.web_session(self.client, user)
        response = await self.client.get(url)
        self.client.cookies.clear()
        return response

    async def post(self, user, url: str, data: dict | None = None):
        self.web_session(self.client, user)
        response = await self.client.post(url, data=data or {})
        self.client.cookies.clear()
        return response

    async def submit(self, athlete, *, steps=SHORT_ROUTE, **extra) -> int:
        case_id = await self.clinic.open_case(athlete)
        for code in steps:
            await self.clinic.pass_step(athlete, code, **extra)
        return case_id

    async def approve(self, case_id: int):
        return await self.post(self.director, f"/cabinet/approvals/{case_id}/approve")

    async def send_back(self, case_id: int, codes: list[str], comment: str):
        data = {"step": [str(self.clinic.exam[c]) for c in codes], "comment": comment}
        return await self.post(self.director, f"/cabinet/approvals/{case_id}/return", data)

    async def approved_case(self, athlete, **extra) -> int:
        case_id = await self.submit(athlete, **extra)
        response = await self.approve(case_id)
        assert response.status_code == 303, response.text
        return case_id

    async def decide(self, case_id: int, decision: str = "admitted", **fields):
        body = {"case_id": case_id, "decision": decision, "admitted_training": True}
        if decision != "not_admitted":
            body["valid_until"] = TERM
        if decision == "admitted_restricted":
            body["restrictions"] = "Без прыжков в воду"
        return await self.client.post("/conclusions", json=body | fields, headers=self.sports_doctor.headers)

    async def completed_case(self, athlete, decision: str = "admitted", **fields) -> int:
        case_id = await self.approved_case(athlete)
        response = await self.decide(case_id, decision, **fields)
        assert response.status_code == 201, response.text
        return case_id

    async def certificate(self, case_id: int) -> dict:
        [row] = await self.sql("SELECT * FROM health_certificates WHERE case_id = :c", c=case_id)
        return row

    async def journal(self, user, url: str) -> list[dict[str, str]]:
        response = await self.get(user, url)
        assert response.status_code == 200, response.text
        return [
            {cell.attrs["data-label"]: cell.text for cell in row.find_all("td")}
            for body in parse(response.text).find_all("tbody")
            for row in body.find_all("tr")
        ]

    async def written(self) -> dict[str, int]:
        """How many rows the decision left in each of its tables."""
        tables = ("conclusions", "certificate_journal", "admission_journal")
        return {t: (await self.sql(f"SELECT count(*) AS n FROM {t}"))[0]["n"] for t in tables}

    async def repeat_step(self, athlete, code: str) -> None:
        appointment_id = await self.clinic.appoint(athlete, code, at(9, days=2))
        response = await self.clinic.submit(self.clinic.doctor_of(code), appointment_id, code)
        assert response.status_code == 200, response.text


NOTHING_WRITTEN = {"conclusions": 0, "certificate_journal": 0, "admission_journal": 0}


@pytest_asyncio.fixture
async def office(clinic, make_user, web_session) -> Office:
    director = await make_user(Role.DIRECTOR, last_name="Согласуев")
    sports_doctor = await make_user(Role.SPORTS_DOCTOR, last_name="Допускаев")
    return Office(clinic, web_session, director, sports_doctor)


@pytest_asyncio.fixture
async def pupil(make_user, coach):
    return await make_user(Role.ATHLETE, coach_id=coach.id, last_name="Пловцов")
