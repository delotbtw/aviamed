"""Reference catalog: specialties, examination types with result forms and route programs (docs/06 section 4).

`CatalogSync` upserts it by name/code and never deletes rows, so it is safe to repeat on a working database.
All indicators and their limits are fictional: the limits only reject obvious typos.

A result form field is {key, label, unit, kind, required, min, max}; `kind` is "number" (`min`/`max` apply),
"text" or "choice" (one of the strings in the extra `options` list).
"""

from dataclasses import dataclass
from typing import Any

from app.models.enums import ExamKind, ProgramCode
from app.models.reference import ExamProgram, ExamProgramItem, ExamType, Specialty
from app.repositories.reference import (
    ExamProgramItemRepository,
    ExamProgramRepository,
    ExamTypeRepository,
    SpecialtyRepository,
)

SPORT_MEDICINE = "Спортивная медицина"
THERAPY = "Терапия"
TRAUMATOLOGY = "Травматология и ортопедия"
SURGERY = "Хирургия"
NEUROLOGY = "Неврология"
OTORHINOLARYNGOLOGY = "Оториноларингология"
OPHTHALMOLOGY = "Офтальмология"
CARDIOLOGY = "Кардиология"
GYNECOLOGY = "Акушерство и гинекология"
UROLOGY = "Урология-андрология"
DERMATOLOGY = "Дерматовенерология"
DENTISTRY = "Стоматология"
LAB_DIAGNOSTICS = "Лабораторная диагностика"
RADIOLOGY = "Лучевая диагностика"
FUNCTIONAL_DIAGNOSTICS = "Функциональная диагностика"

SPECIALTIES = (
    SPORT_MEDICINE,
    THERAPY,
    TRAUMATOLOGY,
    SURGERY,
    NEUROLOGY,
    OTORHINOLARYNGOLOGY,
    OPHTHALMOLOGY,
    CARDIOLOGY,
    GYNECOLOGY,
    UROLOGY,
    DERMATOLOGY,
    DENTISTRY,
    LAB_DIAGNOSTICS,
    RADIOLOGY,
    FUNCTIONAL_DIAGNOSTICS,
)

type Field = dict[str, Any]


def _field(key: str, label: str, kind: str, *, unit=None, required=True, low=None, high=None) -> Field:
    return {"key": key, "label": label, "unit": unit, "kind": kind, "required": required, "min": low, "max": high}


def _number(key: str, label: str, low: float, high: float, *, unit: str | None = None, required: bool = True) -> Field:
    return _field(key, label, "number", unit=unit, required=required, low=low, high=high)


def _text(key: str, label: str, *, required: bool = False) -> Field:
    return _field(key, label, "text", required=required)


def _choice(key: str, label: str, *options: str, required: bool = True) -> Field:
    return {**_field(key, label, "choice", required=required), "options": list(options)}


@dataclass(frozen=True)
class ExamTypeSpec:
    code: str
    name: str
    specialty: str
    kind: ExamKind
    template: tuple[Field, ...] = ()


def _visit(code: str, name: str, specialty: str, *template: Field) -> ExamTypeSpec:
    return ExamTypeSpec(code, name, specialty, ExamKind.VISIT, template or (_text("complaints", "Жалобы"),))


def _lab(code: str, name: str, *template: Field) -> ExamTypeSpec:
    return ExamTypeSpec(code, name, LAB_DIAGNOSTICS, ExamKind.LAB, template)


def _functional(code: str, name: str, *template: Field, specialty: str = FUNCTIONAL_DIAGNOSTICS) -> ExamTypeSpec:
    return ExamTypeSpec(code, name, specialty, ExamKind.FUNCTIONAL, template)


_HEART_RATE = _number("heart_rate", "Частота сердечных сокращений", 30, 220, unit="уд/мин")
_HEMOGLOBIN = _number("hemoglobin", "Гемоглобин", 50, 250, unit="г/л")
_LEUKOCYTES = _number("leukocytes", "Лейкоциты", 1, 50, unit="10^9/л")
_GLUCOSE = _number("glucose", "Глюкоза", 1, 30, unit="ммоль/л")
_URINE_PROTEIN = _choice("urine_protein", "Белок в моче", "нет", "следы", "есть", required=False)

