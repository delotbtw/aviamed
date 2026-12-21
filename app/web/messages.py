"""Russian texts for validation and domain errors shown on pages (API errors stay in English)."""

from pydantic import ValidationError

from app.certificates import service as certificates
from app.conclusions import service as conclusions
from app.core.exceptions import (
    AuthenticationFailed,
    BadRequest,
    Conflict,
    DomainError,
    InvalidInput,
    PermissionDenied,
    RateLimited,
)
from app.core.validators import check_password_policy
from app.mai.provider import MaiUnavailable
from app.mai.service import InvalidMaiCode, InvalidMaiState, InvalidMaiTicket
from app.roster.service import ALREADY_LISTED
from app.schedule.exceptions import ATHLETE_NOT_APPROVED
from app.users.approval import ALREADY_APPROVED
from app.users.registration import CONSENT_REQUIRED, REPRESENTATIVE_REQUIRED

GENERAL = "_general"

_DOMAIN_TEXTS = {
    "Email is already registered": "Этот email уже зарегистрирован",
    "Consent paper number is already used": "Согласие с таким номером уже оформлено",
    "Unknown sport_id": "Выбран несуществующий вид спорта",
    "Unknown specialty_id": "Выбрана несуществующая специальность",
    "coach_id must point at an active coach": "Выберите активного тренера из списка",
    "Invalid old password": "Неверный текущий пароль",
    "New password must differ from the old one": "Новый пароль должен отличаться от старого",
    CONSENT_REQUIRED: "Без согласия на обработку данных регистрация невозможна",
    REPRESENTATIVE_REQUIRED: "Укажите ФИО законного представителя",
    ALREADY_APPROVED: "Спортсмен уже подтверждён",
    ALREADY_LISTED: ALREADY_LISTED,
    ATHLETE_NOT_APPROVED: ATHLETE_NOT_APPROVED,
    certificates.ALREADY_DECIDED: "Справка уже согласована или возвращена",
    certificates.STEPS_NOT_DONE: "Не все обязательные исследования пройдены",
    certificates.CHOOSE_STEPS: "Отметьте, что нужно пройти повторно",
    certificates.COMMENT_REQUIRED: "Напишите комментарий, не длиннее 2000 знаков",
    certificates.STEP_NOT_DONE: "Вернуть можно только пройденное исследование",
    conclusions.NOT_APPROVED: "Справка ещё не согласована",
    conclusions.ALREADY_ISSUED: "Решение уже принято",
    conclusions.TERM_REQUIRED: "Укажите, до какой даты действует допуск",
    conclusions.TERM_OUT_OF_RANGE: "Срок: не раньше завтрашнего дня и не дольше года",
    conclusions.TERM_NOT_ALLOWED: "При отказе срок не указывается",
    conclusions.RESTRICTIONS_REQUIRED: "Опишите ограничения",
    conclusions.SCOPE_REQUIRED: "Отметьте, к чему допущен спортсмен",
    InvalidMaiState.default_message: "Сессия входа не совпадает, начните вход заново",
    InvalidMaiCode.default_message: "Код входа недействителен или устарел, начните вход заново",
    InvalidMaiTicket.default_message: "Ссылка регистрации устарела, войдите через ЛК МАИ заново",
    MaiUnavailable.default_message: "Вход через ЛК МАИ сейчас недоступен",
    "Sign-in through the university account is not available for this user": (
        "Для этой учётной записи вход через ЛК МАИ недоступен"
    ),
}
_DOMAIN_FALLBACK: tuple[tuple[type[DomainError], str], ...] = (
    (Conflict, "Такая запись уже существует"),
    (InvalidInput, "Некорректные данные"),
    (BadRequest, "Некорректный запрос"),
    (PermissionDenied, "Недостаточно прав"),
    (AuthenticationFailed, "Требуется вход"),
)
_VALUE_ERROR_PREFIXES = (
    ("Password must be", "Пароль должен содержать от 10 до 128 символов"),
    ("Password must contain", "Пароль должен содержать хотя бы одну букву и одну цифру"),
    ("Password must not be equal", "Пароль не должен совпадать с email"),
    ("Invalid phone", "Неверный формат телефона"),
    ("birth_date must not be in the future", "Дата рождения не может быть в будущем"),
    ("birth_date must not be older", "Дата рождения слишком давняя"),
    ("consent_signed_at", "Дата согласия не может быть в будущем"),
    ("specialty_id is required", "Укажите специальность врача"),
    ("Fields not allowed", "Часть полей не подходит для выбранной роли"),
    ("Athletes are registered", "Спортсменов регистрирует регистратура"),
    ("must not be null", "Обязательное поле"),
    ("consent_paper_number and", "Номер согласия и дата подписания заполняются вместе"),
    ("не заполнено", "Обязательное поле"),
    ("длиннее", "Слишком длинное значение"),
    ("есть недопустимые", "Есть недопустимые символы"),
    ("дата в будущем", "Дата рождения не может быть в будущем"),
    ("дата раньше", "Дата рождения слишком давняя"),
)
_TYPE_TEXTS = {
    "missing": "Обязательное поле",
    "string_too_short": "Поле не может быть пустым",
    "string_too_long": "Слишком длинное значение",
    "extra_forbidden": "Недопустимое поле",
}


def password_problem(password: str, email: str) -> str | None:
    """Why the password breaks the policy; None when it fits or is not typed yet."""
    if not password:
        return None
    try:
        check_password_policy(password, email)
    except ValueError as exc:
        return next((ru for prefix, ru in _VALUE_ERROR_PREFIXES if str(exc).startswith(prefix)), None)
    return None


def domain_message(exc: DomainError) -> str:
    text = str(exc)
    if text in _DOMAIN_TEXTS:
        return _DOMAIN_TEXTS[text]
    for kind, fallback in _DOMAIN_FALLBACK:
        if isinstance(exc, kind):
            return fallback
    return "Ошибка выполнения операции"


def rate_limit_message(exc: RateLimited) -> str:
    minutes = max(1, -(-exc.retry_after // 60))
    return f"Слишком много попыток, повторите через {minutes} {_minutes_word(minutes)}"


def _minutes_word(n: int) -> str:
    """Accusative after "через": 1 минуту, 2 минуты, 5 минут."""
    if n % 10 == 1 and n % 100 != 11:
        return "минуту"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "минуты"
    return "минут"


def validation_errors(exc: ValidationError) -> dict[str, str]:
    """Field name -> Russian message; errors not tied to a field go under GENERAL."""
    out: dict[str, str] = {}
    for err in exc.errors():
        field = str(err["loc"][0]) if err["loc"] else GENERAL
        text = _TYPE_TEXTS.get(err["type"])
        if text is None and err["type"] == "value_error":
            raw = str(err.get("ctx", {}).get("error", ""))
            text = next((ru for prefix, ru in _VALUE_ERROR_PREFIXES if raw.startswith(prefix)), None)
            if text is None and field == "email":
                text = "Некорректный email"
        out.setdefault(field, text or "Некорректное значение")
    return out
