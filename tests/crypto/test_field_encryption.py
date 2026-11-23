"""Field encryption: what is stored, tamper detection, start-up without keys."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.crypto import DecryptionError
from app.core.rbac import Role
from app.models.user import AthleteProfile, User


async def test_A3_birth_date_and_phone_are_stored_encrypted_and_randomized(make_user, sql, db):
    first = await make_user(Role.ATHLETE, birth_date=date(2003, 5, 17))
    second = await make_user(Role.ATHLETE, birth_date=date(2003, 5, 17))

    rows = await sql(
        "SELECT u.phone, p.birth_date FROM users u JOIN athlete_profiles p ON p.user_id = u.id WHERE u.id IN (:a, :b)",
        a=first.id,
        b=second.id,
    )

    assert len(rows) == 2
    for row in rows:
        assert row["phone"].startswith("v1:") and "79990000000" not in row["phone"]
        assert row["birth_date"].startswith("v1:") and "2003-05-17" not in row["birth_date"]
    assert rows[0]["birth_date"] != rows[1]["birth_date"]
    assert rows[0]["phone"] != rows[1]["phone"]
    assert (await db.get(AthleteProfile, first.id)).birth_date == date(2003, 5, 17)


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE users SET phone = left(phone, 10) || CASE substr(phone, 11, 1) WHEN 'A' THEN 'B' ELSE 'A' END "
        "|| substr(phone, 12) WHERE id = :id",
        # a genuine ciphertext of another column
        "UPDATE users SET phone = (SELECT birth_date FROM athlete_profiles WHERE user_id = :id) WHERE id = :id",
    ],
    ids=["altered_byte", "moved_from_other_column"],
)
async def test_A5_tampered_ciphertext_raises_instead_of_returning_data(make_user, sql, db, tamper):
    athlete = await make_user(Role.ATHLETE)
    await sql(tamper, id=athlete.id)

    with pytest.raises(DecryptionError):
        await db.get(User, athlete.id)


@pytest.mark.parametrize("name", ["FIELD_ENCRYPTION_KEYS", "FINGERPRINT_KEY"])
def test_A6_settings_refuse_to_load_without_a_key_when_debug_is_off(monkeypatch, name):
    monkeypatch.delenv(name)

    with pytest.raises(ValidationError, match=f"{name} is required"):
        Settings(_env_file=None, debug=False)
