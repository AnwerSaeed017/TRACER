"""Files as spreadsheets and business systems write them: Excel, OpenDocument, and text with any
separator and encoding. Titles above the table are skipped."""

import csv
import io
import zipfile
from datetime import date, datetime
from typing import Any, Final

from python_calamine import CalamineError, CalamineWorkbook

from tracer.modules.knowledge.application.table_translation import TableFile
from tracer.modules.knowledge.domain.tables.cells import Cell, text
from tracer.modules.knowledge.domain.tables.mapping import recognised
from tracer.shared.errors import InvalidValueError

SPREADSHEET: Final = "application/vnd.ms-excel"
MAX_LINES: Final = 100_000
MAX_COLUMNS: Final = 300
MAX_UNPACKED_BYTES: Final = 400 * 1024 * 1024
HEADER_WITHIN: Final = 30  # lines from the top
SEPARATORS: Final = ",;\t|"
# UTF-8 fails loudly on anything else. The others never fail, so what the text looks like decides.
_FALLBACKS: Final = ("cp1252", "cp1254", "cp1250", "cp1251", "cp932", "gb18030")
# Where Turkish and Polish have letters of their own.
_RARE: Final = "\u00fe\u00de\u00f0\u00d0\u00fd\u00dd\u0153\u0152\u00e6\u00c6"
_OLE: Final = b"\xd0\xcf\x11\xe0"  # .xls


class SpreadsheetReader:
    def read(self, content: bytes) -> TableFile:
        spreadsheet = content.startswith((b"PK", _OLE))
        rows = _workbook(content) if spreadsheet else _separated(_decoded(content))
        top = _header(rows)
        width = max((i + 1 for row in rows[top:] for i, c in enumerate(row) if text(c)), default=0)
        if width == 0 or len(rows) <= top + 1:
            raise InvalidValueError(
                "this file has no table: a line with column names and lines below"
            )
        if width > MAX_COLUMNS or len(rows) - top > MAX_LINES:
            raise InvalidValueError(f"at most {MAX_LINES} lines and {MAX_COLUMNS} columns are read")
        return TableFile(
            columns=_names(rows[top], width),
            lines=tuple(tuple(row[:width]) for row in rows[top + 1 :]),
            first_line=top + 2,
            media_type=SPREADSHEET if spreadsheet else "text/csv",
        )


def _workbook(content: bytes) -> list[list[Cell]]:
    if content.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                unpacked = sum(entry.file_size for entry in archive.infolist())
        except zipfile.BadZipFile:
            raise InvalidValueError("this spreadsheet is damaged") from None
        if unpacked > MAX_UNPACKED_BYTES:
            raise InvalidValueError("this spreadsheet is too large when unpacked")
    try:
        book = CalamineWorkbook.from_filelike(io.BytesIO(content))
        # The first sheet with something in it.
        for name in book.sheet_names:
            rows = book.get_sheet_by_name(name, load_merged_cells=False).to_python(
                skip_empty_area=False
            )
            if any(text(_cell(c)) for row in rows for c in row):
                return [[_cell(c) for c in row] for row in rows]
    except CalamineError:
        raise InvalidValueError("this file cannot be read as a spreadsheet") from None
    raise InvalidValueError("this spreadsheet is empty")


def _cell(value: Any) -> Cell:
    return value if isinstance(value, str | int | float | date | datetime) else None


def _decoded(content: bytes) -> str:
    for mark, encoding in ((b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if content.startswith(mark):
            return content.decode(encoding, errors="replace")
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    return max((content.decode(e, errors="replace") for e in _FALLBACKS), key=_plausible)


def _plausible(value: str) -> tuple[int, float]:
    """The right encoding makes words of the first lines. If they have no accents, the wrong one
    shows in the rest: signs, half-width kana, rare letters and Chinese characters where there
    should be ordinary letters."""
    top = " ".join(value[:20_000].splitlines()[:HEADER_WITHIN])
    head = value[:20_000]
    strange = sum(
        1.0
        if not c.isalpha() or "\uff61" <= c <= "\uff9f" or c in _RARE
        else 0.02
        if "\u4e00" <= c <= "\u9fff"
        else 0.0
        for c in head
        if c > "\u007f"
    )
    return recognised(top), -strange / max(len(head), 1)


def _separated(value: str) -> list[list[Cell]]:
    """The separator that gives most lines the same number of columns, more than one if possible."""
    sample = value.splitlines()[:200]

    def regular(separator: str) -> tuple[int, int]:
        widths = [len(row) for row in csv.reader(sample, delimiter=separator)]
        usual = max(set(widths), key=lambda w: (w > 1) * widths.count(w), default=1)
        return (usual > 1) * widths.count(usual), usual

    separator = max(SEPARATORS, key=regular)
    csv.field_size_limit(1_000_000)
    try:
        return [
            list(row) for row in csv.reader(io.StringIO(value, newline=""), delimiter=separator)
        ]
    except csv.Error as error:
        raise InvalidValueError(f"this file cannot be read as a table: {error}") from None


def _header(rows: list[list[Cell]]) -> int:
    """The first line that is as full as the table gets, and only words."""
    head = rows[:HEADER_WITHIN]
    filled = [sum(bool(text(c)) for c in row) for row in head]
    most = max(filled, default=0)
    for i, row in enumerate(head):
        if filled[i] >= max(1, 0.6 * most) and all(isinstance(c, str) for c in row if text(c)):
            return i
    return 0


def _names(header: list[Cell], width: int) -> tuple[str, ...]:
    """Every column gets a name of its own."""
    names: list[str] = []
    for i in range(width):
        name = " ".join(text(header[i]).split()) if i < len(header) else ""
        name = name[:100] or f"Column {i + 1}"
        number, unique = 2, name
        while unique in names:
            number, unique = number + 1, f"{name} ({number})"
        names.append(unique)
    return tuple(names)
