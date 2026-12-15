"""Page "Журнал действий": who did what and with which record, filtered by day and action."""

from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request

from app.composition import AuditJournalDep
from app.core.deps import CalendarDep
from app.core.rbac import roles_for
from app.models.user import User
from app.web.deps import is_htmx, require_page_roles
from app.web.forms import reject_filters, render
from app.web.nav import AUDIT_PATH, PAGE_ACTIONS
from app.web.schedule_messages import DATES_REVERSED
from app.web.schedule_view import parse_id, read_day

router = APIRouter(include_in_schema=False)

_viewers = require_page_roles(*roles_for(PAGE_ACTIONS[AUDIT_PATH]))

PAGE_SIZE = 50
CHOOSE_ACTION = "Выберите действие из списка"
ACTION_LABELS = {
    "case_view": "Просмотр дела",
    "athlete_card_view": "Просмотр карточки спортсмена",
    "athlete_card_update": "Изменение карточки спортсмена",
    "exam_result": "Внесён результат",
    "lab_match": "Поиск по шифру",
    "lab_confirm": "Сохранены анализы",
    "case_open": "Открыто дело",
    "case_cancel": "Отменено дело",
    "athlete_register": "Регистрация спортсмена",
    "athlete_self_register": "Самостоятельная регистрация",
    "athlete_approve": "Подтверждение спортсмена",
    "consent_create": "Оформлено согласие",
    "appointment_book": "Запись на приём",
    "appointment_cancel": "Отмена записи",
    "appointment_arrive": "Отмечен приход",
    "appointment_no_show": "Отмечена неявка",
    "slot_create": "Создан слот",
    "slot_update": "Изменён слот",
    "slot_close": "Закрыт слот",
    "slot_delete": "Удалён слот",
    "roster_add": "Добавление в группу",
    "roster_import": "Загрузка группы",
    "user_create": "Создан пользователь",
    "user_deactivate": "Отключён пользователь",
    "profile_update": "Изменён профиль",
    "password_change": "Смена пароля",
    "login_success": "Вход",
    "login_failed": "Неудачный вход",
    "login_blocked": "Вход заблокирован",
    "logout": "Выход",
    "token_refresh": "Продление сессии",
    "token_reuse_detected": "Повторное использование токена",
    "external_login_success": "Вход через ЛК МАИ",
    "external_login_refused": "Отказ во входе через ЛК МАИ",
    "certificate_approve": "Справка согласована",
    "certificate_return": "Справка возвращена",
    "conclusion_issue": "Принято решение о допуске",
    "certificate_pdf": "Скачана справка",
    "conclusion_pdf": "Скачано заключение",
    "team_pdf": "Скачан групповой лист",
    "journal_view": "Просмотр журнала учёта",
}
ENTITY_LABELS = {
    "user": "Пользователь",
    "case": "Дело",
    "examination": "Исследование",
    "exam_type": "Вид исследования",
    "appointment": "Запись",
    "slot": "Слот",
    "consent": "Согласие",
    "certificate_journal": "Журнал справок",
    "admission_journal": "Журнал допусков",
}


@router.get(AUDIT_PATH)
async def audit_page(
    request: Request, journal: AuditJournalDep, calendar: CalendarDep, user: Annotated[User, Depends(_viewers)]
):
    params = request.query_params
    values = {name: params.get(name, "").strip() for name in ("date_from", "date_to", "action")}
    errors: dict[str, str] = {}
    days = {}
    for name in ("date_from", "date_to"):
        if values[name]:
            days[name], error = read_day(values[name])
            if error:
                errors[name] = error
    first, last = days.get("date_from"), days.get("date_to")
    if first and last and first > last:
        errors["date_to"] = DATES_REVERSED
    if values["action"] and values["action"] not in ACTION_LABELS:
        errors["action"] = CHOOSE_ACTION
    context: dict[str, Any] = {
        "user": user,
        "values": values,
        "errors": errors,
        "entries": [],
        "older_url": None,
        "newest_url": None,
        "action_options": sorted(ACTION_LABELS.items(), key=lambda item: item[1]),
        "action_labels": ACTION_LABELS,
        "entity_labels": ENTITY_LABELS,
        "oob": False,
    }
    if errors:
        context["oob"] = is_htmx(request)
        return reject_filters(render(request, "cabinet/audit.html", "partials/audit_filters.html", context, 422))
    before = parse_id(params.get("before"))
    found = await journal.entries(
        user.role,
        starts_from=calendar.day_start(first) if first else None,
        starts_before=calendar.next_day_start(last) if last else None,
        action=values["action"] or None,
        before_id=before,
        limit=PAGE_SIZE + 1,
    )
    filters = {name: value for name, value in values.items() if value}
    context["entries"] = found[:PAGE_SIZE]
    if len(found) > PAGE_SIZE:
        context["older_url"] = f"{AUDIT_PATH}?" + urlencode({**filters, "before": context["entries"][-1].id})
    if before is not None:
        context["newest_url"] = f"{AUDIT_PATH}?{urlencode(filters)}" if filters else AUDIT_PATH
    return render(request, "cabinet/audit.html", "partials/audit_results.html", context)
