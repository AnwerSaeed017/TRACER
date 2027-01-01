"""A company's own tables: digits, dates, encodings, column names and what a line becomes."""

import io
import zipfile
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from tests.buyers import BUYERS, GERMANY, PAKISTAN, Buyer
from tracer.modules.knowledge.adapters.table_files import SpreadsheetReader
from tracer.modules.knowledge.application.table_translation import (
    TableFile,
    Translation,
    translate,
)
from tracer.modules.knowledge.domain.tables.catalogue import TABLES
from tracer.modules.knowledge.domain.tables.cells import decimal_of, moment, number, order_of
from tracer.modules.knowledge.domain.tables.mapping import Suggestion, TableMapping, propose
from tracer.modules.knowledge.domain.tables.words import FIELDS, MEANINGS
from tracer.shared.errors import InvalidValueError

KARACHI = ZoneInfo("Asia/Karachi")


@pytest.mark.parametrize(
    ("written", "decimal", "value"),
    [
        ("1,250.50", ".", "1250.50"),
        ("1.250,50", ",", "1250.50"),
        ("12,34,567.50", ".", "1234567.50"),  # lakh
        ("1 250,5", ",", "1250.5"),
        ("1\u00a0250", ",", "1250"),
        ("1'250.50", ".", "1250.50"),
        ("100-", ".", "-100"),  # SAP
        ("(100)", ".", "-100"),
        ("Rs. 1,250", ".", "1250"),
        ("1.250,00 €", ",", "1250.00"),
        ("١٬٢٥٠٫٥", ".", "1250.5"),  # noqa: RUF001
        ("１２５０", ".", "1250"),  # noqa: RUF001
        (1250.0, ",", "1250.0"),  # a spreadsheet's number has no separator to misread
    ],
)
def test_numbers_as_they_are_written(written: str | float, decimal: str, value: str) -> None:
    assert number(written, decimal) == Decimal(value)


@pytest.mark.parametrize("written", ["1.2.3", "12,34", "abc", "", "1,2345", "--5", True])
def test_what_is_no_number_is_refused(written: str) -> None:
    with pytest.raises(InvalidValueError, match="not a number"):
        number(written, ".")


@pytest.mark.parametrize(
    ("written", "order"),
    [
        ("04.01.2027", "DMY"),
        ("4/1/27", "DMY"),
        ("1/4/2027", "MDY"),
        ("2027-01-04", "MDY"),
        ("2027/1/4", "DMY"),
        ("20270104", "DMY"),
        ("2027年1月4日", "DMY"),
        ("4-Jan-27", "MDY"),
        ("4 Ocak 2027", "DMY"),
        ("January 4, 2027", "DMY"),
        ("٠٤/٠١/٢٠٢٧", "DMY"),  # noqa: RUF001
    ],
)
def test_days_as_they_are_written(written: str, order: str) -> None:
    assert moment(written, order) == date(2027, 1, 4)


def test_a_time_is_kept_and_nonsense_refused() -> None:
    assert moment("04/01/2027 2:30 PM", "DMY") == datetime(2027, 1, 4, 14, 30)  # noqa: DTZ001
    for wrong in ("31/02/2027", "soon", "2027"):
        with pytest.raises(InvalidValueError, match="not a date"):
            moment(wrong, "DMY")


def test_the_whole_column_decides_how_it_is_read() -> None:
    assert order_of(["04/01/2027", "25/01/2027"]).way == "DMY"
    assert order_of(["04/01/2027", "01/25/2027"]).way == "MDY"
    assert order_of(["04/01/2027"]).example == "04/01/2027"  # nobody can know
    assert order_of(["2027-01-04"]).way is None  # and here it makes no difference
    assert decimal_of(["30", "60"]).way is None
    assert decimal_of(["1.250", "3,5"]).way == ","
    unsure = decimal_of(["30", "1.250"])
    assert (unsure.way, unsure.example) == (",", "1.250")  # thousands, most likely; it is asked


