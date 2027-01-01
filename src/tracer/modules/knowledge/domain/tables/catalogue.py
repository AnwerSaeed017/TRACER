"""The tables TRACER can use, and what one line of each says.

Every business system can export these as lists. Which of its columns is which field is the
company's mapping (``mapping.py``): data, not code. A table needs very few fields; every other one
makes something more possible, and ``gives`` says what.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class Reads(StrEnum):
    """How the cells of a field are read."""

    CODE = "code"
    TEXT = "text"
    QUANTITY = "quantity"
    MONEY = "money"
    DAYS = "days"
    COUNT = "count"
    DATE = "date"
    UNIT = "unit"
    CURRENCY = "currency"
    STATUS = "status"


@dataclass(frozen=True, slots=True, kw_only=True)
class Field:
    name: str
    label: str
    reads: Reads
    required: bool = False
    gives: str = ""  # what is possible with it, or how it is meant
    of: str | None = None  # the type of thing its codes stand for
    choices: Mapping[str, str] | None = None  # of a status: ours -> in words
    heads: bool = False  # said once above several lines in some exports
    relation: str | None = None  # the relation it becomes: how many lines have it is counted


@dataclass(frozen=True, slots=True, kw_only=True)
class Table:
    key: str
    label: str
    gives: str
    fields: tuple[Field, ...]
    states: Mapping[str, frozenset[str]]  # type of thing -> relations from it a line states
    counted: str | None = None  # the relation every line has; None: the things themselves
    ages: bool = False  # changes daily: old figures are said to be old
    needed: bool = False  # without it there is no answer to "who is hit?"

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


def _product(gives: str = "") -> tuple[Field, Field]:
    return (
        Field(
            name="product",
            label="Product code",
            reads=Reads.CODE,
            required=True,
            of="PRODUCT",
            gives=gives,
        ),
        Field(name="product_name", label="Product name", reads=Reads.TEXT),
    )


def _quantity(label: str = "Quantity", gives: str = "") -> tuple[Field, Field]:
    return (
        Field(name="quantity", label=label, reads=Reads.QUANTITY, required=True, gives=gives),
        Field(
            name="unit",
            label="Unit",
            reads=Reads.UNIT,
            gives="without it: the unit of the product, or pieces",
        ),
    )


def _site(
    label: str, gives: str = "", *, required: bool = False, relation: str | None = None
) -> Field:
    return Field(
        name="site",
        label=label,
        reads=Reads.CODE,
        of="WAREHOUSE",
        required=required,
        gives=gives,
        heads=True,
        relation=relation,
    )


_WORK_CENTER: Final = Field(
    name="work_center",
    label="Machine or line it runs on",
    reads=Reads.CODE,
    of="WORK_CENTER",
    gives="what is late also waits until the machine is free; if it needs several: the busiest",
    relation="OCCUPIES",
)
_PRICE_FOR: Final = Field(
    name="price_for",
    label="Quantity the price is for",
    reads=Reads.QUANTITY,
    gives="without it: one",
)
_CURRENCY: Final = Field(name="currency", label="Currency", reads=Reads.CURRENCY)
_LINE: Final = Field(
    name="line", label="Line number", reads=Reads.CODE, gives="tells the parts of one order apart"
)

TABLES: Final[Mapping[str, Table]] = {
    table.key: table
    for table in (
        Table(
            key="products",
            label="Products and components",
            gives="names that emails and people use, and conversion between pieces, boxes, pallets",
            fields=(
                Field(name="code", label="Product code", reads=Reads.CODE, required=True,
                      of="PRODUCT"),
                Field(name="name", label="Name", reads=Reads.TEXT, required=True),
                Field(name="unit", label="Unit it is counted in", reads=Reads.UNIT),
                Field(name="box_contains", label="Quantity in a box", reads=Reads.QUANTITY,
                      gives="purchases and stock in boxes"),
                Field(name="pallet_contains", label="Quantity on a pallet", reads=Reads.QUANTITY,
                      gives="purchases and stock on pallets"),
            ),
            states={"PRODUCT": frozenset()},
        ),
        Table(
            key="sites",
            label="Warehouses and plants",
            gives="moving stock from one site to another as a way out",
            fields=(
                Field(name="code", label="Site code", reads=Reads.CODE, required=True,
                      of="WAREHOUSE"),
                Field(name="name", label="Name", reads=Reads.TEXT, required=True),
                Field(name="transfer_cost", label="Transfer cost per unit", reads=Reads.MONEY,
                      gives="without it no transfer from there is proposed"),
                _CURRENCY,
                Field(name="transfer_days", label="Days a transfer takes", reads=Reads.DAYS),
            ),
            states={"WAREHOUSE": frozenset()},
        ),
        Table(
            key="suppliers",
            label="Suppliers",
            gives="names under which emails talk about a supplier",
            fields=(
                Field(name="code", label="Supplier code", reads=Reads.CODE, required=True,
                      of="SUPPLIER"),
                Field(name="name", label="Name", reads=Reads.TEXT, required=True),
                Field(name="other_name", label="Other name", reads=Reads.TEXT,
                      gives="a short name used in emails"),
            ),
            states={"SUPPLIER": frozenset()},
        ),
        Table(
            key="stock",
            label="Stock",
            gives="which orders are safe because the goods are here already",
            fields=(
                *_product(),
                _site("Warehouse", required=True),
                *_quantity("Quantity in stock"),
                Field(name="lot", label="Batch or lot", reads=Reads.CODE,
                      gives="quality problems with one batch only"),
                Field(name="safety_stock", label="Safety stock", reads=Reads.QUANTITY,
                      gives="is kept back when goods are moved"),
            ),
            states={"INVENTORY_LOT": frozenset({"LOT_OF", "STORED_AT"})},
            counted="LOT_OF",
            ages=True,
            needed=True,
        ),
        Table(
            key="purchase_orders",
            label="Open purchase orders",
            gives="what is late when a supplier, a port or a shipment has a problem",
            fields=(
                Field(name="number", label="Purchase order or shipment number", reads=Reads.CODE,
                      required=True, of="SHIPMENT", heads=True,
                      gives="as it appears in emails"),
                _LINE,
                Field(name="supplier", label="Supplier code", reads=Reads.CODE, of="SUPPLIER",
                      heads=True, relation="SENT_BY", gives="what a supplier's failure hits"),
                Field(name="supplier_name", label="Supplier name", reads=Reads.TEXT, heads=True),
                *_product(),
                *_quantity("Quantity ordered"),
                Field(name="received", label="Quantity received already", reads=Reads.QUANTITY),
                Field(name="arrives", label="Expected arrival", reads=Reads.DATE, required=True,
                      heads=True),
                Field(name="promised", label="Arrival first promised", reads=Reads.DATE,
                      gives="shows delays the ERP knows already", heads=True),
                _site("Delivered to", "stock elsewhere needs a transfer first",
                      relation="DESTINED_FOR"),
                Field(name="status", label="Status", reads=Reads.STATUS, heads=True,
                      gives="what has left the supplier is safe when the supplier fails",
                      choices={"planned": "not sent yet", "in_transit": "on the way",
                               "delivered": "received", "cancelled": "cancelled"}),
                Field(name="port", label="Port", reads=Reads.CODE, of="PORT", heads=True,
                      relation="PASSES_THROUGH",
                      gives="what a closed or congested port hits"),
                Field(name="carrier", label="Carrier", reads=Reads.CODE, of="CARRIER", heads=True,
                      relation="TRANSPORTED_BY",
                      gives="what a carrier's problem hits"),
                Field(name="price", label="Price per unit", reads=Reads.MONEY,
                      gives="what cancelling saves"),
                _PRICE_FOR,
                Field(name="value", label="Value of the line", reads=Reads.MONEY,
                      gives="what cancelling saves"),
                Field(name="cancellation_fee", label="Cancellation fee of the order",
                      reads=Reads.MONEY, heads=True,
                      gives="only then is cancelling proposed"),
                _CURRENCY,
            ),
            states={"SHIPMENT": frozenset(
                {"SENT_BY", "CARRIES", "DESTINED_FOR", "PASSES_THROUGH", "TRANSPORTED_BY"})},
            counted="CARRIES",
            ages=True,
            needed=True,
        ),
        Table(
            key="sales_orders",
            label="Open customer orders",
            gives="which customers are hit, how late, and what it costs",
            fields=(
                Field(name="number", label="Order number", reads=Reads.CODE, required=True,
                      of="CUSTOMER_ORDER", heads=True),
                _LINE,
                Field(name="customer", label="Customer code", reads=Reads.CODE, of="CUSTOMER",
                      heads=True, relation="PLACED_BY"),
                Field(name="customer_name", label="Customer name", reads=Reads.TEXT, heads=True),
                *_product(),
                *_quantity("Quantity ordered"),
                Field(name="delivered", label="Quantity delivered already", reads=Reads.QUANTITY),
                Field(name="due", label="Promised delivery date", reads=Reads.DATE, required=True,
                      heads=True),
                _site("Delivered from", "stock elsewhere needs a transfer first",
                      relation="FULFILLED_FROM"),
                Field(name="penalty", label="Cost of a late day", reads=Reads.MONEY, heads=True,
                      gives="without it: the amount in your rules"),
                _CURRENCY,
                Field(name="status", label="Status", reads=Reads.STATUS, heads=True,
                      choices={"open": "to be delivered", "shipped": "delivered",
                               "cancelled": "cancelled"}),
            ),
            states={"CUSTOMER_ORDER": frozenset({"PLACED_BY", "REQUIRES", "FULFILLED_FROM"})},
            counted="REQUIRES",
            ages=True,
            needed=True,
        ),
        Table(
            key="supplier_prices",
            label="Supplier prices",
            gives="buying from another supplier as a way out",
            fields=(
                Field(name="supplier", label="Supplier code", reads=Reads.CODE, required=True,
                      of="SUPPLIER", heads=True),
                Field(name="supplier_name", label="Supplier name", reads=Reads.TEXT, heads=True),
                *_product(),
                Field(name="price", label="Price", reads=Reads.MONEY, required=True),
                _CURRENCY,
                _PRICE_FOR,
                Field(name="unit", label="Unit", reads=Reads.UNIT,
                      gives="without it: the unit of the product, or pieces"),
                Field(name="lead_time", label="Delivery time in days", reads=Reads.DAYS,
                      required=True),
                Field(name="available", label="Quantity they can deliver", reads=Reads.QUANTITY,
                      required=True, gives="one careful guess for all is better than nothing"),
                Field(name="minimum", label="Minimum order", reads=Reads.QUANTITY),
                Field(name="sold_in", label="Sold in multiples of", reads=Reads.QUANTITY),
            ),
            states={"SUPPLIER": frozenset({"SUPPLIES"})},
            counted="SUPPLIES",
        ),
        Table(
            key="recipes",
            label="Bills of material",
            gives="what a late component stops, and how much of it is needed",
            fields=(
                *_product("the product that is made"),
                Field(name="component", label="Component code", reads=Reads.CODE, required=True,
                      of="PRODUCT"),
                Field(name="component_name", label="Component name", reads=Reads.TEXT),
                *_quantity("Quantity of the component"),
                Field(name="makes", label="Quantity it makes", reads=Reads.QUANTITY,
                      gives="without it: one"),
            ),
            states={"PRODUCT": frozenset({"MADE_FROM"})},
            counted="MADE_FROM",
        ),
        Table(
            key="production_orders",
            label="Planned production",
            gives="which production waits for a late component, and which orders wait for it",
            fields=(
                Field(name="number", label="Production order number", reads=Reads.CODE,
                      required=True, of="PRODUCTION_ORDER"),
                *_product(),
                *_quantity("Quantity to make"),
                Field(name="made", label="Quantity made already", reads=Reads.QUANTITY),
                Field(name="starts", label="Start", reads=Reads.DATE, required=True),
                Field(name="ends", label="End", reads=Reads.DATE, required=True),
                _site("Made at"),
                Field(name="status", label="Status", reads=Reads.STATUS,
                      choices={"planned": "not started", "started": "started, has its components",
                               "done": "finished", "cancelled": "cancelled"}),
                _WORK_CENTER,
            ),
            states={"PRODUCTION_ORDER": frozenset({"PRODUCES", "MADE_AT", "OCCUPIES"})},
            counted="PRODUCES",
            ages=True,
        ),
        Table(
            key="capacity",
            label="What can be made besides the plan",
            gives="making more as a way out",
            fields=(
                *_product(),
                _site("Made at", required=True),
                Field(name="days", label="Days it takes", reads=Reads.DAYS, required=True),
                Field(name="available", label="Quantity that can still be made",
                      reads=Reads.QUANTITY, required=True),
                Field(name="unit", label="Unit", reads=Reads.UNIT),
                Field(name="cost", label="Cost per unit besides the components",
                      reads=Reads.MONEY),
                _CURRENCY,
                _WORK_CENTER,
            ),
            states={"PRODUCT": frozenset({"MADE_AT", "OCCUPIES"})},
            counted="MADE_AT",
        ),
        Table(
            key="work_centers",
            label="Machines and lines",
            gives="how many productions a group of machines can work on at the same time",
            fields=(
                Field(name="code", label="Machine or line", reads=Reads.CODE, required=True,
                      of="WORK_CENTER"),
                Field(name="name", label="Name", reads=Reads.TEXT),
                Field(name="parallel", label="How many at the same time", reads=Reads.COUNT,
                      required=True),
            ),
            states={"WORK_CENTER": frozenset()},
        ),
        Table(
            key="reservations",
            label="Stock reserved for orders",
            gives="goods that are promised already are not given to somebody else by accident",
            fields=(
                Field(name="number", label="Order number", reads=Reads.CODE, required=True,
                      of="CUSTOMER_ORDER"),
                *_product(),
                _site("Warehouse", required=True),
                Field(name="lot", label="Batch or lot", reads=Reads.CODE),
                *_quantity("Quantity reserved"),
            ),
            states={"ALLOCATION": frozenset({"ALLOCATES", "FOR_ORDER"})},
            counted="ALLOCATES",
            ages=True,
        ),
    )
}  # fmt: skip
