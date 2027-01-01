"""What TRACER has to know from ERPNext, in the format of the master data import.

    ERPNext                                  TRACER
    Item Price of a supplier                 SUPPLIER --SUPPLIES--> PRODUCT
    Purchase Order still to receive          SHIPMENT; one for each date and warehouse
    Bin                                      INVENTORY_LOT "<item>@<warehouse>"
    Sales Order still to deliver             CUSTOMER_ORDER and what is left of it
    Work Order still to finish               PRODUCTION_ORDER, its product and its components
    Stock Reservation Entry                  ALLOCATION
    BOM (the default one)                    PRODUCT --MADE_FROM--> PRODUCT
    operation of a Work Order or a BOM       --OCCUPIES--> WORK_CENTER, the one it needs longest

A warehouse in ERPNext can be a shelf or a building. For plans each one is a place of its own,
unless ``SAME_PLACE`` says that it belongs to another one: goods inside a place need no transfer.

Everything open is sent every time, and what is left out is over.
"""

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from itertools import groupby
from typing import Any, Final
from zoneinfo import ZoneInfo

from pydantic import Field

from tracer.entrypoints.connector import (
    ConnectorSettings,
    End,
    Export,
    Measure,
    Row,
    longest,
    plain,
)
from tracer.entrypoints.erpnext.client import SUBMITTED, ErpNext
from tracer.modules.knowledge.domain.tables.mapping import unit_called

SOURCE_SYSTEM: Final = "erpnext"
SALE: Final = "Sales Order"
_OVER: Final = ["Completed", "Closed", "Delivered", "Cancelled", "Stopped"]

logger = logging.getLogger(__name__)


class ErpNextSettings(ConnectorSettings):
    erpnext_company: str
    same_place: dict[str, str] = Field(default={})  # "Finished Goods - AC" -> "Stores - AC"


@dataclass(frozen=True, slots=True)
class Item:
    row: Row
    measure: Measure  # of its stock unit
    factors: Mapping[str, Decimal]  # other unit -> how many stock units

    def counted_in(self, unit: str | None) -> Measure | None:
        if unit in (None, "", self.row["stock_uom"]):
            return self.measure
        factor = self.factors.get(str(unit))
        return Measure(self.measure.code, self.measure.per * factor) if factor else None


async def items_of(erpnext: ErpNext, *more: Any) -> tuple[dict[str, Item], list[str]]:
    """The items that are kept in stock, and those in a unit that TRACER cannot express."""
    rows = await erpnext.rows(
        "Item", [["is_stock_item", "=", 1], ["disabled", "=", 0], ["has_variants", "=", 0], *more],
        "item_code", "item_name", "stock_uom", "min_order_qty", "lead_time_days", "safety_stock",
        "purchase_uom", "default_bom",
    )  # fmt: skip
    factors: dict[str, dict[str, Decimal]] = defaultdict(dict)
    names = [["parent", "in", [r["name"] for r in rows]]] if more else []
    for u in await erpnext.rows(
        "UOM Conversion Detail", [["parenttype", "=", "Item"], *names],
        "parent", "uom", "conversion_factor", of="Item",
    ):  # fmt: skip
        factors[u["parent"]][u["uom"]] = Decimal(str(u["conversion_factor"]))
    known, unknown = {}, []
    for row in rows:
        if unit := unit_called(row["stock_uom"]):
            known[row["name"]] = Item(row, Measure(unit), factors[row["name"]])
        else:
            unknown.append(row["name"])
    return known, unknown


