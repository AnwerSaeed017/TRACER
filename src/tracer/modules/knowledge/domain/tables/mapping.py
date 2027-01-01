"""How one company's table is read, and a first proposal for it.

The mapping is the company's own data: which column is which field, what is the same on every line,
what its words for units and statuses mean, and how it writes numbers and dates. It is proposed from
the names of the columns and from what is in them, confirmed by a person, and saved.
"""

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from itertools import islice, product
from math import prod
from typing import Any, Final

from tracer.modules.knowledge.domain.tables.catalogue import TABLES, Field, Reads, Table
from tracer.modules.knowledge.domain.tables.cells import (
    DECIMALS,
    ORDERS,
    Cell,
    Reading,
    decimal_of,
    folded,
    moment,
    number,
    order_of,
    text,
)
from tracer.modules.knowledge.domain.tables.words import FIELDS, MEANINGS, STATUSES, UNITS
from tracer.shared.errors import InvalidValueError
from tracer.shared.quantity import unit_of_measure

SAMPLE: Final = 200  # lines looked at for a proposal
MAX_WORDS: Final = 200
UNLIKELY: Final = 0.2
SUBJECT: Final = 0.2  # what it counts that the columns speak of sales, in a list of sales orders
_SUBJECTS: Final = {
    "purchase_orders": "PURCHASE",
    "sales_orders": "SALE",
    "production_orders": "PRODUCTION",
    "reservations": "RESERVED",
    "recipes": "RECIPE",
}
_NUMBERS: Final = {Reads.QUANTITY, Reads.MONEY, Reads.DAYS, Reads.COUNT}
_UNIT_OF: Final = {folded(word): unit for unit, words in UNITS.items() for word in (unit, *words)}
_STATUS_OF: Final = {
    status: {folded(word) for word in (status, *words)} for status, words in STATUSES.items()
}
type _Meaning = frozenset[str]


def unit_called(word: str) -> str | None:
    """Our unit for a word as people write it: "Nos", "Stück", "kg"."""
    return _UNIT_OF.get(folded(word))


# Where a word begins in "VendorNo", "OnOrder" and "BOMId".
_JOINT: Final = re.compile(
    r"(?<=[a-z]{2})(?=[A-Z])|(?<=[A-Z][a-z])(?=[A-Z][a-z])|(?<=[A-Z]{2})(?=[A-Z][a-z]{2}|Id\b|No\b)"
)


def _words(value: str) -> str:
    """ "Vendor_No" and "VendorNo" -> "vendor no", "BOMId" -> "bom id" """
    apart = re.sub(_JOINT, " ", value)
    return " ".join(w for p in re.split(r"[\W_]+", apart) if (w := folded(p)))


def _meanings() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for meaning, words in MEANINGS.items():
        for word in words:
            found.setdefault(_words(word), []).append(meaning)
    return found


def _findable(word: str) -> str:
    """How a word is found inside a column's name; see ``MEANINGS``."""
    if not word.isascii() or len(word) > 4:
        return re.escape(word)
    return rf"\b{re.escape(word)}" + (r"\b" if len(word) < 4 else "")


_MEANINGS: Final = _meanings()
_WORD: Final = re.compile(
    "|".join(f"({_findable(w)})" for w in sorted(_MEANINGS, key=len, reverse=True))
)
_COMBINATIONS: Final = {
    name: [frozenset(c.split()) for c in combinations] for name, combinations in FIELDS.items()
}


