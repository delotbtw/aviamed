"""Coach's list from a spreadsheet: errors by row, limits of the file."""

import io
import os
import zipfile
from datetime import date

import pytest
from openpyxl import Workbook

from app.roster.xlsx import FILE_TOO_BIG, HEADERS, PART_TOO_BIG, TOO_MANY_ROWS

IMPORT = "/cabinet/team/import"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook(rows: list[list]) -> bytes:
    book = Workbook()
    book.active.append(list(HEADERS))
    for row in rows:
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def padded(content: bytes, size: int) -> bytes:
    """A still readable workbook of more than `size` bytes."""
    buffer = io.BytesIO(content)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_STORED) as archive:
        archive.writestr("padding.bin", os.urandom(size))
    return buffer.getvalue()


def bloated(content: bytes, part: str, size: int) -> bytes:
    """The same workbook with one part inflated far beyond what its compressed size suggests."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as source, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            target.writestr(name, source.read(name) + (b" " * size if name == part else b""))
    return buffer.getvalue()


def people(count: int) -> list[list]:
    return [["Образцов", f"Номер{i}", None, date(2004, 1, 1), "Г-1"] for i in range(count)]


async def upload(client, content: bytes):
    return await client.post(IMPORT, files={"file": ("team.xlsx", content, XLSX_TYPE)})


async def test_A13_bad_rows_are_reported_and_good_rows_are_saved(client, coach, web_session, sql):
    rows = [
        ["Первый", "Иван", None, "05.03.2004", 101],  # row 2: good
        ["Второй", None, None, "05.03.2004", None],  # row 3: no first name
        ["Третий", "Пётр", None, "31.02.2004", None],  # row 4: no such date
        ["Четвёртый", "Олег", '=HYPERLINK("http://example.com")', "05.03.2004", None],  # row 5: formula
        ["Первый", "Иван", None, "05.03.2004", None],  # row 6: duplicate of row 2
        ["Шестой", "Яков", None, date(2003, 7, 1), None],  # row 7: good
    ]
    web_session(client, coach)

    resp = await upload(client, workbook(rows))

    assert resp.status_code == 200
    assert "Добавлено: 2" in resp.text
    for number in (3, 4, 5, 6):
        assert f"строка {number}:" in resp.text, number
    assert "строка 2:" not in resp.text and "строка 7:" not in resp.text
    assert "формулы не принимаются" in resp.text
    stored = await sql("SELECT last_name, coach_id FROM coach_roster ORDER BY id")
    assert stored == [{"last_name": n, "coach_id": coach.id} for n in ("Первый", "Шестой")]


@pytest.mark.parametrize(
    ("content", "status", "message", "saved"),
    [
        (lambda: workbook(people(200)), 200, "Добавлено: 200", 200),
        (lambda: workbook(people(201)), 422, TOO_MANY_ROWS, 0),
        (lambda: padded(workbook(people(1)), 513 * 1024), 422, FILE_TOO_BIG, 0),
        (lambda: bloated(workbook(people(1)), "xl/styles.xml", 300 * 1024), 422, PART_TOO_BIG, 0),
    ],
    ids=["200_rows_accepted", "201_rows", "over_512_kb", "inflated_styles"],
)
async def test_A13_file_over_a_limit_is_rejected_as_a_whole(
    client, coach, web_session, sql, content, status, message, saved
):
    web_session(client, coach)

    resp = await upload(client, content())

    assert resp.status_code == status and message in resp.text
    [row] = await sql("SELECT count(*) AS n FROM coach_roster")
    assert row["n"] == saved