async def export(erpnext: ErpNext, now: datetime, *, known: ErpNextSettings) -> Export:
    file = Export(SOURCE_SYSTEM, complete={
        "SHIPMENT": ("SENT_BY", "DESTINED_FOR", "CARRIES"),
        "CUSTOMER_ORDER": ("PLACED_BY", "FULFILLED_FROM", "REQUIRES"),
        "PRODUCTION_ORDER": ("PRODUCES", "MADE_AT", "REQUIRES", "OCCUPIES"),
        "ALLOCATION": ("ALLOCATES", "FOR_ORDER"),
        "SUPPLIER": ("SUPPLIES",),
        "PRODUCT": ("MADE_FROM", "MADE_AT", "OCCUPIES"),
    })  # fmt: skip
    zone = await erpnext.setting("System Settings", "time_zone")
    company = ["company", "=", known.erpnext_company]
    [own] = await erpnext.rows(
        "Company", [["name", "=", known.erpnext_company]], "default_currency"
    )
    transfer: dict[str, Any] = {}
    if known.transfer_cost is not None:
        cost = {"amount": plain(known.transfer_cost), "currency": own["default_currency"]}
        transfer = {"transfer_cost_per_unit": cost, "transfer_days": known.transfer_days}
    warehouses = [
        w["name"]
        for w in await erpnext.rows(
            "Warehouse", [company, ["is_group", "=", 0], ["disabled", "=", 0]],
            "warehouse_type", "is_rejected_warehouse",
        )
        if w["warehouse_type"] != "Transit" and not w["is_rejected_warehouse"]
    ]  # fmt: skip
    places = {w: known.same_place.get(w, w) for w in warehouses}
    sites = {p: file.entity("WAREHOUSE", p, p, **transfer) for p in dict.fromkeys(places.values())}
    items, unknown = await items_of(erpnext)
    if unknown:
        logger.warning("left out, unit not known: %s", ", ".join(sorted(unknown)[:20]))
    suppliers = {
        s["name"]: s["supplier_name"] for s in await erpnext.rows("Supplier", [], "supplier_name")
    }
    run = _Run(
        erpnext, file, company, known, ZoneInfo(zone), now, items, suppliers,
        {w: sites[p] for w, p in places.items()}, own["default_currency"],
    )  # fmt: skip
    await run.purchases()
    sales = await run.sales()
    await run.productions()
    reserved = await run.reservations(sales)
    await run.recipes()
    await run.stock(reserved)
    await run.offers()
    return file