@dataclass(frozen=True, slots=True, kw_only=True)
class TableMapping:
    columns: Mapping[str, str]  # field -> the name of its column
    constants: Mapping[str, str] = field(default_factory=dict)  # field -> the same on every line
    units: Mapping[str, str] = field(default_factory=dict)  # their word -> our unit
    statuses: Mapping[str, str] = field(default_factory=dict)  # their word -> our status
    # None: no file has shown it yet. What could be read in two ways is then asked for.
    decimal: str | None = None
    dates: str | None = None
    repeats: bool = False  # an empty cell of an order means: as on the line above
    complete: bool = True  # what the file does not mention any more is over

    def __post_init__(self) -> None:
        if self.decimal not in (*DECIMALS, None) or self.dates not in (*ORDERS, None):
            raise InvalidValueError("numbers are written with . or , and dates as DMY, MDY or YMD")
        if both := self.columns.keys() & self.constants.keys():
            raise InvalidValueError(f"{min(both)}: either a column or a fixed value, not both")
        for unit in self.units.values():
            unit_of_measure(unit)
        if max(len(self.units), len(self.statuses)) > MAX_WORDS:
            raise InvalidValueError(f"at most {MAX_WORDS} words can be explained")

    def problems(self, table: Table, columns: Collection[str]) -> list[str]:
        """Why this mapping cannot read a file with these columns."""
        found = []
        for name in (*self.columns, *self.constants):
            if table.field(name) is None:
                found.append(f"“{table.label}” has no field “{name}”")
        for f in table.fields:
            column = self.columns.get(f.name)
            if column is not None and column not in columns:
                found.append(f"the column “{column}” for “{f.label}” is not in this file")
            elif column is None and f.required and not self.constants.get(f.name):
                found.append(f"“{f.label}” is needed: choose its column or a value for all lines")
            if f.choices is not None and (wrong := set(self.statuses.values()) - f.choices.keys()):
                found.append(f"“{min(wrong)}” is not a status of “{table.label}”")
        return found

    def settled(
        self, table: Table, columns: Sequence[str], lines: Sequence[Sequence[Cell]]
    ) -> "TableMapping":
        """With the way of writing the values themselves leave no doubt about. What was said
        already stays; what they leave open stays open."""

        def way(reads: Collection[Reads], of: Callable[[Iterable[Cell]], Reading]) -> str | None:
            places = [
                columns.index(column)
                for name, column in self.columns.items()
                if (f := table.field(name)) and f.reads in reads and column in columns
            ]
            found = of(line[i] for line in lines for i in places if i < len(line))
            return None if found.example else found.way

        return replace(
            self,
            decimal=self.decimal or way(_NUMBERS, decimal_of),
            dates=self.dates or way({Reads.DATE}, order_of),
        )

    def unit_of(self, word: str) -> str | None:
        return self.units.get(word) or unit_called(word)

    def status_of(self, word: str, choices: Collection[str]) -> str | None:
        if known := self.statuses.get(word):
            return known
        found = [c for c in choices if folded(word) in _STATUS_OF[c]]
        return found[0] if len(found) == 1 else None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "TableMapping":
        try:
            return cls(**data)
        except TypeError as error:
            raise InvalidValueError(f"malformed mapping: {error}") from None


@dataclass(frozen=True, slots=True)
class Suggestion:
    """What somebody who knows the language reads in the column names. Weighed, not obeyed."""

    table: str
    columns: Mapping[str, str]  # field -> column


@dataclass(frozen=True, slots=True)
class Proposal:
    table: str
    mapping: TableMapping
    # What the file does not say for certain, so that a person looks at it.
    questions: tuple[str, ...]

    def complete(self, columns: Collection[str]) -> bool:
        """Nothing is needed any more, and no column is left over."""
        return not self.mapping.problems(TABLES[self.table], columns) and set(
            self.mapping.columns.values()
        ) == set(columns)


