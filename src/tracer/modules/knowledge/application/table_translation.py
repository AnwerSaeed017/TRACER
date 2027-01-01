"""From the lines of a company's table to things and facts in TRACER's vocabulary.

One pass over the lines: O(lines * fields). A line that cannot be read is named with its number
and the reason, and left out; a cell that is not needed and cannot be read is named and ignored.
Nothing is guessed: a word for a unit or a status that nobody explained is asked for.

Days without a time are the company's days, in its time zone: goods are expected at the start of the
day they arrive, and an order is in time until the end of the day it is due.
"""

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from decimal import Decimal
from typing import Any, Final, Never
from zoneinfo import ZoneInfo

from tracer.modules.knowledge.application.master_data import (
    Complete,
    End,
    EntityRow,
    RelationRow,
)
from tracer.modules.knowledge.domain.tables.catalogue import Field, Reads, Table
from tracer.modules.knowledge.domain.tables.cells import Cell, moment, number, text
from tracer.modules.knowledge.domain.tables.mapping import TableMapping
from tracer.shared.errors import DomainError, InvalidValueError
from tracer.shared.money import Money
from tracer.shared.quantity import Quantity

MAX_PROBLEMS: Final = 200
SAMPLES: Final = 5
LAST_MOMENT: Final = time(23, 59, 59)
_UNTIL: Final = {"due", "ends"}  # a day means until its end


@dataclass(frozen=True, slots=True)
class TableFile:
    columns: tuple[str, ...]
    lines: tuple[tuple[Cell, ...], ...]
    first_line: int = 2  # its number in the file, as a person counts
    media_type: str = "text/csv"


@dataclass(frozen=True, slots=True)
class LineProblem:
    line: int
    text: str
    left_out: bool  # the whole line, not only this cell


@dataclass(slots=True)
class Translation:
    entities: list[EntityRow] = field(default_factory=list)
    relations: list[RelationRow] = field(default_factory=list)
    complete: tuple[Complete, ...] = ()
    lines: int = 0
    used: int = 0
    problems: list[LineProblem] = field(default_factory=list)
    problem_count: int = 0
    unknown_words: dict[str, list[str]] = field(default_factory=dict)  # "unit" / "status" -> words
    sample: list[dict[str, str]] = field(default_factory=list)  # the first lines, as understood

    @property
    def unnamed(self) -> set[End]:
        """What the lines only have a code of."""
        return {(e.type_key, e.key) for e in self.entities if e.mentioned and e.name == e.key}


class _UnknownWordError(InvalidValueError):
    """Asked for, never guessed: the line waits for the answer."""


type Line = Mapping[str, Any]


def translate(
    table: Table,
    mapping: TableMapping,
    file: TableFile,
    *,
    zone: ZoneInfo,
    counted_in: Mapping[str, str],  # product code -> unit, as known already
) -> Translation:
    if problems := mapping.problems(table, file.columns):
        raise InvalidValueError("; ".join(problems))
    return _Translator(table, mapping, file, zone, counted_in).run()


