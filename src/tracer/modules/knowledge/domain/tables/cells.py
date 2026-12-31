"""Reading a cell: numbers, dates and digits as they are written around the world.

    1.234,50   1,234.50   1 234,50   1'234.50   12,34,567.50 (lakh)   100-   (100)
    04.01.2027   1/4/2027   2027-01-04   20270104   2027年1月4日   4-Jan-27   4 Ocak 2027

What a separator or an order of day and month means is decided for a whole column (``decimal_of``,
``order_of``): one value alone can be ambiguous, and guessing per value would read half a column one
way and half the other.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from itertools import permutations
from typing import Final

from tracer.modules.knowledge.domain.tables.words import MONTHS
from tracer.shared.errors import InvalidValueError

type Cell = str | int | float | bool | date | datetime | None

DECIMALS: Final = (".", ",")
ORDERS: Final = ("DMY", "MDY", "YMD")

_SPACES: Final = re.compile(r"[\s'\u2019\u00a0\u202f]+")
_NUMBER: Final = {
    d.strip("[]"): re.compile(
        # plain, or grouped by thousands (or lakhs), or without a leading zero
        rf"\d+(?:{d}\d*)?|\d{{1,3}}(?:{g}\d{{2,3}})*{g}\d{{3}}(?:{d}\d*)?|{d}\d+"
    )
    for d, g in (("[.]", ","), (",", "[.]"))
}
# "Rs. 100", "100 EUR"
_AROUND: Final = re.compile(r"^(?:[^\W\d_]{1,2}\.)?[^\d.,()+-]*|[^\d.,()+-]*$")
_PARTS: Final = re.compile(
    r"(?P<a>\d{1,4})\s*[-./\s年]\s*(?P<b>\d{1,2}|[^\W\d_]{3,}\.?)\s*[-./\s月,]\s*(?P<c>\d{1,4})\s*日?"
    r"(?P<rest>.*)"
)
_MONTH_FIRST: Final = re.compile(r"([^\W\d_]{3,}\.?)\s+(\d{1,2}),?\s+(\d{4})(.*)")
_ISO_MOMENT: Final = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d.*")
_TIME: Final = re.compile(
    r"[\sT,]*(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*([AaPp]\.?[Mm]\.?)?\s*Z?"
)


def text(cell: Cell) -> str:
    """As a person sees it. Spreadsheets store 4500012345 as 4500012345.0."""
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    if isinstance(cell, datetime):
        return cell.date().isoformat() if cell.time() == time() else cell.isoformat(" ")
    return str(cell).strip()


def _latin(value: str) -> str:
    """Any script's digits, and full-width characters, as 0-9."""
    value = unicodedata.normalize("NFKC", value).replace("\u066b", ".").replace("\u066c", ",")
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in value)


def _either_way[T](
    cell: Cell, ways: tuple[str, ...], read: Callable[[Cell, str | None], T], what: str
) -> T:
    """Nobody has said how this is written: fine as long as it makes no difference."""
    found: dict[str, T] = {}
    for way in ways:
        try:
            found[way] = read(cell, way)
        except InvalidValueError as error:
            problem = error
    if not found:
        raise problem
    if len(different := list(dict.fromkeys(map(str, found.values())))) > 1:
        raise InvalidValueError(
            f"“{text(cell)[:40]}” can be {different[0]} or {different[1]}: say {what}"
        )
    return next(iter(found.values()))


def number(cell: Cell, decimal: str | None) -> Decimal:
    if decimal is None:
        return _either_way(cell, DECIMALS, number, "which sign is the decimal one")
    if isinstance(cell, bool | date):
        raise InvalidValueError(f"“{text(cell)}” is not a number")
    if isinstance(cell, int | float):
        return Decimal(str(cell))
    raw = text(cell)
    plain = _AROUND.sub("", _SPACES.sub("", _latin(raw)))
    negative = plain.startswith("-") or plain.endswith("-") or (plain[:1], plain[-1:]) == ("(", ")")
    if negative or plain.startswith("+"):
        plain = plain[1:-1] if plain[0] == "(" else plain[:-1] if plain[-1] == "-" else plain[1:]
    if not _NUMBER[decimal].fullmatch(plain):
        raise InvalidValueError(f"“{raw[:40]}” is not a number")
    grouping = "." if decimal == "," else ","
    value = Decimal(plain.replace(grouping, "").replace(",", "."))
    return -value if negative else value