def propose(
    columns: Sequence[str],
    lines: Sequence[Sequence[Cell]],
    *,
    table: str | None = None,
    known: Mapping[str, Collection[str]] = {},  # type of thing -> codes known already
    currency: str | None = None,
    habits: Sequence[TableMapping] = (),  # how other tables of the same system are written
    suggestion: Suggestion | None = None,
) -> Proposal:
    """The most plausible table, unless given, and mapping. Compares every field with every
    column once: O(tables * fields * columns), on a sample of the lines."""
    sample = {
        column: [line[i] for line in islice(lines, SAMPLE) if i < len(line)]
        for i, column in enumerate(columns)
    }
    looks = {column: _Look.at(cells) for column, cells in sample.items()}
    best: tuple[float, str, dict[str, str]] | None = None
    for key in [table] if table else TABLES:
        suggested = suggestion.columns if suggestion and suggestion.table == key else {}
        matched = _match(TABLES[key], columns, looks, known, suggested)
        needed = [f.name for f in TABLES[key].fields if f.required]
        missing = sum(name not in matched for name in needed)
        value = sum(score for _, score in matched.values()) / len(columns) - missing / len(needed)
        if about := [
            m for c in columns for m in _SUBJECTS.values() if any(m in r for r in _readings(c))
        ]:
            value += SUBJECT * about.count(_SUBJECTS.get(key, "")) / len(about)
        if best is None or value > best[0]:
            best = value, key, {name: column for name, (column, _) in matched.items()}
    assert best is not None  # noqa: S101  # there is always a table
    _, key, chosen = best
    return _with_formats(TABLES[key], chosen, sample, currency, habits)


def _with_formats(
    table: Table,
    chosen: dict[str, str],
    sample: Mapping[str, list[Cell]],
    currency: str | None,
    habits: Sequence[TableMapping],
) -> Proposal:
    questions = []
    fields = {f.name: f for f in table.fields}

    def cells(reads: Collection[Reads]) -> list[Cell]:
        return [c for name, at in chosen.items() if fields[name].reads in reads for c in sample[at]]

    decimal, order = decimal_of(cells(_NUMBERS)), order_of(cells({Reads.DATE}))
    if decimal.way is None or decimal.example:
        habit = next((h.decimal for h in habits if h.decimal), None)
        decimal = Reading(habit) if habit else decimal
    if order.way is None or order.example:
        habit = next((h.dates for h in habits if h.dates), None)
        order = Reading(habit) if habit else order
    if shown := decimal.example:
        a, b = (f"{number(shown, w).normalize():f}" for w in (decimal.way, decimal.other))
        questions.append(f"“{shown}” can be {a} or {b}: check the decimal sign.")
    if shown := order.example:
        a, b = (f"{moment(shown, w):%d %B %Y}" for w in (order.way, order.other))
        questions.append(f"“{shown}” can be {a} or {b}: check the order of dates.")
    constants = {}
    if "currency" in fields and "currency" not in chosen and currency:
        constants["currency"] = currency
    head = next((at for n, at in chosen.items() if fields[n].heads and fields[n].required), None)
    first = [text(c) for c in sample.get(head or "", ())]
    repeats = bool(first and first[0] and not all(first))
    return Proposal(
        table.key,
        TableMapping(
            columns=chosen,
            constants=constants,
            decimal=decimal.way,
            dates=order.way,
            repeats=repeats,
        ),
        tuple(questions),
    )


def kinds_of(columns: Sequence[str], lines: Sequence[Sequence[Cell]]) -> dict[str, str]:
    """Column -> what kind of values it has: enough to know it by, without showing any value."""
    result = {}
    for i, column in enumerate(columns):
        look = _Look.at([line[i] for line in islice(lines, SAMPLE) if i < len(line)])
        result[column] = (
            "empty"
            if look.filled == 0
            else "dates"
            if look.dates >= 0.5
            else "units of measure"
            if look.units >= 0.5
            else "numbers"
            if look.numbers >= 0.5
            else "text or codes"
        ) + (", the same on every line" if len(look.different) == 1 < look.filled else "")
    return result


