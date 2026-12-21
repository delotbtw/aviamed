"""Pages "Мои пациенты": the doctor's queue and the result form of one appointment."""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from app.composition import ExaminationServiceDep
from app.core.deps import ClientIp, UnitOfWorkDep, UserRepoDep
from app.core.errors import http_status_for
from app.core.exceptions import DomainError, NotFound
from app.core.rbac import roles_for
from app.examinations.schemas import ExamResultIn, FormField, StressTestIn
from app.examinations.service import InvalidIndicators, validate_indicators
from app.models.enums import ExamStatus
from app.models.user import User
from app.web import messages
from app.web import schedule_messages as texts
from app.web.deps import require_page_roles
from app.web.forms import ItemId, echo, form_payload, redirect, reload_actor, render
from app.web.nav import PAGE_ACTIONS, PATIENTS_PATH
from app.web.route_pages import PROTOCOL_LABELS, RESULT_LABELS, STEP_LABELS

router = APIRouter(include_in_schema=False)

_doctors = require_page_roles(*roles_for(PAGE_ACTIONS[PATIENTS_PATH]))

INDICATOR_PREFIX = "ind_"  # keeps indicator keys apart from the other fields of the form
OUT_OF_RANGE = "Значение вне допустимых пределов"
PEAK_BELOW_REST = "ЧСС на пике не может быть ниже ЧСС покоя"
PRESSURE_FORMAT = "Введите давление в виде 120/80, в допустимых пределах"
_INDICATOR_TEXTS = {
    "required": "Обязательное поле",
    "not_a_number": "Введите число",
    "out_of_range": OUT_OF_RANGE,
    "not_an_option": "Выберите значение из списка",
    "too_long": "Слишком длинное значение",
    "unknown": "Недопустимое поле",
}
_RANGE_TYPES = frozenset(
    {"greater_than_equal", "less_than_equal", "decimal_max_digits", "decimal_max_places", "decimal_whole_digits"}
)
_DECIMAL_FIELDS = ("pwc170", "vo2max")


def read_indicators(payload: dict[str, str]) -> dict[str, str]:
    prefix = INDICATOR_PREFIX
    return {key.removeprefix(prefix): value for key, value in payload.items() if key.startswith(prefix)}


def indicator_errors(exc: InvalidIndicators, fields: list[FormField]) -> dict[str, str]:
    """Field name of the form -> text; a key that has no field on the form is reported above it."""
    by_key = {field.key: field for field in fields}
    errors: dict[str, str] = {}
    for key, code in exc.errors.items():
        text = _INDICATOR_TEXTS.get(code, "Некорректное значение")
        field = by_key.get(key)
        if field is not None and code == "out_of_range" and field.min is not None and field.max is not None:
            text = f"Допустимо от {field.min:g} до {field.max:g}"
        errors[INDICATOR_PREFIX + key if field is not None else messages.GENERAL] = text
    return errors


_PRESSURE = re.compile(r"\d{2,3}/\d{2,3}")


def form_indicator_errors(fields: list[FormField], values: dict[str, str]) -> dict[str, str]:
    """Every wrong indicator of the form at once, whatever else on it is wrong."""
    errors: dict[str, str] = {}
    try:
        validate_indicators([field.model_dump() for field in fields], values)
    except InvalidIndicators as exc:
        errors = indicator_errors(exc, fields)
    pressure = values.get("blood_pressure", "")
    if pressure and not _PRESSURE.fullmatch(pressure):
        errors[INDICATOR_PREFIX + "blood_pressure"] = PRESSURE_FORMAT
    return errors


def _stress_errors(exc: ValidationError) -> dict[str, str]:
    errors = messages.validation_errors(exc)
    for error in exc.errors():
        field = str(error["loc"][0]) if error["loc"] else ""
        if error["type"] in _RANGE_TYPES:
            errors[field] = OUT_OF_RANGE
        elif field in ("bp_before", "bp_after") and error["type"] != "missing":
            errors[field] = PRESSURE_FORMAT
        elif not field:  # the only rule over several fields
            errors.pop(messages.GENERAL, None)
            errors["hr_peak"] = PEAK_BELOW_REST
    return errors