@pytest.mark.parametrize("buyer", BUYERS, ids=lambda b: b.country)
def test_every_export_is_recognised(buyer: Buyer) -> None:
    for table, heads in buyer.heads.items():
        file = SpreadsheetReader().read(buyer.file(table))
        assert file.columns == tuple(heads.values()), table  # the encoding was found too
        found = propose(file.columns, file.lines, currency=buyer.currency)
        assert found.table == table
        assert dict(found.mapping.columns) == dict(heads), table
        assert found.complete(file.columns)


def test_every_combination_is_made_of_known_meanings() -> None:
    fields = {f.name for t in TABLES.values() for f in t.fields}
    for name, combinations in FIELDS.items():
        assert {m for c in combinations for m in c.split()} <= MEANINGS.keys(), name
        assert name.rpartition(".")[2] in fields, name


def test_known_codes_and_a_suggestion_help_where_the_name_says_nothing() -> None:
    file = TableFile(("A", "B", "C"), (("100-210", "x", "5"), ("100-355", "y", "7")))
    assert propose(file.columns, file.lines, table="stock").mapping.columns == {}
    by_codes = propose(
        file.columns, file.lines, table="stock", known={"PRODUCT": ["100-210", "100-355"]}
    )
    assert by_codes.mapping.columns == {"product": "A"}
    # A suggestion that the values contradict ("x" is no quantity) is not taken.
    suggestion = Suggestion("stock", {"quantity": "B", "site": "A"})
    told = propose(file.columns, file.lines, table="stock", suggestion=suggestion)
    assert told.mapping.columns == {"site": "A"}


# ------------------------------------------------------------------------------ files


def test_titles_empty_and_repeated_columns() -> None:
    file = SpreadsheetReader().read(
        b"Stock report\n\nItem,Qty,,Qty\nP1,5,x,6\nP2,7,,8\n",
    )
    assert file.columns == ("Item", "Qty", "Column 3", "Qty (2)")
    assert file.lines[0] == ("P1", "5", "x", "6")
    assert file.first_line == 4


@pytest.mark.parametrize("content", [b"", b"only a title\n", b"PK\x03\x04 broken", b"\n\n\n"])
def test_what_is_no_table_is_refused(content: bytes) -> None:
    with pytest.raises(InvalidValueError):
        SpreadsheetReader().read(content)


def test_a_spreadsheet_that_unpacks_to_far_too_much_is_not_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tracer.modules.knowledge.adapters.table_files.MAX_UNPACKED_BYTES", 1000)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"0" * 100_000)
    with pytest.raises(InvalidValueError, match="too large"):
        SpreadsheetReader().read(packed.getvalue())


# ------------------------------------------------------------------------------ lines


def read(
    table: str,
    columns: tuple[str, ...],
    *lines: tuple[str | None, ...],
    zone: ZoneInfo = KARACHI,
    **known: object,
) -> Translation:
    """Columns are named like the fields."""
    known = {"dates": "DMY"} | known
    mapping = TableMapping(columns={c: c for c in columns}, **known)  # type: ignore[arg-type]
    return translate(
        TABLES[table], mapping, TableFile(columns, lines), zone=zone, counted_in={"OIL": "L"}
    )


def facts(found: Translation, relation: str) -> dict[tuple[str, str], object]:
    return {
        (r.source[1], r.target[1]): r.attributes for r in found.relations if r.type_key == relation
    }


def test_days_are_the_companys_days() -> None:
    order = read(
        "sales_orders", ("number", "product", "quantity", "due"), ("7", "P", "5", "4/1/2027")
    )
    [due] = [e.attributes["promised_date"] for e in order.entities if e.key == "7"]
    # In time until the end of the fourth in Karachi, five hours before it ends in London.
    assert datetime.fromisoformat(str(due)).astimezone(UTC) == datetime(
        2027, 1, 4, 18, 59, 59, tzinfo=UTC
    )