class _Translator:
    def __init__(
        self,
        table: Table,
        mapping: TableMapping,
        file: TableFile,
        zone: ZoneInfo,
        counted_in: Mapping[str, str],
    ) -> None:
        self.table, self.mapping, self.file = table, mapping, file
        self.zone, self.counted_in = zone, counted_in
        self.result = Translation(
            complete=tuple(
                Complete(kind, relations, everything=mapping.complete)
                for kind, relations in table.states.items()
            )
        )
        self.things: dict[End, EntityRow] = {}
        self.facts: dict[tuple[str, End, End], dict[str, Any]] = {}
        self.orders: dict[str, list[Line]] = defaultdict(list)  # number -> its open lines
        self.stock: dict[End, tuple[Quantity | None, Quantity | None]] = {}  # there, kept back
        place = {name: i for i, name in enumerate(file.columns)}
        self.at = {name: place[column] for name, column in mapping.columns.items()}
        # A fixed value is typed in TRACER's own form, whatever the file's columns look like.
        plain = replace(mapping, decimal=".", dates="YMD")
        self.fixed = {
            f.name: self._read(f, value, plain)
            for f in table.fields
            if (value := mapping.constants.get(f.name))
        }

    def run(self) -> Translation:
        found = self.result
        # What one line does; for orders, lines are only collected, and an order is made of them.
        handle: Mapping[str, Callable[[Line], None]] = {
            "products": self._products,
            "sites": self._sites,
            "suppliers": self._suppliers,
            "stock": self._stock,
            "purchase_orders": lambda line: self._collect(line, "received"),
            "sales_orders": lambda line: self._collect(line, "delivered"),
            "supplier_prices": self._price,
            "recipes": self._recipe,
            "production_orders": self._production,
            "capacity": self._capacity,
            "work_centers": self._work_center,
            "reservations": self._reservation,
        }
        above: dict[str, Any] = {}
        for at, cells in enumerate(self.file.lines, start=self.file.first_line):
            if not any(text(c) for c in cells):
                continue
            found.lines += 1
            line, readable = self._line(at, cells, above)
            if not readable:
                continue
            above = line
            if len(found.sample) < SAMPLES:
                found.sample.append({k: _shown(v) for k, v in line.items()})
            try:
                handle[self.table.key]({**line, "at": at})
                found.used += 1
            except DomainError as error:
                self._problem(at, str(error), left_out=True)
        if self.table.key == "purchase_orders":
            self._finish(self._purchase, self._parts("SHIPMENT", "arrives", "site", "status"))
        elif self.table.key == "sales_orders":
            self._finish(self._sale, self._parts("CUSTOMER_ORDER", "due", "site", "status"))
        found.entities = list(self.things.values())
        found.relations = [
            RelationRow(type_key=relation, source=a, target=b, attributes=attributes)
            for (relation, a, b), attributes in self.facts.items()
        ]
        return found

    def _finish(
        self, make: Callable[[End, list[Line]], None], orders: Iterator[tuple[End, list[Line]]]
    ) -> None:
        for order, lines in orders:
            try:
                make(order, lines)
            except DomainError as error:
                self._problem(lines[0]["at"], str(error), left_out=True)

    # ---------------------------------------------------------------- reading

    def _line(
        self, at: int, cells: Sequence[Cell], above: Mapping[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """What the line says, and whether that is enough."""
        line: dict[str, Any] = {}
        readable = True
        for f in self.table.fields:
            place = self.at.get(f.name, len(cells))
            cell = cells[place] if place < len(cells) else None
            try:
                value = self._read(f, cell, self.mapping) if text(cell) else self.fixed.get(f.name)
            except InvalidValueError as error:
                fatal = f.required or isinstance(error, _UnknownWordError)
                self._problem(at, f"{f.label}: {error}", left_out=fatal)
                readable = readable and not fatal
                continue
            if value is None and self.mapping.repeats and f.heads:
                value = above.get(f.name)
            if value is not None:
                line[f.name] = value
            elif f.required:
                self._problem(at, f"{f.label} is empty", left_out=True)
                readable = False
        return line, readable

    def _read(self, f: Field, cell: Cell, mapping: TableMapping) -> Any:
        word = text(cell)
        match f.reads:
            case Reads.QUANTITY | Reads.MONEY:
                return number(cell, mapping.decimal)
            case Reads.DAYS | Reads.COUNT:
                whole = number(cell, mapping.decimal)
                if whole < (f.reads is Reads.COUNT) or whole != whole.to_integral_value():
                    what = "number of days" if f.reads is Reads.DAYS else "whole number from one"
                    raise InvalidValueError(f"“{word}” is not a {what}")
                return int(whole)
            case Reads.DATE:
                read = moment(cell, mapping.dates)
                if not isinstance(read, datetime):
                    edge = LAST_MOMENT if f.name in _UNTIL else time()
                    read = datetime.combine(read, edge)
                return read if read.tzinfo else read.replace(tzinfo=self.zone)
            case Reads.UNIT:
                return mapping.unit_of(word) or self._unknown(f.reads, word)
            case Reads.STATUS:
                return mapping.status_of(word, f.choices or ()) or self._unknown(f.reads, word)
            case Reads.CURRENCY:
                return Money.zero(word.upper()).currency
        return word

    def _unknown(self, reads: Reads, word: str) -> Never:
        words = self.result.unknown_words.setdefault(reads.value, [])
        if word not in words:
            words.append(word)
        raise _UnknownWordError(f"“{word}” is not a {reads} known here: say what it means")

    def _problem(self, line: int, what: str, *, left_out: bool) -> None:
        self.result.problem_count += 1
        if len(self.result.problems) < MAX_PROBLEMS:
            self.result.problems.append(LineProblem(line, what, left_out))

    # ---------------------------------------------------------------- writing

    def _thing(
        self, kind: str, key: str, name: str | None, aliases: Sequence[str] = (), **known: Any
    ) -> End:
        attributes = {k: v for k, v in known.items() if v is not None}
        self.things[kind, key] = EntityRow(
            type_key=kind, key=key, name=name or key, attributes=attributes, aliases=aliases
        )
        return kind, key

    def _mention(self, kind: str, key: str | None, name: str | None = None) -> End | None:
        """A thing this line is not about. Many exports only have the name: then that is its key."""
        key = key or name
        if key is None:
            return None
        known = self.things.get((kind, key))
        if known is None or (known.mentioned and known.name == key and name):
            self.things[kind, key] = EntityRow(
                type_key=kind, key=key, name=name or key, mentioned=True
            )
        return kind, key

    def _link(self, relation: str, a: End, b: End | None, **known: Any) -> None:
        if b is not None:
            self.facts[relation, a, b] = {k: v for k, v in known.items() if v is not None}

    def _product(self, line: Line) -> End:
        product = self._mention("PRODUCT", line["product"], line.get("product_name"))
        assert product is not None  # noqa: S101  # the code is required
        return product

    def _amount(self, line: Line, name: str = "quantity") -> Quantity:
        """In the unit of the line, else of the product, else in pieces."""
        product = line.get("component") or line.get("product") or ""
        return Quantity.of(line[name], line.get("unit") or self.counted_in.get(product, "EACH"))

    def _money(self, line: Line, name: str, amount: Decimal | None = None) -> dict[str, str] | None:
        value = line.get(name) if amount is None else amount
        if value is None:
            return None
        if "currency" not in line:
            raise InvalidValueError("an amount of money needs a currency")
        return _money(value, line["currency"])

    # ----------------------------------------------------------------- tables

    def _products(self, line: Line) -> None:
        unit = line.get("unit")

        def inside(package: str) -> dict[str, str] | None:
            amount = line.get(package)
            return _quantity(Quantity.of(amount, unit or "EACH")) if amount else None

        self._thing(
            "PRODUCT", line["code"], line["name"], unit_of_measure=unit,
            box_contains=inside("box_contains"), pallet_contains=inside("pallet_contains"),
        )  # fmt: skip

    def _sites(self, line: Line) -> None:
        self._thing(
            "WAREHOUSE", line["code"], line["name"],
            transfer_cost_per_unit=self._money(line, "transfer_cost"),
            transfer_days=line.get("transfer_days"),
        )  # fmt: skip

    def _suppliers(self, line: Line) -> None:
        other = [line["other_name"]] if "other_name" in line else []
        self._thing("SUPPLIER", line["code"], line["name"], other)

    def _lot(self, line: Line) -> End:
        name = f"{line['product']}@{line['site']}"
        return "INVENTORY_LOT", f"{name}#{line['lot']}" if "lot" in line else name

    def _stock(self, line: Line) -> None:
        """Several lines of one lot (shelves, bins) are one quantity."""
        lot, quantity = self._lot(line), self._amount(line)
        safety = self._amount(line, "safety_stock") if "safety_stock" in line else None
        if quantity.amount < 0:
            raise InvalidValueError("less than nothing cannot be in stock")
        there, kept = self.stock.get(lot, (None, None))
        self.stock[lot] = there, kept = (
            quantity if there is None else there + quantity,
            max(kept, safety, key=lambda q: q.amount) if kept and safety else kept or safety,
        )
        product = self._product(line)
        name = f"{line.get('product_name') or product[1]} in {line['site']}"
        self._thing(*lot, line.get("lot") or name)
        self._link("STORED_AT", lot, self._mention("WAREHOUSE", line["site"]))
        self._link("LOT_OF", lot, product, quantity=_quantity(there), safety_stock=_quantity(kept))

    def _collect(self, line: Line, less: str) -> None:
        """Without what has arrived or left already."""
        left = line["quantity"] - line.get(less, 0)
        if left > 0:
            value = line.get("value")
            if value is not None:
                value = value * left / line["quantity"]
            elif "price" in line:
                value = line["price"] / (line.get("price_for") or 1) * left
            line = {**line, "left": self._amount({**line, "quantity": left}), "value": value}
            for amount in ("value", "penalty", "cancellation_fee"):
                self._money(line, amount)  # refused here, the message names this line
            self.orders[line["number"]].append(line)

    def _parts(self, kind: str, *apart: str) -> Iterator[tuple[End, list[Line]]]:
        """One order is one thing, unless its lines differ in these fields: then each part is one,
        and all of them answer to the order's number."""
        for key, lines in self.orders.items():
            parts: dict[tuple[Any, ...], list[Line]] = defaultdict(list)
            for line in lines:
                parts[tuple(line.get(a) for a in apart)].append(line)
            for i, some in enumerate(parts.values(), start=1):
                part = key if len(parts) == 1 else f"{key}/{some[0].get('line', i)}"
                yield (kind, part), some

    def _purchase(self, shipment: End, lines: Sequence[Line]) -> None:
        head = lines[0]
        arrives, values = head["arrives"], [line["value"] for line in lines]
        self._thing(
            *shipment, shipment[1], [head["number"]],
            status=head.get("status", "planned"),
            planned_arrival=head.get("promised", arrives).isoformat(),
            expected_arrival=arrives.isoformat(),
            cancellation_fee=self._money(head, "cancellation_fee"),
            # Unless it is known for all of it, what cancelling saves is not known.
            purchase_value=None if None in values else _money(sum(values), head["currency"]),
        )  # fmt: skip
        supplier = self._mention("SUPPLIER", head.get("supplier"), head.get("supplier_name"))
        self._link("SENT_BY", shipment, supplier)
        self._link("DESTINED_FOR", shipment, self._mention("WAREHOUSE", head.get("site")))
        self._link("PASSES_THROUGH", shipment, self._mention("PORT", head.get("port")))
        self._link("TRANSPORTED_BY", shipment, self._mention("CARRIER", head.get("carrier")))
        self._goods("CARRIES", shipment, lines, values=None not in values)

    def _sale(self, order: End, lines: Sequence[Line]) -> None:
        head = lines[0]
        self._thing(
            *order, order[1], [head["number"]],
            status=head.get("status", "open"),
            promised_date=head["due"].isoformat(),
            late_penalty_per_day=self._money(head, "penalty"),
        )  # fmt: skip
        customer = self._mention("CUSTOMER", head.get("customer"), head.get("customer_name"))
        self._link("PLACED_BY", order, customer)
        self._link("FULFILLED_FROM", order, self._mention("WAREHOUSE", head.get("site")))
        self._goods("REQUIRES", order, lines)

    def _goods(
        self, relation: str, owner: End, lines: Sequence[Line], *, values: bool = False
    ) -> None:
        """A product on two lines in different units stays apart only as a problem of its own.
        ``values``: what the goods cost is known for every line, so part of it can be cancelled."""
        wanted: dict[End, Quantity] = {}
        cost: dict[End, Decimal] = defaultdict(Decimal)
        for line in lines:
            product, more = self._product(line), line["left"]
            wanted[product] = wanted[product] + more if product in wanted else more
            cost[product] += line["value"] if values else 0
        for product, quantity in wanted.items():
            value = _money(cost[product], lines[0]["currency"]) if values else None
            self._link(relation, owner, product, quantity=_quantity(quantity), value=value)

    def _price(self, line: Line) -> None:
        product = self._product(line)
        supplier = self._mention("SUPPLIER", line["supplier"], line.get("supplier_name"))
        sold_in = self._amount(line, "sold_in") if "sold_in" in line else None
        unit = line.get("unit")
        if sold_in is None and unit and unit != self.counted_in.get(product[1], unit):
            sold_in = Quantity.of(1, unit)  # the price is for one of these
        amount = line["price"] / (line.get("price_for") or 1) * (sold_in.amount if sold_in else 1)
        self._link(
            "SUPPLIES", supplier or product, product,
            unit_price=self._money(line, "price", amount),
            lead_time_days=line["lead_time"],
            available_quantity=_quantity(self._amount(line, "available")),
            minimum_order=_quantity(self._amount(line, "minimum")) if "minimum" in line else None,
            sold_in=_quantity(sold_in),
        )  # fmt: skip

    def _recipe(self, line: Line) -> None:
        product = self._product(line)
        component = self._mention("PRODUCT", line["component"], line.get("component_name"))
        if component == product:
            raise InvalidValueError("a product cannot be its own component")
        makes = line.get("makes")
        unit = self.counted_in.get(product[1], "EACH")
        self._link(
            "MADE_FROM", product, component,
            quantity=_quantity(self._amount(line)),
            makes=_quantity(Quantity.of(makes, unit)) if makes else None,
        )  # fmt: skip

    def _production(self, line: Line) -> None:
        left = line["quantity"] - line.get("made", 0)
        if left <= 0:
            return
        quantity = self._amount({**line, "quantity": left})
        production = self._thing(
            "PRODUCTION_ORDER", line["number"], line["number"],
            status=line.get("status", "planned"),
            planned_start=line["starts"].isoformat(),
            planned_finish=line["ends"].isoformat(),
        )  # fmt: skip
        self._link("PRODUCES", production, self._product(line), quantity=_quantity(quantity))
        self._link("MADE_AT", production, self._mention("WAREHOUSE", line.get("site")))
        self._link("OCCUPIES", production, self._mention("WORK_CENTER", line.get("work_center")))

    def _work_center(self, line: Line) -> None:
        self._thing("WORK_CENTER", line["code"], line.get("name"), parallel=line["parallel"])

    def _capacity(self, line: Line) -> None:
        product = self._product(line)
        self._link("OCCUPIES", product, self._mention("WORK_CENTER", line.get("work_center")))
        self._link(
            "MADE_AT", product, self._mention("WAREHOUSE", line["site"]),
            days=line["days"],
            cost_per_unit=self._money(line, "cost"),
            available_quantity=_quantity(self._amount(line, "available")),
        )  # fmt: skip

    def _reservation(self, line: Line) -> None:
        lot, order = self._lot(line), ("CUSTOMER_ORDER", line["number"])
        name = f"{order[1]}:{lot[1]}"
        quantity = self._amount(line)
        allocation = self._thing("ALLOCATION", name, name, status="reserved")
        self._link("ALLOCATES", allocation, lot, quantity=_quantity(quantity))
        self._link("FOR_ORDER", allocation, order)


def _quantity(quantity: Quantity | None) -> dict[str, str] | None:
    if quantity is None:
        return None
    return {"amount": f"{quantity.amount.normalize():f}", "unit": quantity.unit.code}


def _money(amount: Decimal, currency: str) -> dict[str, str]:
    # Six decimals: finer than any price list, and a price for a thousand divides without end.
    return {"amount": f"{round(amount, 6).normalize():f}", "currency": currency}


def _shown(value: Any) -> str:
    if isinstance(value, Decimal):
        return f"{value.normalize():f}"
    return value.isoformat() if isinstance(value, datetime) else str(value)