@router.get(PATIENTS_PATH)
async def patients_page(
    request: Request, service: ExaminationServiceDep, user: Annotated[User, Depends(_doctors)], saved: bool = False
):
    context = {"user": user, "rows": await service.queue(user), "saved": saved}
    return render(request, "cabinet/patients.html", "cabinet/patients.html", context)


async def _form_context(appointment_id: int, user: User, service: ExaminationServiceDep) -> dict[str, Any]:
    try:
        form = await service.form(appointment_id, user)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    return {
        "user": user,
        "form": form,
        "values": {},
        "errors": {},
        "status_options": [(s.value, STEP_LABELS[s]) for s in (ExamStatus.DONE, ExamStatus.ADDITIONAL)],
        "result_options": [(r.value, label) for r, label in RESULT_LABELS.items()],
        "protocol_options": [(p.value, label) for p, label in PROTOCOL_LABELS.items()],
    }


def _templates(context: dict[str, Any]) -> tuple[str, str]:
    name = "stress_form" if context["form"].is_stress_test else "exam_form"
    return f"cabinet/{name}.html", f"partials/{name}.html"


@router.get(f"{PATIENTS_PATH}/{{appointment_id}}")
async def result_form(
    request: Request,
    appointment_id: ItemId,
    service: ExaminationServiceDep,
    user: Annotated[User, Depends(_doctors)],
):
    context = await _form_context(appointment_id, user, service)
    return render(request, *_templates(context), context)


@router.post(f"{PATIENTS_PATH}/{{appointment_id}}")
async def submit_result(
    request: Request,
    appointment_id: ItemId,
    service: ExaminationServiceDep,
    users: UserRepoDep,
    uow: UnitOfWorkDep,
    ip: ClientIp,
    user: Annotated[User, Depends(_doctors)],
):
    payload = await form_payload(request)
    actor_id = user.id
    # Also the 404 of a foreign or already closed appointment, before anything in the form is checked.
    context = await _form_context(appointment_id, user, service)
    form = context["form"]
    errors: dict[str, str] = {}
    code = status.HTTP_422_UNPROCESSABLE_CONTENT
    if not form.is_stress_test and "blood_pressure" in read_indicators(payload):
        if not _PRESSURE.fullmatch(read_indicators(payload)["blood_pressure"]):
            errors = form_indicator_errors(form.fields, read_indicators(payload))
    try:
        if form.is_stress_test:
            data = {**payload, "appointment_id": appointment_id}
            data |= {name: data[name].replace(",", ".") for name in _DECIMAL_FIELDS if name in data}
            await service.submit_stress_test(StressTestIn.model_validate(data), user, ip)
        else:
            header = {name: payload.get(name) for name in ("status", "result", "findings") if name in payload}
            result = ExamResultIn(appointment_id=appointment_id, indicators=read_indicators(payload), **header)
            if not errors:
                await service.submit_result(result, user, ip)
    except ValidationError as exc:
        if form.is_stress_test:
            errors = _stress_errors(exc)
        else:
            errors = messages.validation_errors(exc) | form_indicator_errors(form.fields, read_indicators(payload))
    except InvalidIndicators as exc:
        errors = indicator_errors(exc, form.fields)
    except NotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    except DomainError as exc:
        code = http_status_for(exc)
        errors = {messages.GENERAL: texts.action_message(exc, {})}
    else:
        if not errors:
            return redirect(request, f"{PATIENTS_PATH}?saved=1")
    await uow.rollback()
    user = await reload_actor(users, actor_id)
    context = await _form_context(appointment_id, user, service)
    context |= {"values": echo(payload), "errors": errors}
    return render(request, *_templates(context), context, code)
