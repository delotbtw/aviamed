"""Brings the demo athletes to their states through the application services, in chronological order."""

from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from app.conclusions.schemas import ConclusionCreate
from app.conclusions.service import add_year
from app.core.exceptions import Conflict
from app.core.local_time import LocalCalendar
from app.core.rbac import Role
from app.examinations.schemas import ExamResultIn, StressTestIn
from app.mai.provider import DEMO_STUDENTS
from app.models.enums import Decision, SlotStatus
from app.models.reference import ExamType
from app.models.schedule import Appointment, Slot
from app.models.user import User
from app.reference.catalog import (
    CARDIOLOGY,
    FUNCTIONAL_DIAGNOSTICS,
    LAB_DIAGNOSTICS,
    NEUROLOGY,
    OPHTHALMOLOGY,
    THERAPY,
    TRAUMATOLOGY,
)
from app.roster.schemas import RosterRowCreate
from app.schedule.schemas import AppointmentCreate
from app.seed_desk import DemoDesk, DemoLogin, DemoPeople, DemoStage
from app.seed_story import (
    ADMISSIONS,
    APPROVED,
    BRANCH,
    COACH_EMAILS,
    EVENT_NAME,
    RETURN_COMMENT,
    SENT_BACK,
    SENT_BACK_STEPS,
    UPCOMING,
    Admission,
    DemoAthlete,
    Upcoming,
    Visit,
    athlete_email,
    exam_values,
    past_visits,
    show_athletes,
    story_athletes,
)
from app.users.schemas import AthleteCardUpdate, AthleteSelfRegistration

SPECIALTY_KEYS = {
    "therapy": THERAPY,
    "traumatology": TRAUMATOLOGY,
    "neurology": NEUROLOGY,
    "cardiology": CARDIOLOGY,
    "ophthalmology": OPHTHALMOLOGY,
    "functional": FUNCTIONAL_DIAGNOSTICS,
    "lab": LAB_DIAGNOSTICS,
}

Action = Callable[[DemoDesk], Awaitable[None]]


def card_update(athlete: DemoAthlete, calendar: LocalCalendar, moment: datetime) -> AthleteCardUpdate:
    """What the registrar adds at the visit where the paper consent is signed."""
    return AthleteCardUpdate(
        training_stage=athlete.training_stage,
        registry_number=athlete.registry_number,
        health_group=athlete.health_group,
        consent_paper_number=athlete.paper_number,
        consent_signed_at=calendar.day_of(moment),
    )


def first_free(slots: list[Slot], start: datetime) -> Slot:
    for slot in slots:
        if slot.status is SlotStatus.FREE and slot.start_at >= start:
            return slot
    raise RuntimeError(f"Demo seed found no free slots from {start:%d.%m %H:%M} UTC")


