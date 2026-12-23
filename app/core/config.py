import base64
import hashlib
from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32
FIELD_KEY_BYTES = 32


def _dev_key(purpose: str) -> str:
    """Public, predictable key for DEBUG runs only."""
    return base64.b64encode(hashlib.sha256(f"medcenter-dev-{purpose}".encode()).digest()).decode()


def _decode_key(name: str, encoded: str) -> bytes:
    try:
        key = base64.b64decode(encoded, validate=True)
    except ValueError:
        key = b""
    if len(key) != FIELD_KEY_BYTES:
        raise ValueError(f"{name} must be base64 of {FIELD_KEY_BYTES} bytes (generate: openssl rand -base64 32)")
    return key


def _parse_encryption_keys(raw: str) -> dict[int, bytes]:
    keys: dict[int, bytes] = {}
    for item in raw.split(","):
        version, separator, encoded = item.strip().partition(":")
        if not (separator and version.isascii() and version.isdigit()) or int(version) in keys:
            raise ValueError("FIELD_ENCRYPTION_KEYS must look like '1:<key>[,2:<key>]' with distinct numeric versions")
        keys[int(version)] = _decode_key("FIELD_ENCRYPTION_KEYS", encoded)
    return keys


class Settings(BaseSettings):
    # Validation errors must not echo the input: it holds the secrets.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    app_name: str = "Med Center"
    debug: bool = False

    database_url: str = "postgresql+asyncpg://medcenter:medcenter@localhost:5432/medcenter"
    redis_url: str = "redis://localhost:6379/0"

    # Secrets: no defaults that are safe to use in production, override via env.
    secret_key: str = "change-me"
    jwt_algorithm: str = "HS256"
    access_token_ttl_min: int = 15
    refresh_token_ttl_days: int = 7

    # Field encryption: "<version>:<base64 key>[,...]", the highest version writes, all of them read.
    field_encryption_keys: SecretStr = SecretStr("")
    fingerprint_key: SecretStr = SecretStr("")

    mai_login: Literal["off", "demo"] = "off"
    # Passwordless view-only entry from the landing page into the demo accounts.
    guest_view: Literal["off", "demo"] = "off"

    # Examination route opened for a new case: the short one or the full one.
    route_program: Literal["short", "umo"] = "short"

    login_max_attempts: int = 5
    login_window_s: int = 900
    login_max_attempts_ip: int = 20

    # Per-IP limits of public actions; students behind one Wi-Fi share an address.
    public_limit_window_s: int = Field(900, ge=1)
    register_max_attempts_ip: int = Field(20, ge=1)
    mai_demo_max_attempts_ip: int = Field(60, ge=1)

    # Schedule: storage is UTC, display and input use `schedule_timezone`.
    schedule_timezone: str = "Europe/Moscow"
    schedule_horizon_days: int = Field(60, ge=1)
    slot_min_minutes: int = Field(10, ge=1)
    slot_max_minutes: int = Field(240, ge=1)
    batch_max_slots: int = Field(50, ge=1)
    batch_max_window_hours: int = Field(12, ge=1)
    plan_max_slots: int = Field(500, ge=1)  # per multi-week schedule
    max_active_appointments: int = Field(20, ge=1)
    schedule_lock_timeout_ms: int = Field(5000, ge=1)  # 0 would mean "wait forever"

    # Medical organization details for the conclusion PDF header (docs/04 section 3).
    org_name: str = ""
    org_address: str = ""
    org_ogrn: str = ""

    @model_validator(mode="after")
    def _production_secret(self) -> Self:
        if not self.debug and (len(self.secret_key) < MIN_SECRET_LENGTH or "change-me" in self.secret_key.lower()):
            raise ValueError(
                f"SECRET_KEY must be at least {MIN_SECRET_LENGTH} characters and must not contain 'change-me' "
                "when DEBUG is off (generate one: python -c 'import secrets; print(secrets.token_urlsafe(48))')"
            )
        return self

    @model_validator(mode="after")
    def _field_keys(self) -> Self:
        if self.debug:
            if not self.field_encryption_keys.get_secret_value():
                self.field_encryption_keys = SecretStr(f"1:{_dev_key('field')}")
            if not self.fingerprint_key.get_secret_value():
                self.fingerprint_key = SecretStr(_dev_key("fingerprint"))
        for name, value in (
            ("FIELD_ENCRYPTION_KEYS", self.field_encryption_keys),
            ("FINGERPRINT_KEY", self.fingerprint_key),
        ):
            if not value.get_secret_value():
                raise ValueError(f"{name} is required when DEBUG is off (run: make env)")
        keys = [*self.encryption_keys.values(), self.fingerprint_secret]
        if not self.debug:
            secret = self.secret_key.encode()
            if len(set(keys)) != len(keys) or any(secret in (key, base64.b64encode(key)) for key in keys):
                raise ValueError("FIELD_ENCRYPTION_KEYS, FINGERPRINT_KEY and SECRET_KEY must all differ")
        return self

    @property
    def encryption_keys(self) -> dict[int, bytes]:
        return _parse_encryption_keys(self.field_encryption_keys.get_secret_value())

    @property
    def fingerprint_secret(self) -> bytes:
        return _decode_key("FINGERPRINT_KEY", self.fingerprint_key.get_secret_value())

    @model_validator(mode="after")
    def _slot_length_range(self) -> Self:
        if self.slot_min_minutes > self.slot_max_minutes:
            raise ValueError("slot_min_minutes must not exceed slot_max_minutes")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