def test_an_order_is_one_thing_unless_its_lines_differ_in_date() -> None:
    columns = ("number", "line", "product", "quantity", "arrives", "supplier")
    found = read(
        "purchase_orders",
        columns,
        ("PO1", "10", "A", "5", "4/1/2027", "S"),
        ("PO1", "20", "B", "6", "4/1/2027", "S"),
        ("PO1", "30", "A", "7", "9/1/2027", "S"),
        ("PO2", "10", "A", "1", "4/1/2027", "S"),
    )
    orders = {e.key: e.aliases for e in found.entities if e.type_key == "SHIPMENT"}
    assert orders == {"PO1/10": ["PO1"], "PO1/30": ["PO1"], "PO2": ["PO2"]}
    assert set(facts(found, "CARRIES")) == {
        ("PO1/10", "A"), ("PO1/10", "B"), ("PO1/30", "A"), ("PO2", "A"),
    }  # fmt: skip


def test_what_has_arrived_already_is_not_expected_again() -> None:
    found = read(
        "purchase_orders",
        ("number", "product", "quantity", "received", "arrives", "price", "currency"),
        ("PO1", "A", "100", "40", "4/1/2027", "2.5", "PKR"),
        ("PO2", "A", "100", "100", "4/1/2027", "2.5", "PKR"),
    )
    assert facts(found, "CARRIES") == {("PO1", "A"): {
        "quantity": {"amount": "60", "unit": "EACH"},
        "value": {"amount": "150", "currency": "PKR"},  # so ten of them can be cancelled
    }}  # fmt: skip
    [order] = [e for e in found.entities if e.type_key == "SHIPMENT"]
    assert order.attributes["purchase_value"] == {"amount": "150", "currency": "PKR"}


def test_the_head_of_an_order_said_once_holds_for_its_lines() -> None:
    columns = ("number", "product", "quantity", "due", "customer")
    lines = (("7", "A", "5", "4/1/2027", "C"), (None, "B", "6", None, None))
    assert set(facts(read("sales_orders", columns, *lines, repeats=True), "REQUIRES")) == {
        ("7", "A"), ("7", "B"),
    }  # fmt: skip
    alone = read("sales_orders", columns, *lines)
    assert (alone.used, alone.problems[0].text) == (1, "Order number is empty")


def test_a_number_that_can_be_two_is_asked_for_not_guessed() -> None:
    """The first file had 30 and 60 in stock, a later one 1.250: which is that?"""
    found = read("stock", ("product", "site", "quantity"), ("A", "W", "60"), ("B", "W", "1.250"))
    assert [p.text for p in found.problems] == [
        "Quantity in stock: “1.250” can be 1.250 or 1250: say which sign is the decimal one"
    ]
    assert set(facts(found, "LOT_OF")) == {("A@W", "A")}


def test_a_word_nobody_explained_is_asked_for_not_guessed() -> None:
    columns = ("product", "site", "quantity", "unit")
    asked = read("stock", columns, ("A", "W", "5", "Drum"), ("B", "W", "5", "KG"))
    assert asked.unknown_words == {"unit": ["Drum"]}
    assert [(p.line, p.left_out) for p in asked.problems] == [(2, True)]
    assert set(facts(asked, "LOT_OF")) == {("B@W", "B")}
    told = read("stock", columns, ("A", "W", "5", "Drum"), units={"Drum": "BOX"})
    assert facts(told, "LOT_OF") == {("A@W", "A"): {"quantity": {"amount": "5", "unit": "BOX"}}}


def test_a_line_without_a_unit_is_in_the_products_own() -> None:
    found = read("stock", ("product", "site", "quantity"), ("OIL", "W", "5"), ("X", "W", "1"))
    assert facts(found, "LOT_OF") == {
        ("OIL@W", "OIL"): {"quantity": {"amount": "5", "unit": "L"}},
        ("X@W", "X"): {"quantity": {"amount": "1", "unit": "EACH"}},
    }