@dataclass
class _Run:
    erpnext: ErpNext
    file: Export
    company: Any
    known: ErpNextSettings
    zone: ZoneInfo
    now: datetime
    items: dict[str, Item]
    suppliers: dict[str, str]
    sites: dict[str, End]  # warehouse -> the place it belongs to
    currency: str
    products: dict[str, End] = field(default_factory=dict)

    def product(self, code: str) -> End | None:
        if code in self.products or code not in self.items:
            return self.products.get(code)
        item = self.items[code]
        self.products[code] = self.file.entity(
            "PRODUCT", code, item.row["item_name"] or code, unit_of_measure=item.measure.code
        )
        return self.products[code]

    def supplier(self, key: str) -> End:
        return self.file.entity("SUPPLIER", key, self.suppliers.get(key, key))

    def moment(self, value: str | None, *, until: bool = False) -> str | None:
        """ERPNext writes the time of its own place. ``until``: a day is over when it ends."""
        if not value:
            return None
        read = datetime.fromisoformat(value)
        if len(value) == len("2027-01-04") and until:
            read = datetime.combine(read, time(23, 59, 59))
        return read.replace(tzinfo=self.zone).isoformat()

    async def _lines(
        self, doctype: str, columns: tuple[str, ...], *fields: str
    ) -> tuple[dict[str, Row], Any]:
        """Open documents and their lines."""
        heads = await self.erpnext.rows(
            doctype, [self.company, ["docstatus", "=", SUBMITTED], ["status", "not in", _OVER]],
            *fields,
        )  # fmt: skip
        lines = await self.erpnext.rows(
            f"{doctype} Item",
            [["parent", "in", [h["name"] for h in heads]]],
            "parent",
            "idx",
            "item_code",
            *columns,
            of=doctype,
        )
        return {h["name"]: h for h in heads}, sorted(lines, key=lambda e: (e["parent"], e["idx"]))

    async def purchases(self) -> None:
        heads, lines = await self._lines(
            "Purchase Order",
            ("qty", "received_qty", "conversion_factor", "schedule_date",
             "expected_delivery_date", "warehouse", "net_amount", "uom"),
            "supplier", "schedule_date",
            "currency", "per_received", "per_billed",
        )  # fmt: skip
        for number, own in groupby(lines, key=lambda e: e["parent"]):
            parts: dict[Any, list[Row]] = defaultdict(list)
            head, of_order = heads[number], list(own)
            for line in of_order:
                if line["qty"] > line["received_qty"]:
                    parts[line["schedule_date"], line["warehouse"]].append(line)
            for (day, warehouse), some in parts.items():
                whole = len(parts) == 1
                changed = {e["expected_delivery_date"] for e in some} - {None}
                shipment = self.file.entity(
                    "SHIPMENT", number if whole else f"{number}/{some[0]['idx']}", number,
                    aliases=[] if whole else [number],
                    status="planned",
                    planned_arrival=self.moment(day),
                    expected_arrival=self.moment(max(changed, default=day)),
                    **(called_off := self._called_off(head, some) if whole else {}),
                )  # fmt: skip
                self.file.relation("SENT_BY", shipment, self.supplier(head["supplier"]))
                if warehouse in self.sites:
                    self.file.relation("DESTINED_FOR", shipment, self.sites[warehouse])
                self._goods(
                    "CARRIES", shipment, some, "received_qty",
                    self._parts(head, some) if called_off else {},
                )  # fmt: skip

    def _called_off(self, head: Row, lines: Iterable[Row]) -> dict[str, Any]:
        """Only before anything came or was billed."""
        percent = self.known.cancellation_percent
        if percent is None or head["per_received"] or head["per_billed"]:
            return {}
        value = sum(Decimal(str(line["net_amount"])) for line in lines)
        money = {"currency": head["currency"]}
        return {
            "purchase_value": {"amount": f"{value:.2f}", **money},
            "cancellation_fee": {"amount": f"{value * percent / 100:.2f}", **money},
        }

    def _parts(self, head: Row, lines: list[Row]) -> dict[str, dict[str, Any]]:
        """What each product cost and is sold in, so that part of a purchase can be called off."""
        if len({line["item_code"] for line in lines}) < len(lines):
            return {}  # which of two lines of one product would it be?
        found = {}
        for line in lines:
            item = self.items.get(line["item_code"])
            if item and (sold_in := item.counted_in(line["uom"])):
                value = {"amount": f"{line['net_amount']:.2f}", "currency": head["currency"]}
                found[line["item_code"]] = {"value": value, "sold_in": sold_in.amount(1)}
        return found

    async def sales(self) -> set[str]:
        heads, lines = await self._lines(
            SALE,
            ("qty", "delivered_qty", "conversion_factor", "delivery_date", "warehouse"),
            "customer",
            "customer_name",
            "delivery_date",
        )
        orders = set()
        for number, own in groupby(lines, key=lambda e: e["parent"]):
            head, open_ = heads[number], [e for e in own if e["qty"] > e["delivered_qty"]]
            if not open_:
                continue
            orders.add(number)
            due = min((e["delivery_date"] for e in open_ if e["delivery_date"]), default=None)
            order = self.file.entity(
                "CUSTOMER_ORDER", number, number, status="open",
                promised_date=self.moment(due or head["delivery_date"], until=True),
            )  # fmt: skip
            customer = self.file.entity("CUSTOMER", head["customer"], head["customer_name"])
            self.file.relation("PLACED_BY", order, customer)
            if site := next((self.sites[e["warehouse"]] for e in open_
                             if e["warehouse"] in self.sites), None):  # fmt: skip
                self.file.relation("FULFILLED_FROM", order, site)
            self._goods("REQUIRES", order, open_, "delivered_qty")
        return orders

    def _goods(
        self, relation: str, owner: End, lines: Iterable[Row], less: str,
        more: Mapping[str, dict[str, Any]] | None = None,
    ) -> None:  # fmt: skip
        left: dict[str, float] = defaultdict(float)
        for line in lines:
            left[line["item_code"]] += (line["qty"] - line[less]) * line["conversion_factor"]
        for code, quantity in left.items():
            if item := self.product(code):
                amount = self.items[code].measure.amount(quantity)
                self.file.relation(
                    relation, owner, item, quantity=amount, **(more or {}).get(code, {})
                )

    async def productions(self) -> None:
        heads, lines = await self._lines(
            "Work Order", ("required_qty", "transferred_qty"),
            "production_item", "qty", "produced_qty", "status",
            "planned_start_date", "planned_end_date", "expected_delivery_date", "fg_warehouse",
            "source_warehouse",
        )  # fmt: skip
        parts = {n: list(own) for n, own in groupby(lines, key=lambda e: e["parent"])}
        made: dict[str, End] = {}
        for number, head in heads.items():
            item = self.product(head["production_item"])
            if item is None:
                continue
            started = head["status"] == "In Process"
            end = head["planned_end_date"] or head["expected_delivery_date"]
            order = self.file.entity(
                "PRODUCTION_ORDER", number, number, status="started" if started else "planned",
                planned_start=self.moment(head["planned_start_date"]),
                planned_finish=self.moment(end or head["planned_start_date"]),
            )  # fmt: skip
            measure = self.items[head["production_item"]].measure
            left = measure.amount(head["qty"] - head["produced_qty"])
            self.file.relation("PRODUCES", order, item, quantity=left)
            if site := self.sites.get(head["fg_warehouse"]):
                self.file.relation("MADE_AT", order, site)
            for part in parts.get(number, ()):
                needed = part["required_qty"] - part["transferred_qty"]
                if needed > 0 and (component := self.product(part["item_code"])):
                    amount = self.items[part["item_code"]].measure.amount(needed)
                    self.file.relation("REQUIRES", order, component, quantity=amount)
            made[number] = order
        await self._occupied("Work Order", made)

    async def _occupied(self, doctype: str, by: Mapping[str, End]) -> None:
        operations = await self.erpnext.rows(
            f"{doctype} Operation", [["parent", "in", list(by)]],
            "parent", "workstation", "time_in_mins", of=doctype,
        )  # fmt: skip
        found = longest(
            (o["parent"], o["workstation"], o["time_in_mins"])
            for o in operations
            if o["workstation"]
        )
        lanes = {
            w["name"]: w["production_capacity"]
            for w in await self.erpnext.rows("Workstation", [], "production_capacity")
        } if found else {}  # fmt: skip
        for name, station in found.items():
            there = self.file.entity(
                "WORK_CENTER", station, station, parallel=max(1, lanes.get(station) or 1)
            )
            self.file.relation("OCCUPIES", by[name], there)

    async def reservations(self, sales: set[str]) -> dict[tuple[str, str], float]:
        """Returns what is reserved for anything else: not for TRACER to give away."""
        other: dict[tuple[str, str], float] = defaultdict(float)
        taken: dict[tuple[str, str, End], float] = defaultdict(float)
        for r in await self.erpnext.rows(
            "Stock Reservation Entry", [self.company, ["docstatus", "=", SUBMITTED]],
            "item_code", "warehouse", "voucher_type", "voucher_no", "reserved_qty",
            "delivered_qty",
        ):  # fmt: skip
            quantity, site = r["reserved_qty"] - r["delivered_qty"], self.sites.get(r["warehouse"])
            if site is None or r["item_code"] not in self.items:
                continue
            if r["voucher_type"] == SALE and r["voucher_no"] in sales:
                taken[r["voucher_no"], r["item_code"], site] += quantity
            else:
                other[r["item_code"], site[1]] += quantity
        for (order, code, site), quantity in taken.items():
            if quantity > 0 and self.product(code):
                name = f"{order}:{code}@{site[1]}"
                allocation = self.file.entity("ALLOCATION", name, name, status="reserved")
                self.file.relation(
                    "ALLOCATES", allocation, ("INVENTORY_LOT", f"{code}@{site[1]}"),
                    quantity=self.items[code].measure.amount(quantity),
                )  # fmt: skip
                self.file.relation("FOR_ORDER", allocation, ("CUSTOMER_ORDER", order))
        return other

    async def recipes(self) -> None:
        boms = await self.erpnext.rows(
            "BOM", [self.company, ["docstatus", "=", SUBMITTED], ["is_active", "=", 1],
                    ["is_default", "=", 1]],
            "item", "quantity", "base_operating_cost",
        )  # fmt: skip
        parts: dict[str, list[Row]] = defaultdict(list)
        for part in await self.erpnext.rows(
            "BOM Item", [["parent", "in", [b["name"] for b in boms]]],
            "parent", "item_code", "stock_qty", of="BOM",
        ):  # fmt: skip
            parts[part["parent"]].append(part)
        fg = await self.erpnext.setting("Manufacturing Settings", "default_fg_warehouse")
        site = self.sites.get(fg or "") or next(iter(self.sites.values()), None)
        occupying: dict[str, End] = {}
        for bom in boms:
            if (made := self.product(bom["item"])) is None:
                continue
            occupying[bom["name"]] = made
            item = self.items[bom["item"]]
            for part in parts[bom["name"]]:
                if component := self.product(part["item_code"]):
                    self.file.relation(
                        "MADE_FROM", made, component,
                        quantity=self.items[part["item_code"]].measure.amount(part["stock_qty"]),
                        makes=item.measure.amount(bom["quantity"]),
                    )  # fmt: skip
            if self.known.assumed_production and site:
                cost = Decimal(str(bom["base_operating_cost"] or 0)) / Decimal(str(bom["quantity"]))
                self.file.relation(
                    "MADE_AT", made, site, days=item.row["lead_time_days"] or 0,
                    cost_per_unit={"amount": plain(cost), "currency": self.currency},
                    available_quantity=Measure(item.measure.code).amount(
                        self.known.assumed_production
                    ),
                )  # fmt: skip
        await self._occupied("BOM", occupying)

    async def stock(self, reserved: Mapping[tuple[str, str], float]) -> None:
        there: dict[tuple[str, str], float] = defaultdict(float)
        for b in await self.erpnext.rows(
            "Bin", [["warehouse", "in", list(self.sites)]], "item_code", "warehouse", "actual_qty"
        ):
            there[b["item_code"], self.sites[b["warehouse"]][1]] += b["actual_qty"]
        places = dict.fromkeys(self.sites.values())
        for code in dict.fromkeys([*self.products, *(c for c, _ in there)]):
            if (item := self.product(code)) is None:
                continue
            measure, safety = self.items[code].measure, self.items[code].row["safety_stock"]
            for site in places:
                here = code, site[1]
                free = max(0.0, there.get(here, 0.0) - reserved.get(here, 0.0))
                name = f"{code}@{site[1]}"
                lot = self.file.entity("INVENTORY_LOT", name, name)
                self.file.relation(
                    "LOT_OF", lot, item, quantity=measure.amount(free),
                    safety_stock=measure.amount(safety) if safety else None,
                )  # fmt: skip
                self.file.relation("STORED_AT", lot, site)

    async def offers(self) -> None:
        today = f"{self.now.astimezone(self.zone):%Y-%m-%d}"
        seen = set()
        for p in await prices_of(self.erpnext, today):
            code, supply = p["item_code"], self.known.assumed_supply
            if code not in self.products or (p["supplier"], code) in seen:
                continue
            item = self.items[code]
            own, sold_in = Measure(item.measure.code), item.counted_in(p["uom"])
            if sold_in is None:
                continue
            seen.add((p["supplier"], code))
            least = item.row["min_order_qty"]
            self.file.relation(
                "SUPPLIES", self.supplier(p["supplier"]), self.products[code],
                unit_price={"amount": plain(Decimal(str(p["price_list_rate"]))),
                            "currency": p["currency"]},
                sold_in=None if sold_in == own else sold_in.amount(1),
                lead_time_days=p["lead_time_days"] or item.row["lead_time_days"] or 0,
                minimum_order=item.measure.amount(least) if least else None,
                available_quantity=own.amount(supply) if supply else None,
            )  # fmt: skip


async def prices_of(erpnext: ErpNext, today: str, *more: Any) -> list[Row]:
    """What suppliers ask today; the newest price list entry first."""
    found = await erpnext.rows(
        "Item Price", [["buying", "=", 1], ["supplier", "is", "set"], *more],
        "item_code", "supplier", "uom", "currency", "price_list_rate", "lead_time_days",
        "valid_from", "valid_upto", "price_list",
    )  # fmt: skip
    valid = [
        p for p in found
        if (p["valid_from"] or today) <= today <= (p["valid_upto"] or today)
        and p["price_list_rate"]
    ]  # fmt: skip
    return sorted(valid, key=lambda p: p["valid_from"] or "", reverse=True)