class DemoAthletes:
    """Accounts, profiles, consents and opened routes. An existing email is left untouched."""

    def __init__(self, stage: DemoStage, password: str) -> None:
        self.stage = stage
        self.password = password

    async def ensure(self, people: DemoPeople) -> None:
        await self._university_roster(people)
        for index, athlete in enumerate(story_athletes(self.stage.today) + show_athletes(self.stage.today)):
            async with self.stage.desk() as desk:
                user = await desk.users.get_by_email(athlete.email)
            created = user is None
            if user is None:
                self.stage.clock.set(self.stage.moment(-12, "09:00") + timedelta(minutes=3 * index))
                user = await self._register(people, athlete)
            people.athletes[athlete.email] = user
            people.logins.append(DemoLogin(Role.ATHLETE, athlete.email, self.password, created))

    async def _university_roster(self, people: DemoPeople) -> None:
        """Listed by the first coach: the university sign-in then confirms them at once."""
        coach, _ = people.coaches[COACH_EMAILS[0]]
        self.stage.clock.set(self.stage.moment(-13, "10:00"))
        for student in DEMO_STUDENTS:
            row = RosterRowCreate(
                last_name=student.last_name,
                first_name=student.first_name,
                middle_name=student.middle_name,
                birth_date=student.birth_date,
                study_group=student.study_group,
            )
            async with self.stage.desk() as desk:
                try:
                    await desk.roster().add_row(row, coach)
                except Conflict:
                    continue

    async def _register(self, people: DemoPeople, athlete: DemoAthlete) -> User:
        coach, sport_id = people.coaches[athlete.coach_email]
        form = AthleteSelfRegistration(
            email=athlete.email,
            password=self.password,
            last_name=athlete.last_name,
            first_name=athlete.first_name,
            middle_name=athlete.middle_name,
            birth_date=athlete.birth_date,
            sex=athlete.sex,
            sport_id=sport_id,
            phone=athlete.phone,
            faculty=athlete.faculty,
            course=athlete.course,
            study_group=athlete.study_group,
            branch=BRANCH,
            lab_code=athlete.lab_code,
            consent=True,
            representative_name=athlete.representative_name,
        )
        async with self.stage.desk() as desk:
            user = await desk.registration().register(form)
        row = RosterRowCreate(
            last_name=athlete.last_name,
            first_name=athlete.first_name,
            middle_name=athlete.middle_name,
            birth_date=athlete.birth_date,
            study_group=athlete.study_group,
        )
        # The registrar, not the list, confirms the athlete: the card then names who approved and when.
        async with self.stage.desk() as desk:
            await desk.roster().add_row(row, coach)
        async with self.stage.desk() as desk:
            await desk.cards(athlete.program).approve(people.registrar, user.id, coach.id)
        async with self.stage.desk() as desk:
            changes = card_update(athlete, self.stage.calendar, self.stage.clock.now())
            await desk.cards().update_card(people.registrar, user.id, changes)
        return user


class _Timeline:
    """Actions of different athletes are mixed by their time, so journals and record numbers follow the calendar."""

    def __init__(self, stage: DemoStage) -> None:
        self.stage = stage
        self.events: list[tuple[datetime, int, Action]] = []

    def add(self, moment: datetime, action: Action) -> None:
        self.events.append((moment, len(self.events), action))

    async def run(self) -> None:
        for moment, _, action in sorted(self.events, key=lambda event: event[:2]):
            self.stage.clock.set(moment)
            async with self.stage.desk() as desk:
                await action(desk)