EXAM_TYPES = (
    _visit(
        "therapist",
        "Терапевт",
        THERAPY,
        _choice("health_group", "Группа здоровья", "1", "2", "3", "4"),
        _choice("physical_group", "Медицинская группа", "основная", "подготовительная", "специальная"),
    ),
    _visit(
        "traumatologist",
        "Травматолог-ортопед",
        TRAUMATOLOGY,
        _choice("posture", "Осанка", "без особенностей", "есть отклонения"),
    ),
    _visit("surgeon", "Хирург", SURGERY),
    _visit("neurologist", "Невролог", NEUROLOGY),
    _visit("otorhinolaryngologist", "Оториноларинголог", OTORHINOLARYNGOLOGY),
    _visit(
        "ophthalmologist",
        "Офтальмолог",
        OPHTHALMOLOGY,
        _number("vision_right", "Острота зрения, правый глаз", 0, 2),
        _number("vision_left", "Острота зрения, левый глаз", 0, 2),
    ),
    _visit(
        "cardiologist",
        "Кардиолог",
        CARDIOLOGY,
        _text("blood_pressure", "Артериальное давление", required=True),
        _HEART_RATE,
    ),
    _visit("gynecologist", "Акушер-гинеколог", GYNECOLOGY),
    _visit("urologist", "Уролог-андролог", UROLOGY),
    _visit("dermatologist", "Дерматовенеролог", DERMATOLOGY),
    _visit("dentist", "Стоматолог", DENTISTRY),
    _lab("lab_tests", "Анализы крови и мочи", _HEMOGLOBIN, _LEUKOCYTES, _GLUCOSE, _URINE_PROTEIN),
    _lab(
        "blood_clinical",
        "Клинический анализ крови",
        _HEMOGLOBIN,
        _LEUKOCYTES,
        _number("esr", "СОЭ", 0, 100, unit="мм/ч"),
    ),
    _lab(
        "blood_biochemistry",
        "Биохимический анализ крови",
        _GLUCOSE,
        _number("cholesterol", "Холестерин", 1, 20, unit="ммоль/л"),
        _number("ferritin", "Ферритин", 1, 1000, unit="нг/мл", required=False),
    ),
    _lab(
        "urine_clinical",
        "Клинический анализ мочи",
        _number("density", "Относительная плотность", 1, 1.05),
        _URINE_PROTEIN,
    ),
    _functional(
        "ecg",
        "ЭКГ",
        _HEART_RATE,
        _choice("rhythm", "Ритм", "синусовый", "другой"),
        _number("qt_interval", "Интервал QT", 200, 700, unit="мс", required=False),
    ),
    _functional("echocardiography", "ЭхоКГ", _number("ejection_fraction", "Фракция выброса", 20, 90, unit="%")),
    _functional(
        "anthropometry",
        "Антропометрия",
        _number("height", "Рост", 100, 250, unit="см"),
        _number("weight", "Масса тела", 30, 200, unit="кг"),
    ),
    _functional(
        "cardio_screening",
        "Скрининг сердечно-сосудистых заболеваний",
        _choice("risk", "Факторы риска", "не выявлены", "выявлены"),
    ),
    _functional("spirography", "Спирография", _number("vital_capacity", "Жизненная ёмкость лёгких", 1, 10, unit="л")),
    _functional(
        "chest_xray",
        "Флюорография или рентгенография лёгких",
        _choice("changes", "Изменения", "не выявлены", "выявлены"),
        specialty=RADIOLOGY,
    ),
    _functional(
        "ultrasound",
        "УЗИ брюшной полости, почек, малого таза и щитовидной железы",
        _choice("changes", "Изменения", "не выявлены", "выявлены"),
        specialty=RADIOLOGY,
    ),
    # The stress test has its own form backed by the `stress_tests` table.
    ExamTypeSpec("stress_test", "Нагрузочный тест", FUNCTIONAL_DIAGNOSTICS, ExamKind.STRESS_TEST),
    _functional("stress_echocardiography", "Стресс-ЭхоКГ", _text("description", "Описание", required=True)),
    _functional(
        "holter_monitoring",
        "Холтеровское мониторирование",
        _number("mean_heart_rate", "Средняя ЧСС за сутки", 30, 220, unit="уд/мин"),
    ),
    _functional("ct_mri", "КТ или МРТ", _text("description", "Описание", required=True), specialty=RADIOLOGY),
)


