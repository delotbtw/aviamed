"""Column types. `Encrypted` keeps a value encrypted in the database and typed in Python."""

import json
import operator
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from functools import cache
from types import NoneType
from typing import Any

from sqlalchemy import Column, Text, TypeDecorator
from sqlalchemy.sql import operators
from sqlalchemy.sql.elements import Null

from app.core.crypto import decrypt, encrypt


@dataclass(frozen=True)
class Codec[T]:
    """Conversion between a Python value and the plaintext that gets encrypted."""

    encode: Callable[[T], str]
    decode: Callable[[str], T]


def _encode_int(value: int) -> str:
    return str(operator.index(value))


def _encode_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


str_codec: Codec[str] = Codec(str, str)
date_codec: Codec[date] = Codec(date.isoformat, date.fromisoformat)
int_codec: Codec[int] = Codec(_encode_int, int)
decimal_codec: Codec[Decimal] = Codec(str, Decimal)
json_codec: Codec[Any] = Codec(_encode_json, json.loads)


@cache
def enum_codec[E: Enum](enum_cls: type[E]) -> Codec[E]:
    """Stores the member's value, like `enum_col`; a value outside the enum is rejected on write."""
    return Codec(lambda member: str(enum_cls(member).value), enum_cls)


class Encrypted(TypeDecorator):
    """TEXT column holding ciphertext bound to `label` ("table.column"); NULL stays NULL.

    Every encryption is randomized, so the database cannot compare, search or sort these values:
    only `IS NULL` / `IS NOT NULL` are allowed.
    """

    impl = Text
    cache_ok = True

    class comparator_factory(TypeDecorator.Comparator):
        def operate(self, op, *other, **kwargs):
            null_check = op in (operators.is_, operators.is_not) and isinstance(other[0], NoneType | Null)
            # SQLAlchemy itself compares Column objects with `==` (dict and list lookups); no value is involved.
            column_lookup = op in (operators.eq, operators.ne) and isinstance(other[0], Column)
            if not (null_check or column_lookup):
                _refuse(op)
            return super().operate(op, *other, **kwargs)

        def reverse_operate(self, op, other, **kwargs):
            _refuse(op)

    def __init__(self, label: str, codec: Codec) -> None:
        super().__init__()
        self.label = label
        self.codec = codec

    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        return None if value is None else encrypt(self.codec.encode(value), self.label)

    def process_result_value(self, value: str | None, dialect: Any) -> Any:
        return None if value is None else self.codec.decode(decrypt(value, self.label))


def _refuse(op: Any) -> None:
    name = getattr(op, "__name__", str(op))
    raise TypeError(f"encrypted columns support only is_(None) / is_not(None) in SQL, not {name!r}")
