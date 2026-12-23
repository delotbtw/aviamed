"""Who the demo athletes are and what has happened to them. All people and medical values are fictional.

Story athletes are numbered from 1; days are offsets from today.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.models.enums import Decision, ExamResult, ExamStatus, ProgramCode, Sex, StressProtocol, TrainingStage

DOMAIN = "example.com"
COACH_EMAILS = (f"demo-coach@{DOMAIN}", f"demo-coach-2@{DOMAIN}", f"demo-coach-3@{DOMAIN}")
SHOW_LAPTOPS = (1, 2)
SHOW_PER_LAPTOP = 10
BRANCH = "Москва"
UMO_ATHLETE = 10
MINOR_ATHLETE = 7


@dataclass(frozen=True)
class DemoAthlete:
    email: str
    last_name: str
    first_name: str
    middle_name: str
    sex: Sex
    birth_date: date
    coach_email: str
    phone: str
    faculty: str
    course: int
    study_group: str
    training_stage: TrainingStage
    health_group: int
    lab_code: str
    registry_number: str
    paper_number: str
    representative_name: str | None = None
    program: ProgramCode = ProgramCode.SHORT


def athlete_email(number: int) -> str:
    return f"demo-athlete@{DOMAIN}" if number == 1 else f"demo-athlete-{number}@{DOMAIN}"


def show_email(laptop: int, number: int) -> str:
    return f"demo-show-{laptop}-{number:02d}@{DOMAIN}"


def show_coach_email(laptop: int) -> str:
    return f"demo-show-coach-{laptop}@{DOMAIN}"


def _athlete(
    today: date,
    serial: int,
    email: str,
    name: str,
    sex: Sex,
    coach_email: str,
    *,
    health_group: int = 1,
    minor: bool = False,
    representative_name: str | None = None,
    program: ProgramCode = ProgramCode.SHORT,
) -> DemoAthlete:
    last_name, first_name, middle_name = name.split()
    course = 1 if minor else 1 + serial % 5
    faculty = (1, 3, 4, 6, 8)[serial % 5]
    academic_year = today.year if today.month >= 9 else today.year - 1
    birth_year = today.year - 17 if minor else academic_year - 17 - course
    birth_date = date(birth_year, 1, 15) if minor else date(birth_year, 1 + serial % 12, 1 + (serial * 7) % 28)
    return DemoAthlete(
        email=email,
        last_name=last_name,
        first_name=first_name,
        middle_name=middle_name,
        sex=sex,
        birth_date=birth_date,
        coach_email=coach_email,
        phone=f"+7 (900) 2{serial // 100}0-{serial % 100:02d}-{(serial * 37) % 100:02d}",
        faculty=f"Институт № {faculty}",
        course=course,
        study_group=f"М{faculty}О-{course}0{1 + serial % 3}Б-{(academic_year - course + 1) % 100:02d}",
        training_stage=TrainingStage.TRAINING if serial % 3 else TrainingStage.MASS,
        health_group=health_group,
        lab_code=f"МАИ-{serial:05d}",
        registry_number=f"СМ-{serial:04d}",
        paper_number=f"DEMO-{serial:04d}",
        representative_name=representative_name,
        program=program,
    )


_M, _F = Sex.MALE, Sex.FEMALE
# name, sex, coach (index in COACH_EMAILS)
_STORY = (
    ("Веселова Дарья Сергеевна", _F, 0),
    ("Ершов Никита Андреевич", _M, 0),
    ("Гаврилова Полина Игоревна", _F, 0),
    ("Мельников Кирилл Олегович", _M, 0),
    ("Сафонова Алиса Романовна", _F, 0),
    ("Тихонов Егор Павлович", _M, 0),
    ("Крылова Софья Алексеевна", _F, 0),
    ("Блинов Матвей Евгеньевич", _M, 0),
    ("Рябова Ксения Викторовна", _F, 1),
    ("Лазарев Тимофей Максимович", _M, 1),
    ("Панфилова Варвара Денисовна", _F, 2),
    ("Щербаков Глеб Юрьевич", _M, 2),
    ("Медведев Артём Дмитриевич", _M, 0),
    ("Кудрявцева Яна Олеговна", _F, 0),
    ("Осипов Данила Сергеевич", _M, 1),
    ("Белякова Ульяна Андреевна", _F, 1),
    ("Горшков Марк Витальевич", _M, 1),
    ("Нестерова Кира Павловна", _F, 2),
    ("Фролов Ярослав Игоревич", _M, 2),
    ("Авдеева Таисия Романовна", _F, 2),
    ("Ситников Платон Евгеньевич", _M, 1),
)
_HEALTH_GROUPS = {3: 2, 5: 2, 8: 3, 9: 4, 13: 4}

_SHOW = (
    (
        ("Абрамов Илья Сергеевич", _M),
        ("Баранова Мария Олеговна", _F),
        ("Власов Даниил Андреевич", _M),
        ("Голубева Анна Павловна", _F),
        ("Дорофеев Максим Игоревич", _M),
        ("Ефимова Виктория Артёмовна", _F),
        ("Жданов Роман Викторович", _M),
        ("Зуева Екатерина Михайловна", _F),
        ("Исаев Владислав Петрович", _M),
        ("Калинина Елизавета Романовна", _F),
    ),
    (
        ("Лаптев Денис Алексеевич", _M),
        ("Маслова Вероника Дмитриевна", _F),
        ("Носов Арсений Кириллович", _M),
        ("Овчинникова Милана Ильинична", _F),
        ("Прохоров Степан Николаевич", _M),
        ("Родионова Юлия Евгеньевна", _F),
        ("Савельев Фёдор Владимирович", _M),
        ("Терентьева Диана Максимовна", _F),
        ("Уваров Лев Константинович", _M),
        ("Филиппова Арина Денисовна", _F),
    ),
)


def story_athletes(today: date) -> list[DemoAthlete]:
    return [
        _athlete(
            today,
            number,
            athlete_email(number),
            name,
            sex,
            COACH_EMAILS[coach],
            health_group=_HEALTH_GROUPS.get(number, 1),
            minor=number == MINOR_ATHLETE,
            representative_name="Крылов Алексей Николаевич" if number == MINOR_ATHLETE else None,
            program=ProgramCode.UMO if number == UMO_ATHLETE else ProgramCode.SHORT,
        )
        for number, (name, sex, coach) in enumerate(_STORY, 1)
    ]


def show_athletes(today: date) -> list[DemoAthlete]:
    return [
        _athlete(
            today,
            100 * laptop + number,
            show_email(laptop, number),
            name,
            sex,
            show_coach_email(laptop),
        )
        for laptop, team in zip(SHOW_LAPTOPS, _SHOW, strict=True)
        for number, (name, sex) in enumerate(team, 1)
    ]


# --------------------------------------------------------------------------- visits already made

# Two athletes a day, so that no doctor gets two of them at one time.
_EARLY = {"therapist": "14:00", "ecg": "14:30", "lab_tests": "15:00", "cardiologist": "15:30", "stress_test": "16:00"}
_LATE = {"lab_tests": "14:00", "therapist": "14:30", "ecg": "15:00", "cardiologist": "16:00", "stress_test": "16:30"}
_STORY_DAYS = {
    6: (-8, _EARLY),
    12: (-8, _LATE),
    7: (-7, _EARLY),
    8: (-7, _LATE),
    9: (-6, _EARLY),
    4: (-6, _LATE),
    5: (-5, _EARLY),
    1: (-5, _LATE),
    3: (-4, _EARLY),
    11: (-4, _LATE),
    13: (-10, _EARLY),
    14: (-10, _LATE),
    # Waiting for the therapist at noon today: their cards already hold results of earlier visits.
    18: (-3, {"ecg": "14:30", "lab_tests": "15:30"}),
    19: (-3, {"ecg": "16:00", "lab_tests": "16:30"}),
}
_STEPS_LEFT = {1: ("cardiologist",)}
# The same for every group of three athletes of the show pool, one group a day.
_SHOW_TIMES = (
    {"therapist": "09:30", "ecg": "09:00", "lab_tests": "10:00", "stress_test": "10:30"},
    {"therapist": "10:00", "ecg": "09:30", "lab_tests": "10:30", "stress_test": "11:00"},
    {"therapist": "09:00", "ecg": "10:00", "lab_tests": "11:00", "stress_test": "11:30"},
)


@dataclass(frozen=True)
class Visit:
    athlete: str  # email
    code: str
    day: int
    at: str


def past_visits() -> list[Visit]:
    visits = [
        Visit(athlete_email(number), code, day, at)
        for number, (day, times) in _STORY_DAYS.items()
        for code, at in times.items()
        if code not in _STEPS_LEFT.get(number, ())
    ]
    visits += [
        Visit(athlete_email(UMO_ATHLETE), "urine_clinical", -3, "14:00"),
        Visit(athlete_email(UMO_ATHLETE), "spirography", -3, "15:00"),
    ]
    show = [show_email(laptop, number) for laptop in SHOW_LAPTOPS for number in range(1, SHOW_PER_LAPTOP + 1)]
    visits += [
        Visit(email, code, -8 + index // len(_SHOW_TIMES), at)
        for index, email in enumerate(show)
        for code, at in _SHOW_TIMES[index % len(_SHOW_TIMES)].items()
    ]
    return visits


# --------------------------------------------------------------------------- director and sports doctor

APPROVED = (4, 6, 7, 8, 9, 12, 13, 14)
SENT_BACK = 5
SENT_BACK_STEPS = ("therapist", "ecg")
RETURN_COMMENT = "Повторите ЭКГ и осмотр терапевта: жалобы на перебои в работе сердца после нагрузки."
EVENT_NAME = "Первенство вузов Москвы"


@dataclass(frozen=True)
class Admission:
    number: int
    decision: Decision
    discipline: str
    restrictions: str | None = None
    restrictions_term: str | None = None
    days: int | None = 365


ADMISSIONS = (
    Admission(6, Decision.ADMITTED, "плавание, вольный стиль, 100 м"),
    Admission(7, Decision.ADMITTED, "плавание, брасс, 50 м"),
    Admission(
        8,
        Decision.ADMITTED_RESTRICTED,
        "плавание, баттерфляй, 100 м",
        restrictions="Исключить упражнения с осевой нагрузкой и старты с тумбы.",
        restrictions_term="3 месяца",
        days=90,
    ),
    Admission(9, Decision.NOT_ADMITTED, "бокс, весовая категория до 57 кг", days=None),
    Admission(12, Decision.ADMITTED, "волейбол"),
    Admission(13, Decision.NOT_ADMITTED, "плавание, на спине, 100 м", days=None),
)


# --------------------------------------------------------------------------- appointments of today and tomorrow


@dataclass(frozen=True)
class Upcoming:
    number: int
    day: int
    at: str
    specialty: str  # "therapy", "cardiology", ... (see seed_journey)
    code: str | None = None  # route step; None is a consultation outside the route
    doctor: int = 0  # which doctor of the specialty
    arrived: bool = False
    done: bool = False  # arrived and examined, the result of the route step is entered


UPCOMING = (
    # The demonstration day as it looks soon after noon. The therapist demo-doctor-2: the morning is done,
    # two patients are waiting, three are booked for later.
    Upcoming(15, 0, "09:00", "therapy", "therapist", done=True),
    Upcoming(16, 0, "09:30", "therapy", "therapist", done=True),
    Upcoming(17, 0, "10:00", "therapy", "therapist", done=True),
    Upcoming(18, 0, "12:00", "therapy", "therapist", arrived=True),
    Upcoming(19, 0, "12:30", "therapy", "therapist", arrived=True),
    Upcoming(20, 0, "13:00", "therapy", "therapist"),
    Upcoming(21, 0, "13:30", "therapy", "therapist"),
    Upcoming(2, 0, "14:00", "therapy", "therapist"),
    Upcoming(6, 0, "14:30", "traumatology"),
    Upcoming(10, 0, "09:00", "therapy", "therapist", doctor=1, arrived=True),
    Upcoming(10, 0, "10:00", "ophthalmology", "ophthalmologist", arrived=True),
    Upcoming(10, 0, "11:00", "lab", "blood_clinical", arrived=True),
    Upcoming(10, 0, "12:00", "functional", "anthropometry", doctor=1, arrived=True),
    Upcoming(8, 0, "11:00", "traumatology", arrived=True),
    Upcoming(7, 0, "11:30", "neurology", arrived=True),
    Upcoming(10, 1, "09:00", "cardiology", "cardiologist"),
    Upcoming(10, 1, "10:00", "traumatology", "traumatologist"),
    Upcoming(10, 1, "11:00", "neurology", "neurologist"),
    Upcoming(10, 1, "12:00", "functional", "ecg"),
    Upcoming(10, 1, "13:00", "lab", "blood_biochemistry"),
    Upcoming(5, 1, "09:30", "therapy", "therapist"),
    Upcoming(12, 1, "10:00", "therapy", doctor=1),
    Upcoming(7, 1, "15:00", "ophthalmology"),
)


# --------------------------------------------------------------------------- results

_NOTES = {
    (3, "stress_test"): (ExamResult.DEVIATION, "Замедленное восстановление пульса, контроль через 3 месяца."),
    (5, "ecg"): (ExamResult.DEVIATION, "Единичные экстрасистолы после нагрузки."),
    (8, "therapist"): (ExamResult.DEVIATION, "Перенапряжение поясничного отдела, ограничить осевую нагрузку."),
    (9, "cardiologist"): (ExamResult.CONTRAINDICATION, "Артериальная гипертензия, занятия спортом противопоказаны."),
    (13, "cardiologist"): (ExamResult.CONTRAINDICATION, "Нарушение ритма сердца, занятия спортом противопоказаны."),
}
_FINDINGS = {
    "therapist": "Жалоб нет. Общее состояние удовлетворительное, дыхание везикулярное.",
    "cardiologist": "Тоны сердца ясные, ритмичные. Патологии не выявлено.",
    "ecg": "Ритм синусовый, электрическая ось не отклонена.",
    "lab_tests": "Показатели крови и мочи в пределах нормы.",
    "stress_test": "Нагрузку перенёс хорошо, восстановление в пределах нормы.",
    "urine_clinical": "Осадок без особенностей.",
    "spirography": "Функция внешнего дыхания не нарушена.",
}
_PHYSICAL_GROUPS = {1: "основная", 2: "основная", 3: "подготовительная", 4: "специальная"}


def _indicators(code: str, athlete: DemoAthlete, v: int, result: ExamResult) -> dict[str, Any]:
    match code:
        case "therapist":
            return {
                "health_group": str(athlete.health_group),
                "physical_group": _PHYSICAL_GROUPS[athlete.health_group],
            }
        case "cardiologist":
            high = result is ExamResult.CONTRAINDICATION
            return {"blood_pressure": "152/96" if high else f"{112 + v}/{72 + v // 2}", "heart_rate": 58 + v}
        case "ecg":
            return {"heart_rate": 56 + v, "rhythm": "синусовый", "qt_interval": 380 + 3 * v}
        case "lab_tests":
            return {
                "hemoglobin": 134 + v,
                "leukocytes": round(5.1 + v / 10, 1),
                "glucose": round(4.5 + v / 20, 2),
                "urine_protein": "нет",
            }
        case "urine_clinical":
            return {"density": 1.018, "urine_protein": "нет"}
        case "spirography":
            return {"vital_capacity": 4.6}
    raise KeyError(f"No demo values for {code}")


def _stress_values(v: int) -> dict[str, Any]:
    return {
        "protocol": StressProtocol.PWC170_ECG,
        "hr_rest": 58 + v,
        "hr_peak": 166 + v,
        "hr_rec_1m": 126 + v,
        "hr_rec_3m": 92 + v,
        "bp_before": f"{114 + v}/74",
        "bp_after": f"{152 + v}/82",
        "spo2_min": 95 + v % 4,
        "power_w": 170 + 5 * v,
        "duration_s": 540 + 10 * v,
        "pwc170": Decimal(1100 + 25 * v),
        "borg_score": 12 + v % 4,
        "ecg_note": "Значимых изменений сегмента ST не выявлено.",
        "vo2max": Decimal("46.5") + v,
    }


def exam_values(code: str, athlete: DemoAthlete, variant: int, number: int | None) -> dict[str, Any]:
    """Fields of the result form except the appointment; `number` is set for story athletes."""
    result, findings = _NOTES.get((number, code), (ExamResult.NORMAL, _FINDINGS[code]))
    values: dict[str, Any] = {"status": ExamStatus.DONE, "result": result, "findings": findings}
    if code == "stress_test":
        return values | _stress_values(variant % 9)
    return values | {"indicators": _indicators(code, athlete, variant % 9, result)}
