"""What TRACER has to know from Odoo, in the format of the master data import.

    Odoo                                     TRACER
    vendor price list                        SUPPLIER --SUPPLIES--> PRODUCT
    receipt (stock.picking, incoming)        SHIPMENT, its supplier, warehouse and goods
    stock per warehouse                      INVENTORY_LOT "<product>@<warehouse>"
    confirmed sales order still to deliver   CUSTOMER_ORDER and what is left of it
    manufacturing order still to finish      PRODUCTION_ORDER, its product and its components
    reserved quantity of its delivery        ALLOCATION, also of what a production takes
    bill of materials                        PRODUCT --MADE_FROM--> PRODUCT
    work order, operation of a bill          --OCCUPIES--> WORK_CENTER, the one it needs longest

Everything open is sent every time, and what is left out is over. Stock is sent as zero where
nothing is left. What was finished in the last days is sent once more as finished. A product in a
unit that TRACER cannot express is left out, with a warning in the log.
"""

import logging
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from tracer.entrypoints.connector import (
    ConnectorSettings,
    End,
    Export,
    Measure,
    Row,
    longest,
    plain,
)
from tracer.entrypoints.odoo.client import Odoo
from tracer.entrypoints.odoo.units import Units, units_of

SOURCE_SYSTEM: Final = "odoo"
RECENT: Final = timedelta(days=14)
OPEN: Final = ("state", "not in", ["done", "cancel"])

logger = logging.getLogger(__name__)


def moment(value: str) -> str:
    """Odoo writes UTC without saying so."""
    return value.replace(" ", "T") + "Z"


def supplier_key(partner: int) -> str:
    return f"SUPPLIER-{partner}"


def product_keys(products: Iterable[Row]) -> dict[int, str]:
    """The internal reference where it says which product is meant, else Odoo's own number."""
    rows = list(products)
    used = Counter(p["default_code"] for p in rows)
    return {
        p["id"]: p["default_code"]
        if p["default_code"] and used[p["default_code"]] == 1
        else f"PRODUCT-{p['id']}"
        for p in rows
    }


async def has_manufacturing(odoo: Odoo) -> bool:
    return bool(await odoo.rows("ir.model", [("model", "=", "mrp.production")], "model"))


async def export(odoo: Odoo, now: datetime, *, known: ConnectorSettings) -> Export:
    number, currency = await odoo.company()
    company = ("company_id", "in", [number, False])
    making = await has_manufacturing(odoo)
    file = Export(SOURCE_SYSTEM, complete={
        "SHIPMENT": ("SENT_BY", "DESTINED_FOR", "CARRIES"),
        "CUSTOMER_ORDER": ("PLACED_BY", "FULFILLED_FROM", "REQUIRES"),
        "PRODUCTION_ORDER": ("PRODUCES", "MADE_AT", "REQUIRES", "OCCUPIES"),
        "ALLOCATION": ("ALLOCATES", "FOR_ORDER"),
        "SUPPLIER": ("SUPPLIES",),
        "PRODUCT": ("MADE_FROM", "MADE_AT", "OCCUPIES"),
    })  # fmt: skip

    transfer: dict[str, Any] = {}
    if known.transfer_cost is not None:
        cost = {"amount": plain(known.transfer_cost), "currency": currency}
        transfer = {"transfer_cost_per_unit": cost, "transfer_days": known.transfer_days}
    warehouses = {
        w["id"]: file.entity("WAREHOUSE", w["code"], w["name"], **transfer)
        for w in await odoo.rows("stock.warehouse", [company], "code", "name")
    }
    variants = await odoo.rows(
        "product.product", [("type", "=", "consu"), company],
        "default_code", "name", "uom_id", "product_tmpl_id",
    )  # fmt: skip
    types = {
        t["id"]: t["warehouse_id"][0]
        for t in await odoo.rows("stock.picking.type", [company], "warehouse_id")
        if t["warehouse_id"] and t["warehouse_id"][0] in warehouses
    }
    units = await units_of(odoo)
    run = _Run(
        odoo, file, company, f"{now - RECENT:%Y-%m-%d %H:%M:%S}", known, warehouses, types, units,
        product_keys(variants), {p["id"]: p for p in variants},
    )  # fmt: skip
    await run.receipts()
    await run.orders()
    if making:
        await run.productions()
        await run.recipes()
    await run.stock()
    await run.offers(f"{now:%Y-%m-%d}")
    if run.skipped:
        logger.warning("left out, unit not known: %s", ", ".join(sorted(run.skipped)[:20]))
    return file