@dataclass(frozen=True, slots=True)
class _Look:
    """What the values of a column could be."""

    filled: int
    different: frozenset[str]
    numbers: float
    dates: float
    units: float

    @classmethod
    def at(cls, cells: Sequence[Cell]) -> "_Look":
        values = [c for c in cells if text(c)]
        different = frozenset(text(c) for c in values)
        total = max(len(different), 1)

        def share(reads: Any) -> float:
            return sum(1 for value in different if reads(value)) / total

        return cls(
            len(values),
            different,
            share(lambda v: any(_reads(number, v, way) for way in DECIMALS)),
            1.0
            if values and not any(isinstance(c, str | int | float) for c in values)
            else share(lambda v: any(_reads(moment, v, way) for way in ORDERS)),
            share(lambda v: folded(v) in _UNIT_OF),
        )


def _reads(read: Any, value: str, way: str) -> bool:
    try:
        read(value, way)
    except InvalidValueError:
        return False
    return True


def _match(
    table: Table,
    columns: Sequence[str],
    looks: Mapping[str, _Look],
    known: Mapping[str, Collection[str]],
    suggested: Mapping[str, str],
) -> dict[str, tuple[str, float]]:
    """The best pairs first; every column and field at most once."""
    pairs = sorted(
        (
            (score, f.required, -i, f.name, column)
            for f in table.fields
            for i, column in enumerate(columns)
            if (
                score := _likeness(
                    table, f, column, looks[column], known, suggested.get(f.name) == column
                )
            )
            > 0
        ),
        reverse=True,
    )
    matched: dict[str, tuple[str, float]] = {}
    taken: set[str] = set()
    for score, _, _, name, column in pairs:
        if name not in matched and column not in taken:
            matched[name] = column, score
            taken.add(column)
    return matched


def recognised(line: str) -> int:
    """How many words that columns are named with are in it."""
    return len(_WORD.findall(_words(line)))


@lru_cache(maxsize=4096)
def _unread(column: str) -> int:
    """Words that are in no list: of two names that say the same, the plainer one is meant."""
    words = _words(column)
    return len(_WORD.sub(" ", words).split())


@lru_cache(maxsize=4096)
def _readings(column: str) -> tuple[_Meaning, ...]:
    """What the name can mean. More than one, because "item" is a product or a line."""
    found = [_MEANINGS[word[0]] for word in _WORD.finditer(_words(column))]
    if not found or prod(map(len, found)) > 64:
        return ()
    return tuple({frozenset(choice) for choice in product(*found)})


def _likeness(
    table: Table,
    f: Field,
    column: str,
    look: _Look,
    known: Mapping[str, Collection[str]],
    suggested: bool,
) -> float:
    """0 to 3: how much the column's name says it is this field, and whether its values agree."""
    score = 0.0
    combinations = _COMBINATIONS.get(f"{table.key}.{f.name}") or _COMBINATIONS[f.name]
    readings = _readings(column)
    for reading in readings:
        for rank, wanted in enumerate(combinations):
            common = reading & wanted
            if common - {"CODE"} or common == wanted:  # a number of something else says nothing
                close = len(common) / len(reading | wanted)
                score = max(score, close**2 * (1 - 0.03 * rank))
    if score < UNLIKELY:
        score = 0.0
    if len(readings) > 1:
        score *= 0.95  # "Item": if another column says "Product", this one is the line
    score *= max(1 - 0.02 * _unread(column), 0.9)
    score += suggested
    if look.filled == 0:
        return score / 2
    if f.of is not None and (codes := known.get(f.of)):
        score += len(look.different & set(codes)) / len(look.different)
    fits = {
        Reads.DATE: look.dates,
        Reads.UNIT: max(look.units, 1 - look.numbers),  # words nobody here knows yet
        Reads.QUANTITY: look.numbers,
        Reads.MONEY: look.numbers,
        Reads.DAYS: look.numbers,
        Reads.COUNT: look.numbers,
    }.get(f.reads, 1.0 if look.dates < 0.5 else 0.0)
    return score if fits >= 0.5 else score * fits