@dataclass(frozen=True, slots=True)
class Reading:
    """How a column is read, and whether its own values leave no other way."""

    way: str | None  # None: every value is the same in every way
    example: str | None = None  # a value that another way reads differently
    other: str | None = None  # that other way


def _the_way(
    cells: Iterable[Cell], ways: tuple[str, ...], read: Callable[[Cell, str | None], object]
) -> Reading:
    """The way that reads most of the values, and a value that another way, which reads as many,
    reads differently."""
    read_by = dict.fromkeys(ways, 0)
    ambiguous: dict[tuple[str, str], str] = {}
    for cell in cells:
        if not isinstance(cell, str) or not cell.strip():
            continue
        results = {}
        for way in ways:
            try:
                results[way] = read(cell, way)
                read_by[way] += 1
            except InvalidValueError:
                continue
        for a, b in permutations(results, 2):
            if results[a] != results[b]:
                ambiguous.setdefault((a, b), cell.strip())
    best = max(ways, key=lambda way: read_by[way])
    for rival in ways:
        if read_by[rival] == read_by[best] and (best, rival) in ambiguous:
            return Reading(best, ambiguous[best, rival], rival)
    settled = any(read_by[way] < read_by[best] for way in ways)
    return Reading(best if settled else None)


def decimal_of(cells: Iterable[Cell]) -> Reading:
    found = _the_way(cells, DECIMALS, number)
    if found.way and found.example and found.other:
        # "1.250": three digits behind the sign are thousands more often than thousandths.
        rare, usual = sorted((found.way, found.other), key=lambda w: number(found.example, w))
        return Reading(usual, found.example, rare)
    return found


def order_of(cells: Iterable[Cell]) -> Reading:
    return _the_way(cells, ORDERS, moment)


def moment(cell: Cell, order: str | None) -> date | datetime:
    """A day, or a moment if a time is given. Without a time zone: the reader knows whose."""
    if order is None:
        return _either_way(cell, ORDERS, moment, "whether the day or the month comes first")
    if isinstance(cell, date):  # a datetime is a date too
        return cell.date() if isinstance(cell, datetime) and cell.time() == time() else cell
    raw = text(cell)
    value = _latin(raw)
    try:
        if re.fullmatch(r"(19|20)\d{6}", value):
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
        if _ISO_MOMENT.fullmatch(value):
            return datetime.fromisoformat(value)
        value = _MONTH_FIRST.sub(r"\2 \1 \3\4", value)  # January 4, 2027
        if found := _PARTS.fullmatch(value):
            day = _day(found["a"], found["b"], found["c"], order)
            return day if not found["rest"].strip() else _at(day, found["rest"])
    except ValueError:
        pass
    raise InvalidValueError(f"“{raw[:40]}” is not a date")


def _day(a: str, b: str, c: str, order: str) -> date:
    if not b.isdigit():
        name = folded(b)
        number_of = MONTHS.get(name[:4]) or MONTHS.get(name[:3])
        if number_of is None:
            raise ValueError(b)
        year, of_month = (a, c) if len(a) == 4 else (c, a)
        return date(_year(year), number_of, int(of_month))
    if len(a) == 4:
        return date(int(a), int(b), int(c))
    if order == "YMD":
        if len(c) == 4:
            raise ValueError(c)
        return date(_year(a), int(b), int(c))
    day, month = (a, b) if order == "DMY" else (b, a)
    return date(_year(c), int(month), int(day))


def _at(day: date, rest: str) -> datetime:
    found = _TIME.fullmatch(rest)
    if found is None:
        raise ValueError(rest)
    hour = int(found[1])
    if half := found[4]:
        hour = hour % 12 + (12 if half[0] in "Pp" else 0)
    return datetime.combine(day, time(hour, int(found[2]), int(found[3] or 0)))


def _year(value: str) -> int:
    if len(value) not in (2, 4):
        raise ValueError(value)
    return int(value) + (2000 if len(value) == 2 else 0)


def folded(value: str) -> str:
    """Lower case without accents (and Turkish dotless i): "FÉV." and "fev" are the same month."""
    apart = unicodedata.normalize("NFKD", value.casefold().replace("\u0131", "i"))
    return "".join(c for c in apart if c.isalnum())
