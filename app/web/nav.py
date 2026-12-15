"""Cabinet actions by role: the single source for the side menu."""

from typing import NamedTuple

from app.core.rbac import Action, Role, roles_for
from app.models.user import User


class NavLink(NamedTuple):
    href: str
    label: str
    note: str
    group: str = ""


_APPOINTMENT_GROUP, _ACCOUNT_GROUP = "Приём", "Учётные записи"

SCHEDULE_PATH = "/cabinet/schedule"
APPOINTMENTS_PATH = "/cabinet/appointments"
SLOTS_PATH = "/cabinet/slots"
ATHLETES_PATH = "/cabinet/athletes"
TEAM_PATH = "/cabinet/team"
APPLICATION_PATH = "/cabinet/print/application"
ROUTE_PATH = "/cabinet/route"
CASES_PATH = "/cabinet/cases"
PATIENTS_PATH = "/cabinet/patients"
LAB_PATH = "/cabinet/lab"
AUDIT_PATH = "/cabinet/audit"
APPROVALS_PATH = "/cabinet/approvals"
ADMISSIONS_PATH = "/cabinet/admissions"
CERTIFICATE_JOURNAL_PATH = "/cabinet/journals/certificates"
ADMISSION_JOURNAL_PATH = "/cabinet/journals/admissions"

ATHLETE_LIST_ROLES = roles_for(Action.ATHLETE_CARD_VIEW) - {Role.ATHLETE}  # an athlete has no list, only his own form

# Where "/cabinet" leads: the main section of the role.
HOME_PATHS: dict[Role, str] = {
    Role.ADMIN: SCHEDULE_PATH,
    Role.REGISTRAR: SCHEDULE_PATH,
    Role.DOCTOR: SLOTS_PATH,
    Role.ATHLETE: ROUTE_PATH,
    Role.DIRECTOR: APPROVALS_PATH,
    Role.SPORTS_DOCTOR: ADMISSIONS_PATH,
    Role.COACH: TEAM_PATH,
}

# Page -> the action that gates it. Pages and the menu both read this, so a link never leads to a 403.
PAGE_ACTIONS: dict[str, Action] = {
    SCHEDULE_PATH: Action.SLOT_VIEW_FREE,
    APPOINTMENTS_PATH: Action.APPOINTMENT_VIEW,
    SLOTS_PATH: Action.SLOT_VIEW,
    ROUTE_PATH: Action.STEP_TIMES_VIEW,
    PATIENTS_PATH: Action.EXAM_RESULT_WRITE,
    LAB_PATH: Action.LAB_RESULT_WRITE,
    AUDIT_PATH: Action.AUDIT_VIEW,
    APPROVALS_PATH: Action.CERTIFICATE_APPROVE,
    ADMISSIONS_PATH: Action.CONCLUSION_ISSUE,
    CERTIFICATE_JOURNAL_PATH: Action.CERTIFICATE_JOURNAL_VIEW,
    ADMISSION_JOURNAL_PATH: Action.ADMISSION_JOURNAL_VIEW,
}

# (roles that see the link, link), shown after the schedule pages.
_LINKS: tuple[tuple[frozenset[Role], NavLink], ...] = (
    (
        roles_for(Action.CERTIFICATE_APPROVE),
        NavLink(APPROVALS_PATH, "Согласование справок", "Проверить результаты и согласовать или вернуть", "Допуск"),
    ),
    (
        roles_for(Action.CONCLUSION_ISSUE),
        NavLink(ADMISSIONS_PATH, "Решения о допуске", "Согласованные справки и решение по ним", "Допуск"),
    ),
    (
        roles_for(Action.CERTIFICATE_JOURNAL_VIEW),
        NavLink(CERTIFICATE_JOURNAL_PATH, "Журнал справок", "Выданные справки за период", "Журналы"),
    ),
    (
        roles_for(Action.ADMISSION_JOURNAL_VIEW),
        NavLink(ADMISSION_JOURNAL_PATH, "Журнал допусков", "Решения о допуске за период", "Журналы"),
    ),
    (
        ATHLETE_LIST_ROLES,
        NavLink(ATHLETES_PATH, "Спортсмены", "Список спортсменов и их карточки", _ACCOUNT_GROUP),
    ),
    (
        roles_for(Action.ATHLETE_REGISTER),
        NavLink(
            "/cabinet/athletes/new",
            "Зарегистрировать спортсмена",
            "Аккаунт, личные данные и номер бумажного согласия",
            _ACCOUNT_GROUP,
        ),
    ),
    (
        roles_for(Action.USER_CREATE),
        NavLink("/cabinet/users/new", "Создать пользователя", "Сотрудник медцентра или тренер", _ACCOUNT_GROUP),
    ),
    (
        roles_for(Action.ROSTER_MANAGE),
        NavLink(TEAM_PATH, "Моя группа", "Список своих спортсменов и загрузка из файла", "Команда"),
    ),
    (
        frozenset({Role.ATHLETE}),
        NavLink(APPLICATION_PATH, "Анкета и согласие", "Анкета для печати и подписи", "Документы"),
    ),
    (
        roles_for(Action.AUDIT_VIEW),
        NavLink(AUDIT_PATH, "Журнал действий", "Кто и когда смотрел и менял карточки", "Контроль"),
    ),
)

# The same page reads differently for each role: href -> role -> (label, note). Notes: one sentence, no period.
_SLOTS_MANAGE = ("Слоты врачей", "Слоты любого врача: добавить, закрыть, открыть")
_SCHEDULE_LINKS: dict[str, dict[Role, tuple[str, str]]] = {
    ROUTE_PATH: {Role.ATHLETE: ("Маршрут", "Шаги обследования и запись на них")},
    PATIENTS_PATH: {Role.DOCTOR: ("Мои пациенты", "Записанные к вам и внесение результатов")},
    SCHEDULE_PATH: {
        Role.REGISTRAR: ("Расписание и запись", "Свободные слоты и запись спортсмена на приём"),
        Role.ADMIN: ("Расписание и запись", "Свободные слоты и запись спортсмена на приём"),
        Role.DOCTOR: ("Свободные слоты", "Расписание приёмов всех врачей"),
    },
    APPOINTMENTS_PATH: {
        Role.ATHLETE: ("Моя запись", "Предстоящие приёмы, история и отмена записи"),
        Role.REGISTRAR: ("Очередь и приход", "Записи на день, отметка прихода и неявки"),
        Role.ADMIN: ("Очередь и приход", "Записи на день и отмена записей"),
    },
    SLOTS_PATH: {
        Role.ADMIN: _SLOTS_MANAGE,
        Role.REGISTRAR: _SLOTS_MANAGE,
        Role.DOCTOR: ("Моё расписание", "Ваши слоты и записавшиеся, только просмотр"),
    },
    LAB_PATH: {Role.REGISTRAR: ("Анализы", "Показатели по шифру пробирки")},
}


def nav_links(user: User | None) -> list[NavLink]:
    """Working sections the user may open; sign-in, password and sign-out live in the templates."""
    if user is None:
        return []
    links = [
        NavLink(href, *labels[user.role], _APPOINTMENT_GROUP)
        for href, labels in _SCHEDULE_LINKS.items()
        if user.role in labels and user.role in roles_for(PAGE_ACTIONS[href])
    ]
    links += [link for roles, link in _LINKS if user.role in roles]
    return links
