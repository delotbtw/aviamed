"""Form data of the self-registration and coach list pages. All people are fictional."""

from tests.helpers import STRONG_PASSWORD


def register_form(sport_id: int, **extra: str) -> dict[str, str]:
    base = {
        "email": "newcomer@example.com",
        "password": STRONG_PASSWORD,
        "last_name": "Пробный",
        "first_name": "Тимур",
        "birth_date": "17.04.1999",
        "sex": "male",
        "sport_id": str(sport_id),
        "consent": "on",
    }
    return {**base, **extra}


def roster_row(**extra: str) -> dict[str, str]:
    return {"last_name": "Пробный", "first_name": "Тимур", "birth_date": "17.04.1999", **extra}