def test_shelves_of_one_warehouse_are_one_stock() -> None:
    columns = ("product", "site", "quantity", "safety_stock")
    found = read("stock", columns, ("A", "W", "5", "2"), ("A", "W", "7", "2"))
    assert facts(found, "LOT_OF")["A@W", "A"] == {
        "quantity": {"amount": "12", "unit": "EACH"},
        "safety_stock": {"amount": "2", "unit": "EACH"},
    }


def test_a_price_for_a_thousand_and_one_for_a_box() -> None:
    columns = (
        "supplier", "product", "price", "price_for", "unit", "lead_time", "available", "currency",
    )  # fmt: skip
    found = read("supplier_prices", columns, ("S", "A", "250", "1000", None, "3", "9", "EUR"))
    assert facts(found, "SUPPLIES")["S", "A"]["unit_price"] == {  # type: ignore[index]
        "amount": "0.25",
        "currency": "EUR",
    }
    mapping = TableMapping(columns={c: c for c in columns})
    boxes = translate(
        TABLES["supplier_prices"],
        mapping,
        TableFile(columns, (("S", "A", "240", None, "box", "3", "9", "EUR"),)),
        zone=KARACHI,
        counted_in={"A": "EACH"},
    )
    assert facts(boxes, "SUPPLIES")["S", "A"] == {
        "unit_price": {"amount": "240", "currency": "EUR"},
        "sold_in": {"amount": "1", "unit": "BOX"},
        "lead_time_days": 3,
        "available_quantity": {"amount": "9", "unit": "BOX"},
    }


def test_what_a_purchase_is_worth_when_its_price_is_for_a_hundred() -> None:
    found = read(
        "purchase_orders",
        ("number", "product", "quantity", "arrives", "price", "price_for", "currency"),
        ("PO1", "A", "60", "4/1/2027", "250", "100", "EUR"),
    )
    assert facts(found, "CARRIES")["PO1", "A"]["value"] == {  # type: ignore[index]
        "amount": "150",
        "currency": "EUR",
    }


def test_a_list_as_an_erp_exports_it_with_columns_nobody_needs() -> None:
    line = {
        "CreationDate": "2026-10-01", "ExternalItemNumber": "X1", "ItemNumber": "A",
        "LineNumber": "10", "OnOrderQuantity": "7", "OrderedSalesQuantity": "5",
        "RequestedShippingDate": "2026-11-01", "ConfirmedReceiptDate": "2026-11-04",
        "RouteId": "R1", "SalesOrderNumber": "S1", "SalesPrice": "9",
        "ShippingWarehouseId": "W", "ShippingWarehouseLocationId": "B4",
    }  # fmt: skip
    found = propose(tuple(line), (tuple(line.values()),) * 2)
    assert (found.table, found.mapping.columns) == ("sales_orders", {
        "number": "SalesOrderNumber", "line": "LineNumber", "product": "ItemNumber",
        "quantity": "OrderedSalesQuantity", "due": "ConfirmedReceiptDate",
        "site": "ShippingWarehouseId",
    })  # fmt: skip


def test_every_problem_names_its_line_and_the_rest_is_used() -> None:
    columns = ("number", "product", "quantity", "due", "penalty")
    found = read(
        "sales_orders",
        columns,
        ("1", "A", "five", "4/1/2027", None),
        ("2", "A", "5", "someday", None),
        ("3", "A", "5", "4/1/2027", "much"),  # not needed: only this cell is ignored
        ("4", "A", "5", "4/1/2027", "10"),  # an amount without a currency
        ("5", "A", "5", "4/1/2027", None),
    )
    assert [(p.line, p.left_out) for p in found.problems] == [
        (2, True), (3, True), (4, False), (5, True),
    ]  # fmt: skip
    assert {e.key for e in found.entities if e.type_key == "CUSTOMER_ORDER"} == {"3", "5"}


