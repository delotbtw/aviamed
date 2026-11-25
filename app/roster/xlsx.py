"""The .xlsx side of the coach's list: the empty template and reading an uploaded file.

An upload is untrusted: sizes are limited before anything is parsed, the walk over the sheet is bounded,
formulas are never evaluated and every failure of the reader becomes InvalidInput.
"""

import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from pydantic import ValidationError

from app.core.exceptions import DomainError, InvalidInput
from app.roster.schemas import RosterRowCreate, RowError

HEADERS = ("Фамилия", "Имя", "Отчество", "Дата рождения", "Группа")
_FIELDS = ("last_name", "first_name", "middle_name", "birth_date", "study_group")

MAX_FILE_BYTES = 512 * 1024
MAX_UNZIPPED_BYTES = 10 * 1024 * 1024
# The reader builds objects from every part, so a small file with a huge part costs gigabytes of memory.
MAX_SHEET_BYTES = 2 * 1024 * 1024
MAX_PART_BYTES = 256 * 1024
_SHEET_PARTS = "xl/worksheets/"
_UNREAD_PARTS = "xl/media/"
MAX_DATA_ROWS = 200
# How far down the sheet is looked at: empty rows between data are allowed, a million of them is not.
MAX_SCANNED_ROW = 10_000
_CHUNK = 64 * 1024
_DATE_TEXT = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}")

NOT_XLSX = "Нужен файл в формате .xlsx"
FILE_TOO_BIG = f"Файл больше {MAX_FILE_BYTES // 1024} КБ"
UNZIPPED_TOO_BIG = f"Содержимое файла больше {MAX_UNZIPPED_BYTES // 1024 // 1024} МБ"
PART_TOO_BIG = "Файл слишком сложный: перенесите список в скачанный шаблон"
BROKEN_FILE = "Файл не читается: он повреждён или это не .xlsx"
WRONG_HEADER = f"Первая строка должна быть как в шаблоне: {', '.join(HEADERS)}"
TOO_MANY_ROWS = f"В файле больше {MAX_DATA_ROWS} строк, ничего не загружено"


@dataclass(frozen=True)
class ParsedFile:
    rows: list[tuple[int, RosterRowCreate]]
    errors: list[RowError]


def template() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Список"
    sheet.append(HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for column, width in zip("ABCDE", (22, 18, 22, 18, 14), strict=True):
        sheet.column_dimensions[column].width = width
    sheet.column_dimensions["D"].number_format = "DD.MM.YYYY"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def parse(filename: str, content: bytes) -> ParsedFile:
    """CPU-bound and synchronous: call it off the event loop and outside of row locks."""
    if not filename.lower().endswith(".xlsx"):
        raise InvalidInput(NOT_XLSX)
    if len(content) > MAX_FILE_BYTES:
        raise InvalidInput(FILE_TOO_BIG)
    try:
        return _read_sheet(_unpack(content))
    except DomainError:
        raise
    except Exception:  # a crafted file can fail anywhere inside the reader; the details may quote cell values
        raise InvalidInput(BROKEN_FILE) from None


def _unpack(content: bytes) -> BytesIO:
    """Repack the archive uncompressed, so the reader never inflates more than the directory declares."""
    repacked = BytesIO()
    with zipfile.ZipFile(BytesIO(content)) as source, zipfile.ZipFile(repacked, "w", zipfile.ZIP_STORED) as target:
        entries = source.infolist()
        if sum(entry.file_size for entry in entries) > MAX_UNZIPPED_BYTES:
            raise InvalidInput(UNZIPPED_TOO_BIG)
        if any(entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for entry in entries):
            raise InvalidInput(BROKEN_FILE)
        entries = [entry for entry in entries if not entry.filename.startswith(_UNREAD_PARTS)]
        if any(entry.file_size > _part_limit(entry.filename) for entry in entries):
            raise InvalidInput(PART_TOO_BIG)
        for entry in entries:
            with source.open(entry) as stream:
                target.writestr(entry.filename, b"".join(iter(lambda: stream.read(_CHUNK), b"")))
    repacked.seek(0)
    return repacked


def _part_limit(name: str) -> int:
    return MAX_SHEET_BYTES if name.startswith(_SHEET_PARTS) else MAX_PART_BYTES


def _read_sheet(archive: BytesIO) -> ParsedFile:
    workbook = load_workbook(archive, read_only=True, data_only=False, keep_links=False)
    try:
        sheet = workbook.worksheets[0]
        lines = sheet.iter_rows(min_row=1, max_row=MAX_SCANNED_ROW, max_col=len(HEADERS))
        header = next(lines, ())
        if [str(cell.value or "").strip().casefold() for cell in header] != [name.casefold() for name in HEADERS]:
            raise InvalidInput(WRONG_HEADER)

        rows: list[tuple[int, RosterRowCreate]] = []
        errors: list[RowError] = []
        filled = 0
        for number, cells in enumerate(lines, start=2):
            if all(cell.value is None or str(cell.value).strip() == "" for cell in cells):
                continue
            filled += 1
            if filled > MAX_DATA_ROWS:
                raise InvalidInput(TOO_MANY_ROWS)
            try:
                rows.append((number, _row(cells)))
            except ValueError as error:
                errors.append(RowError(row=number, reason=_reason(error)))
        return ParsedFile(rows, errors)
    finally:
        workbook.close()


def _row(cells: tuple[Any, ...]) -> RosterRowCreate:
    values: dict[str, Any] = {}
    for header, field, cell in zip(HEADERS, _FIELDS, cells, strict=True):
        if cell.value is not None and cell.data_type == "f":
            raise ValueError(f"{header}: формулы не принимаются")
        if cell.value is not None and cell.data_type == "e":
            raise ValueError(f"{header}: ошибка в ячейке")
        values[field] = _date(cell.value) if field == "birth_date" else _string(cell.value, header, field)
    return RosterRowCreate.model_validate(values)


def _string(value: Any, header: str, field: str) -> str | None:
    if value is None:
        return "" if field in ("last_name", "first_name") else None
    if isinstance(value, str):
        return value
    # A study group is often typed as a bare number.
    if field == "study_group" and type(value) in (int, float) and value == int(value):
        return str(int(value))
    raise ValueError(f"{header}: нужен текст")


def _date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = value.strip() if isinstance(value, str) else ""
    if value is None or (isinstance(value, str) and not text):
        raise ValueError("Дата рождения: не заполнено")
    if _DATE_TEXT.fullmatch(text):
        try:
            return datetime.strptime(text, "%d.%m.%Y").date()
        except ValueError:
            pass
    raise ValueError("Дата рождения: нужна дата в виде ДД.ММ.ГГГГ")


def _reason(error: ValueError) -> str:
    """Never quotes the cell: the reason is built from the column name and our own message."""
    if not isinstance(error, ValidationError):
        return str(error)
    first = error.errors()[0]
    header = HEADERS[_FIELDS.index(first["loc"][0])]
    cause = first.get("ctx", {}).get("error")
    return f"{header}: {cause or 'неверное значение'}"