@dataclass
class _Run:
    odoo: Odoo
    file: Export
    company: Any
    since: str
    known: ConnectorSettings
    warehouses: dict[int, End]
    types: dict[int, int]  # kind of transfer -> its warehouse
    units: Units
    keys: dict[int, str]
    variants: dict[int, Row]
    products: dict[int, End] = field(default_factory=dict)  # those that anything else mentions
    # What is reserved in a warehouse for orders and productions that are exported.
    reserved: dict[tuple[int, int], float] = field(default_factory=lambda: defaultdict(float))
    skipped: set[str] = field(default_factory=set)

    def product(self, number: int) -> End | None:
        if number in self.products or number not in self.variants:
            return self.products.get(number)
        measure = self.units.measures.get(self.variants[number]["uom_id"][0])
        if measure is None:
            self.skipped.add(self.keys[number])
            return None
        self.products[number] = self.file.entity(
            "PRODUCT", self.keys[number], self.variants[number]["name"],
            unit_of_measure=measure.code,
        )  # fmt: skip
        return self.products[number]

    def measure(self, number: int) -> Measure:
        return self.units.measures[self.variants[number]["uom_id"][0]]

    def supplier(self, partner: list[Any]) -> End:
        return self.file.entity("SUPPLIER", supplier_key(partner[0]), partner[1])

    async def receipts(self) -> None:
        receipts = await self.odoo.rows(
            "stock.picking",
            [("picking_type_code", "=", "incoming"), self.company, ("partner_id", "!=", False),
             "|", OPEN, ("write_date", ">=", self.since)],
            "name", "partner_id", "state", "scheduled_date", "date_deadline", "picking_type_id",
        )  # fmt: skip
        moves = await self.odoo.rows(
            "stock.move",
            [("picking_id", "in", [r["id"] for r in receipts]), ("state", "!=", "cancel")],
            "picking_id", "product_id", "product_qty", "purchase_line_id",
        )  # fmt: skip
        values, lines = await self._can_be_cancelled(moves)
        over = {"done": "delivered", "cancel": "cancelled"}
        shipments = {}
        for r in receipts:
            shipments[r["id"]] = shipment = self.file.entity(
                "SHIPMENT", r["name"], r["name"],
                status=over.get(r["state"], "planned"),
                planned_arrival=moment(r["date_deadline"] or r["scheduled_date"]),
                expected_arrival=moment(r["scheduled_date"]),
                **values.get(r["id"], {}),
            )  # fmt: skip
            self.file.relation("SENT_BY", shipment, self.supplier(r["partner_id"]))
            if site := self.types.get(r["picking_type_id"][0]):
                self.file.relation("DESTINED_FOR", shipment, self.warehouses[site])
        goods: dict[tuple[int, int], float] = defaultdict(float)
        for m in moves:
            goods[m["picking_id"][0], m["product_id"][0]] += m["product_qty"]
        for (receipt, number), quantity in goods.items():
            if (item := self.product(number)) and quantity > 0:
                amount = self.measure(number).amount(quantity)
                self.file.relation(
                    "CARRIES", shipments[receipt], item, quantity=amount,
                    **lines.get((receipt, number), {}),
                )  # fmt: skip

    async def _can_be_cancelled(
        self, moves: Iterable[Row]
    ) -> tuple[dict[int, dict[str, Any]], dict[tuple[int, int], dict[str, Any]]]:
        """Receipt -> what is saved and lost by calling off its purchase, and of each product, so
        that part of it can be called off. Only where the receipt is all of the purchase."""
        percent = self.known.cancellation_percent
        line_of = {m["purchase_line_id"][0]: m["picking_id"][0] for m in moves
                   if m["purchase_line_id"]}  # fmt: skip
        if percent is None or not line_of:
            return {}, {}
        lines = await self.odoo.rows(
            "purchase.order.line", [("order_id.order_line", "in", list(line_of))],
            "order_id", "price_subtotal", "qty_received", "currency_id", "product_id",
            "product_uom",
        )  # fmt: skip
        purchases: dict[int, list[Row]] = defaultdict(list)
        for line in lines:
            purchases[line["order_id"][0]].append(line)
        found, parts = {}, {}
        for own in purchases.values():
            receipts = {line_of.get(line["id"], 0) for line in own}  # 0: not coming any more
            if len(receipts) == 1 and not any(line["qty_received"] for line in own):
                value = sum(Decimal(str(line["price_subtotal"])) for line in own)
                money = {"currency": own[0]["currency_id"][1]}
                [receipt] = receipts
                found[receipt] = {
                    "purchase_value": {"amount": f"{value:.2f}", **money},
                    "cancellation_fee": {"amount": f"{value * percent / 100:.2f}", **money},
                }
                if len({line["product_id"][0] for line in own}) < len(own):
                    continue  # which of two lines of one product would it be?
                for line in own:
                    if sold_in := self.units.measures.get(line["product_uom"][0]):
                        parts[receipt, line["product_id"][0]] = {
                            "value": {"amount": f"{line['price_subtotal']:.2f}", **money},
                            "sold_in": sold_in.amount(1),
                        }
        return found, parts

    async def orders(self) -> None:
        moves = await self.odoo.rows(
            "stock.move",
            [("sale_line_id", "!=", False), ("picking_code", "=", "outgoing"), OPEN, self.company],
            "product_id", "product_qty", "product_uom_qty", "quantity", "sale_line_id",
        )  # fmt: skip
        lines = await self.odoo.rows(
            "sale.order.line", [("id", "in", [m["sale_line_id"][0] for m in moves])], "order_id"
        )
        order_of = {line["id"]: line["order_id"][0] for line in lines}
        orders = await self.odoo.rows(
            "sale.order",
            [self.company, "|", ("id", "in", list(set(order_of.values()))),
             "&", ("write_date", ">=", self.since), "|", ("state", "=", "cancel"),
             ("delivery_status", "=", "full")],
            "name", "partner_id", "state", "commitment_date", "expected_date", "warehouse_id",
            "effective_date", "delivery_status",
        )  # fmt: skip
        known: dict[int, tuple[End, int | None]] = {}
        for o in orders:
            done = o["delivery_status"] == "full" and o["effective_date"]
            due = o["commitment_date"] or o["expected_date"]
            order = self.file.entity(
                "CUSTOMER_ORDER", o["name"], o["name"],
                status="cancelled" if o["state"] == "cancel" else "shipped" if done else "open",
                promised_date=moment(due) if due else None,
                delivered_at=moment(done) if done else None,
            )  # fmt: skip
            partner = o["partner_id"]
            customer = self.file.entity("CUSTOMER", f"CUSTOMER-{partner[0]}", partner[1])
            self.file.relation("PLACED_BY", order, customer)
            site = o["warehouse_id"][0] if o["warehouse_id"] else None
            if site in self.warehouses:
                self.file.relation("FULFILLED_FROM", order, self.warehouses[site])
            known[o["id"]] = order, site if site in self.warehouses else None
        for m in moves:
            m["for"] = order_of[m["sale_line_id"][0]]
        self._needs(moves, known)

    async def productions(self) -> None:
        productions = await self.odoo.rows(
            "mrp.production",
            [self.company, "|", ("state", "in", ["confirmed", "progress", "to_close"]),
             "&", ("write_date", ">=", self.since), ("state", "in", ["done", "cancel"])],
            "name", "state", "product_id", "product_qty", "product_uom_qty", "qty_produced",
            "date_start", "date_finished", "picking_type_id",
        )  # fmt: skip
        states = {"confirmed": "planned", "done": "done", "cancel": "cancelled"}
        known: dict[int, tuple[End, int | None]] = {}
        for p in productions:
            made = p["product_id"][0]
            left = p["product_uom_qty"] * (1 - p["qty_produced"] / p["product_qty"])
            order = self.file.entity(
                "PRODUCTION_ORDER", p["name"], p["name"],
                status=states.get(p["state"], "started"),
                planned_start=moment(p["date_start"]) if p["date_start"] else None,
                planned_finish=moment(p["date_finished"]) if p["date_finished"] else None,
            )  # fmt: skip
            if (item := self.product(made)) and left > 0:
                amount = self.measure(made).amount(left)
                self.file.relation("PRODUCES", order, item, quantity=amount)
            site = self.types.get(p["picking_type_id"][0])
            if site:
                self.file.relation("MADE_AT", order, self.warehouses[site])
            known[p["id"]] = order, site
        moves = await self.odoo.rows(
            "stock.move", [("raw_material_production_id", "in", list(known)), OPEN],
            "product_id", "product_qty", "product_uom_qty", "quantity",
            "raw_material_production_id",
        )  # fmt: skip
        for m in moves:
            m["for"] = m["raw_material_production_id"][0]
        self._needs(moves, known)
        for number, center in longest(
            (w["production_id"][0], tuple(w["workcenter_id"]), w["duration_expected"])
            for w in await self.odoo.rows(
                "mrp.workorder", [("production_id", "in", list(known)), OPEN],
                "production_id", "workcenter_id", "duration_expected",
            )
        ).items():  # fmt: skip
            self._occupies(known[number][0], center)

    def _occupies(self, what: End, center: tuple[int, str]) -> None:
        there = self.file.entity("WORK_CENTER", f"WORKCENTER-{center[0]}", center[1])
        self.file.relation("OCCUPIES", what, there)

    def _needs(self, moves: Iterable[Row], known: dict[int, tuple[End, int | None]]) -> None:
        """What an order or a production still needs, and what is reserved for it already."""
        left: dict[tuple[int, int], float] = defaultdict(float)
        held: dict[tuple[int, int], float] = defaultdict(float)
        for m in moves:
            left[m["for"], m["product_id"][0]] += m["product_qty"]
            if m["product_uom_qty"]:  # what is reserved is in the unit of the move
                own = m["product_qty"] / m["product_uom_qty"]
                held[m["for"], m["product_id"][0]] += m["quantity"] * own
        for (number, goods), quantity in left.items():
            item = self.product(goods)
            if item is None or number not in known or quantity <= 0:
                continue
            order, site = known[number]
            amount = self.measure(goods).amount
            self.file.relation("REQUIRES", order, item, quantity=amount(quantity))
            if site is None:
                continue
            taken = held[number, goods]
            self.reserved[goods, site] += taken
            name = f"{order[1]}:{item[1]}"
            allocation = self.file.entity(
                "ALLOCATION", name, name, status="reserved" if taken > 0 else "released"
            )
            if taken > 0:
                lot = "INVENTORY_LOT", f"{item[1]}@{self.warehouses[site][1]}"
                self.file.relation("ALLOCATES", allocation, lot, quantity=amount(taken))
            self.file.relation("FOR_ORDER", allocation, order)

    async def recipes(self) -> None:
        boms = await self.odoo.rows(
            "mrp.bom", [("type", "=", "normal"), self.company],
            "product_tmpl_id", "product_id", "product_qty", "product_uom_id", "produce_delay",
            "picking_type_id",
        )  # fmt: skip
        lines: dict[int, list[Row]] = defaultdict(list)
        for line in await self.odoo.rows(
            "mrp.bom.line", [("bom_id", "in", [b["id"] for b in boms])],
            "bom_id", "product_id", "product_qty", "product_uom_id",
            "bom_product_template_attribute_value_ids",
        ):  # fmt: skip
            lines[line["bom_id"][0]].append(line)
        centers = longest(
            (o["bom_id"][0], tuple(o["workcenter_id"]), o["time_cycle"])
            for o in await self.odoo.rows(
                "mrp.routing.workcenter", [("bom_id", "in", list(lines))],
                "bom_id", "workcenter_id", "time_cycle",
            )
        )  # fmt: skip
        variants_of: dict[int, list[int]] = defaultdict(list)
        for number, variant in self.variants.items():
            variants_of[variant["product_tmpl_id"][0]].append(number)
        measures, seen = self.units.measures, set()
        for bom in boms:  # in Odoo's own order of preference; the first of a product counts
            parts, makes = lines[bom["id"]], measures.get(bom["product_uom_id"][0])
            one = bom["product_id"]
            made = [one[0]] if one else variants_of[bom["product_tmpl_id"][0]]
            if any(p["bom_product_template_attribute_value_ids"] for p in parts) or not makes:
                self.skipped.update(self.keys[n] for n in made if n in self.keys)
                continue
            for number in made:
                if number in seen or (item := self.product(number)) is None:
                    continue
                seen.add(number)
                if bom["id"] in centers:
                    self._occupies(item, centers[bom["id"]])
                for part in parts:
                    component = self.product(part["product_id"][0])
                    measure = measures.get(part["product_uom_id"][0])
                    if component and measure:
                        self.file.relation(
                            "MADE_FROM", item, component,
                            quantity=measure.amount(part["product_qty"]),
                            makes=makes.amount(bom["product_qty"]),
                        )  # fmt: skip
                site = self.types.get(bom["picking_type_id"][0]) if bom["picking_type_id"] else None
                site = site or next(iter(self.warehouses))
                if self.known.assumed_production:
                    self.file.relation(
                        "MADE_AT", item, self.warehouses[site], days=bom["produce_delay"],
                        available_quantity=Measure(self.measure(number).code).amount(
                            self.known.assumed_production
                        ),
                    )  # fmt: skip

    async def stock(self) -> None:
        """One lot per product and warehouse: which shelf or batch to take is decided there."""
        there: dict[tuple[int, int], float] = defaultdict(float)
        for q in await self.odoo.rows(
            "stock.quant",
            [("location_id.usage", "=", "internal"),
             ("warehouse_id", "in", list(self.warehouses))],
            "product_id", "warehouse_id", "quantity", "reserved_quantity",
        ):  # fmt: skip
            # What is reserved for anything not exported is not for TRACER to give away.
            free = q["quantity"] - q["reserved_quantity"]
            there[q["product_id"][0], q["warehouse_id"][0]] += free
        for number in dict.fromkeys([*self.products, *(n for n, _ in there)]):
            if (item := self.product(number)) is None:
                continue
            for site, warehouse in self.warehouses.items():
                quantity = there.get((number, site), 0.0) + self.reserved.get((number, site), 0.0)
                name = f"{item[1]}@{warehouse[1]}"
                lot = self.file.entity("INVENTORY_LOT", name, name)
                amount = self.measure(number).amount(max(0.0, quantity))
                self.file.relation("LOT_OF", lot, item, quantity=amount)
                self.file.relation("STORED_AT", lot, warehouse)

    async def offers(self, today: str) -> None:
        variants: dict[int, list[int]] = defaultdict(list)
        for number in self.products:
            variants[self.variants[number]["product_tmpl_id"][0]].append(number)
        offers = await self.odoo.rows(
            "product.supplierinfo",
            [("product_tmpl_id", "in", list(variants)), self.company,
             "|", ("date_end", "=", False), ("date_end", ">=", today)],
            "partner_id", "product_id", "product_tmpl_id", "price", "currency_id", "delay",
            "min_qty", "product_uom",
        )  # fmt: skip
        seen = set()
        for o in offers:  # in Odoo's own order of preference; the first price of a supplier counts
            one = o["product_id"]
            sold_in = self.units.measures.get(o["product_uom"][0])
            for number in [one[0]] if one else variants[o["product_tmpl_id"][0]]:
                known = (o["partner_id"][0], number) in seen or number not in self.products
                if known or sold_in is None or not o["price"]:
                    continue
                seen.add((o["partner_id"][0], number))
                own, supply = Measure(self.measure(number).code), self.known.assumed_supply
                self.file.relation(
                    "SUPPLIES", self.supplier(o["partner_id"]), self.products[number],
                    unit_price={"amount": plain(Decimal(str(o["price"]))),
                                "currency": o["currency_id"][1]},
                    sold_in=None if sold_in == own else sold_in.amount(1),
                    lead_time_days=o["delay"],
                    minimum_order=sold_in.amount(o["min_qty"]),
                    available_quantity=own.amount(supply) if supply else None,
                )  # fmt: skip