def test_a_mapping_that_cannot_work_says_why() -> None:
    file = SpreadsheetReader().read(GERMANY.file("stock"))
    mapping = TableMapping(columns={"product": "Material", "site": "Halle"})
    assert mapping.problems(TABLES["stock"], file.columns) == [
        "the column “Halle” for “Warehouse” is not in this file",
        "“Quantity in stock” is needed: choose its column or a value for all lines",
    ]
    with pytest.raises(InvalidValueError, match="either a column or a fixed value"):
        replace(mapping, constants={"site": "1000"})
    with pytest.raises(InvalidValueError, match="malformed"):
        TableMapping.from_json({"rows": {}})


def test_the_same_format_is_not_asked_about_twice() -> None:
    """ "1.250" alone is ambiguous; another table of the same system has settled it."""
    file = SpreadsheetReader().read(GERMANY.file("stock"))
    assert propose(file.columns, file.lines).questions
    says_nothing = TableMapping(columns={})  # of a table without numbers
    known = TableMapping(columns={}, decimal=",", dates="DMY")
    settled = propose(file.columns, file.lines, habits=[says_nothing, known])
    assert (settled.mapping.decimal, settled.questions) == (",", ())


def test_lakhs_in_a_whole_file() -> None:
    file = SpreadsheetReader().read(PAKISTAN.file("sales_orders"))
    found = propose(file.columns, file.lines, currency="PKR")
    read_as = translate(TABLES["sales_orders"], found.mapping, file, zone=KARACHI, counted_in={})
    [first, *_] = [e for e in read_as.entities if e.type_key == "CUSTOMER_ORDER"]
    assert first.attributes["late_penalty_per_day"] == {"amount": "420000", "currency": "PKR"}


def test_a_column_named_by_hand_tells_how_its_numbers_are_written() -> None:
    """Nobody could guess “ZZ_F07”, so nothing was known of its numbers when it was proposed."""
    file = TableFile(("Material", "Werk", "ZZ_F07"), (("A", "1", "1.250"), ("B", "1", "30,5")), 2)
    by_hand = TableMapping(columns={"product": "Material", "site": "Werk", "quantity": "ZZ_F07"})
    assert by_hand.settled(TABLES["stock"], file.columns, file.lines).decimal == ","
    # Nothing in the values says it: a person is asked, as before.
    open_question = by_hand.settled(TABLES["stock"], file.columns, file.lines[:1])
    assert open_question.decimal is None


def test_a_production_says_which_machine_it_needs() -> None:
    planned = read(
        "production_orders", ("number", "product", "quantity", "starts", "ends", "work_center"),
        ("1", "FAN", "40", "2027-01-05", "2027-01-06", "PRESS"),
        ("2", "FAN", "40", "2027-01-05", "2027-01-06", None),
    )  # fmt: skip
    assert facts(planned, "OCCUPIES") == {("1", "PRESS"): {}}
    machines = read(
        "work_centers", ("code", "name", "parallel"), ("PRESS", "Presse", "3"),
        ("SAW", "Säge", "0"), ("OVEN", "Ofen", "1.5"),
    )  # fmt: skip
    [press] = machines.entities
    assert (press.name, press.attributes) == ("Presse", {"parallel": 3})
    assert [p.line for p in machines.problems] == [3, 4]


@pytest.mark.parametrize(
    "columns",
    [
        ("MO", "Item", "Qty", "Start date", "End date", "Work center"),
        ("Auftrag", "Material", "Menge", "Starttermin", "Endtermin", "Arbeitsplatz"),
        ("AUFNR", "MATNR", "MENGE", "GSTRP", "GLTRP", "ARBPL"),
        ("Orden", "Artículo", "Cantidad", "Fecha inicio", "Fecha fin", "Puesto de trabajo"),
    ],
)
def test_the_machine_is_recognised_in_a_production_list(columns: tuple[str, ...]) -> None:
    line = ("1000123", "FAN-1", "40", "2027-01-05", "2027-01-06", "PRESS-2")
    found = propose(columns, [line])
    assert (found.table, found.mapping.columns.get("work_center")) == (
        "production_orders",
        columns[-1],
    )