class DemoStory:
    """Visits, results, approvals, decisions and bookings. Skipped when the demo athletes have any appointment."""

    def __init__(self, stage: DemoStage) -> None:
        self.stage = stage

    async def play(self, people: DemoPeople) -> Counter[str]:
        """Returns the created appointments counted by status (empty when nothing was played)."""
        athlete_ids = [user.id for user in people.athletes.values()]
        async with self.stage.desk() as desk:
            if await desk.appointments.exists_for_athletes(athlete_ids):
                return Counter()
            exam_types = dict((await desk.session.execute(select(ExamType.code, ExamType.id))).all())
        needed = Counter(SPECIALTY_KEYS[u.specialty] for u in UPCOMING)
        if any(not people.doctors.get(specialty) for specialty in needed):
            return Counter()

        timeline = _Timeline(self.stage)
        self._mishaps(timeline, people, exam_types)
        self._visits(timeline, people, exam_types)
        self._decisions(timeline, people, exam_types)
        self._upcoming(timeline, people, exam_types)
        await timeline.run()

        async with self.stage.desk() as desk:
            stmt = select(Appointment.status, func.count()).where(Appointment.athlete_id.in_(athlete_ids))
            rows = await desk.session.execute(stmt.group_by(Appointment.status))
            return Counter({status.value: count for status, count in rows})

    def _visits(self, timeline: _Timeline, people: DemoPeople, exam_types: dict[str, int]) -> None:
        athletes = {a.email: a for a in story_athletes(self.stage.today) + show_athletes(self.stage.today)}
        numbers = {athlete_email(number): number for number in range(1, len(story_athletes(self.stage.today)) + 1)}
        doctors = {doctor.id: doctor for group in people.doctors.values() for doctor in group}
        for variant, visit in enumerate(past_visits()):
            values = exam_values(visit.code, athletes[visit.athlete], variant, numbers.get(visit.athlete))
            self._visit(timeline, people, doctors, exam_types[visit.code], visit, values)

    def _visit(
        self,
        timeline: _Timeline,
        people: DemoPeople,
        doctors: dict[int, User],
        exam_type_id: int,
        visit: Visit,
        values: dict,
    ) -> None:
        athlete = people.athletes[visit.athlete]
        start = self.stage.moment(visit.day, visit.at)
        taken: dict[str, int] = {}

        async def book(desk: DemoDesk) -> None:
            appointment = await desk.booking().book_step(exam_type_id, start, None, athlete)
            slot = await desk.slots.get(appointment.slot_id)
            taken.update(appointment_id=appointment.id, doctor_id=slot.doctor_id)

        async def arrive(desk: DemoDesk) -> None:
            await desk.attendance().mark_arrived(taken["appointment_id"], people.registrar)

        async def examine(desk: DemoDesk) -> None:
            doctor = doctors[taken["doctor_id"]]
            service = desk.examinations()
            if visit.code == "stress_test":
                await service.submit_stress_test(StressTestIn(appointment_id=taken["appointment_id"], **values), doctor)
            else:
                await service.submit_result(ExamResultIn(appointment_id=taken["appointment_id"], **values), doctor)

        timeline.add(self.stage.moment(visit.day - 1, "18:00"), book)
        timeline.add(start - timedelta(minutes=5), arrive)
        timeline.add(start + timedelta(minutes=10), examine)

    def _mishaps(self, timeline: _Timeline, people: DemoPeople, exam_types: dict[str, int]) -> None:
        """A missed visit and cancelled appointments, so that the histories are not spotless."""
        absent = people.athletes[athlete_email(12)]
        changed = people.athletes[athlete_email(6)]
        later = people.athletes[athlete_email(11)]
        missed_at = self.stage.moment(-9, "14:00")
        ids: dict[str, int] = {}

        async def book_missed(desk: DemoDesk) -> None:
            ids["missed"] = (await desk.booking().book_step(exam_types["ecg"], missed_at, None, absent)).id

        async def mark_missed(desk: DemoDesk) -> None:
            await desk.attendance().mark_no_show(ids["missed"], people.registrar)

        async def book_changed(desk: DemoDesk) -> None:
            start = self.stage.moment(-9, "15:00")
            ids["changed"] = (await desk.booking().book_step(exam_types["therapist"], start, None, changed)).id

        async def cancel_changed(desk: DemoDesk) -> None:
            await desk.booking().cancel(ids["changed"], changed)

        async def book_later(desk: DemoDesk) -> None:
            doctor = people.doctors[OPHTHALMOLOGY][0]
            slots = await desk.slots.overlapping(doctor.id, self.stage.moment(3), self.stage.moment(4))
            data = AppointmentCreate(slot_id=first_free(slots, self.stage.moment(3)).id, athlete_id=later.id)
            ids["later"] = (await desk.booking().book(data, people.registrar)).id

        async def cancel_later(desk: DemoDesk) -> None:
            await desk.booking().cancel(ids["later"], later)

        timeline.add(self.stage.moment(-10, "18:00"), book_missed)
        timeline.add(self.stage.moment(-10, "18:10"), book_changed)
        timeline.add(self.stage.moment(-10, "19:00"), cancel_changed)
        timeline.add(missed_at + timedelta(minutes=31), mark_missed)
        timeline.add(self.stage.moment(-2, "16:00"), book_later)
        timeline.add(self.stage.moment(-2, "16:30"), cancel_later)

    def _decisions(self, timeline: _Timeline, people: DemoPeople, exam_types: dict[str, int]) -> None:
        for order, number in enumerate(APPROVED):
            timeline.add(self.stage.moment(-3, "10:00") + timedelta(minutes=4 * order), self._approve(people, number))

        async def send_back(desk: DemoDesk) -> None:
            case = await desk.cases.active_for_athlete(people.athletes[athlete_email(SENT_BACK)].id)
            steps = [exam_types[code] for code in SENT_BACK_STEPS]
            await desk.certificates().send_back(people.director, case.id, steps, RETURN_COMMENT)

        timeline.add(self.stage.moment(-3, "11:00"), send_back)
        for order, admission in enumerate(ADMISSIONS):
            moment = self.stage.moment(-2, "11:00") + timedelta(minutes=7 * order)
            timeline.add(moment, self._conclude(people, admission))

    def _approve(self, people: DemoPeople, number: int) -> Action:
        async def approve(desk: DemoDesk) -> None:
            case = await desk.cases.active_for_athlete(people.athletes[athlete_email(number)].id)
            await desk.certificates().approve(people.director, case.id)

        return approve

    def _conclude(self, people: DemoPeople, admission: Admission) -> Action:
        async def conclude(desk: DemoDesk) -> None:
            case = await desk.cases.active_for_athlete(people.athletes[athlete_email(admission.number)].id)
            admitted = admission.decision is not Decision.NOT_ADMITTED
            data = ConclusionCreate(
                case_id=case.id,
                decision=admission.decision,
                admitted_training=admitted,
                admitted_competitions=admission.decision is Decision.ADMITTED,
                admitted_physical_events=admitted,
                admitted_gto=admission.decision is Decision.ADMITTED,
                event_name=f"{EVENT_NAME} {self.stage.today.year + 1}",
                sport_discipline=admission.discipline,
                restrictions=admission.restrictions,
                restrictions_term=admission.restrictions_term,
                valid_until=self._term(admission),
            )
            await desk.conclusions().issue(data, people.sports_doctor)

        return conclude

    def _term(self, admission: Admission) -> date | None:
        if admission.days is None:
            return None
        decided = self.stage.calendar.day_of(self.stage.clock.now())
        return min(decided + timedelta(days=admission.days), add_year(decided))

    def _upcoming(self, timeline: _Timeline, people: DemoPeople, exam_types: dict[str, int]) -> None:
        for order, upcoming in enumerate(UPCOMING):
            self._plan(timeline, people, exam_types, upcoming, order)

    def _plan(
        self,
        timeline: _Timeline,
        people: DemoPeople,
        exam_types: dict[str, int],
        upcoming: Upcoming,
        order: int,
    ) -> None:
        athlete = people.athletes[athlete_email(upcoming.number)]
        start = self.stage.moment(upcoming.day, upcoming.at)
        doctors = people.doctors[SPECIALTY_KEYS[upcoming.specialty]]
        doctor = doctors[min(upcoming.doctor, len(doctors) - 1)]
        ids: dict[str, int] = {}

        async def book(desk: DemoDesk) -> None:
            slots = await desk.slots.overlapping(doctor.id, start, self.stage.moment(upcoming.day + 1))
            data = AppointmentCreate(
                slot_id=first_free(slots, start).id,
                athlete_id=athlete.id,
                exam_type_id=exam_types[upcoming.code] if upcoming.code else None,
            )
            ids["appointment"] = (await desk.booking().book(data, people.registrar)).id

        async def arrive(desk: DemoDesk) -> None:
            await desk.attendance().mark_arrived(ids["appointment"], people.registrar)

        timeline.add(self.stage.moment(-2, "17:00") + timedelta(minutes=order), book)
        if upcoming.arrived or upcoming.done:
            timeline.add(start - timedelta(minutes=5), arrive)
        if upcoming.done:
            number = upcoming.number
            record = next(a for a in story_athletes(self.stage.today) if a.email == athlete_email(number))
            values = exam_values(upcoming.code, record, order, number)

            async def examine(desk: DemoDesk) -> None:
                data = ExamResultIn(appointment_id=ids["appointment"], **values)
                await desk.examinations().submit_result(data, doctor)

            timeline.add(start + timedelta(minutes=10), examine)