@dataclass(frozen=True)
class ProgramSpec:
    code: ProgramCode
    name: str
    validity_months: int
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()

    def items(self) -> list[tuple[str, bool]]:
        """(exam type code, is_required) in route order."""
        return [(code, True) for code in self.required] + [(code, False) for code in self.optional]


PROGRAMS = (
    ProgramSpec(
        ProgramCode.SHORT,
        "Сокращённый маршрут",
        12,
        required=("therapist", "cardiologist", "ecg", "lab_tests", "stress_test"),
    ),
    # The sports doctor is not a step: he decides after the route is complete.
    ProgramSpec(
        ProgramCode.UMO,
        "Углублённое медицинское обследование",
        12,
        required=(
            "therapist",
            "traumatologist",
            "surgeon",
            "neurologist",
            "otorhinolaryngologist",
            "ophthalmologist",
            "cardiologist",
            "blood_clinical",
            "blood_biochemistry",
            "urine_clinical",
            "anthropometry",
            "cardio_screening",
            "ecg",
            "echocardiography",
            "spirography",
            "chest_xray",
            "stress_test",
        ),
        # "When indicated": these never hold the case back.
        optional=(
            "gynecologist",
            "urologist",
            "dermatologist",
            "dentist",
            "ultrasound",
            "stress_echocardiography",
            "holter_monitoring",
            "ct_mri",
        ),
    ),
)


class CatalogSync:
    """Upserts the catalog. The caller owns the transaction."""

    def __init__(
        self,
        specialties: SpecialtyRepository,
        exam_types: ExamTypeRepository,
        programs: ExamProgramRepository,
        items: ExamProgramItemRepository,
    ) -> None:
        self.specialties = specialties
        self.exam_types = exam_types
        self.programs = programs
        self.items = items

    async def ensure(self) -> dict[str, int]:
        """Returns specialty name -> id."""
        specialty_ids = {name: (await self._specialty(name)).id for name in SPECIALTIES}
        exam_type_ids = {
            spec.code: (await self._exam_type(spec, specialty_ids[spec.specialty])).id for spec in EXAM_TYPES
        }
        for program in PROGRAMS:
            await self._program(program, exam_type_ids)
        return specialty_ids

    async def _specialty(self, name: str) -> Specialty:
        return await self.specialties.get_by_name(name) or await self.specialties.add(Specialty(name=name))

    async def _exam_type(self, spec: ExamTypeSpec, specialty_id: int) -> ExamType:
        values = {
            "name": spec.name,
            "specialty_id": specialty_id,
            "kind": spec.kind,
            "result_template": [dict(field) for field in spec.template],
        }
        exam_type = await self.exam_types.get_by_code(spec.code)
        if exam_type is None:
            return await self.exam_types.add(ExamType(code=spec.code, **values))
        for attribute, value in values.items():
            setattr(exam_type, attribute, value)
        return exam_type

    async def _program(self, spec: ProgramSpec, exam_type_ids: dict[str, int]) -> None:
        program = await self.programs.get_by_code(spec.code)
        if program is None:
            program = await self.programs.add(
                ExamProgram(code=spec.code, name=spec.name, validity_months=spec.validity_months)
            )
        else:
            program.name, program.validity_months = spec.name, spec.validity_months
        for position, (code, is_required) in enumerate(spec.items(), 1):
            item = await self.items.get((program.id, exam_type_ids[code]))
            if item is None:
                await self.items.add(
                    ExamProgramItem(
                        program_id=program.id,
                        exam_type_id=exam_type_ids[code],
                        is_required=is_required,
                        position=position,
                    )
                )
            else:
                item.is_required, item.position = is_required, position
