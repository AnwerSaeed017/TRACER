"""What TRACER has to know from Odoo, in the format of the master data import.

    Odoo                                     TRACER
    vendor price list                        SUPPLIER --SUPPLIES--> PRODUCT
    receipt (stock.picking, incoming)        SHIPMENT, its supplier, warehouse and goods
    stock per warehouse                      INVENTORY_LOT "<product>@<warehouse>"
    confirmed sales order still to deliver   CUSTOMER_ORDER and what is left of it
    reserved quantity of its delivery        ALLOCATION

Everything open is sent every time, with zero where nothing is left, so the import never has to
guess what disappeared. What was finished in the last days is sent once more as finished. Products
that are not counted in single units are left out: plans count pieces.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from tracer.entrypoints.odoo.client import Odoo, Row

SOURCE_SYSTEM: Final = "odoo"
RECENT: Final = timedelta(days=14)
COUNTED: Final = "Units"
OPEN: Final = ("state", "not in", ["done", "cancel"])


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


@dataclass(frozen=True, slots=True)
class Known:
    """What plans need and Odoo has no field for. Left out, TRACER does not consider buying or
    transferring, and says so on the case."""

    supply: int | None = None  # pieces a supplier can deliver
    transfer_cost: Decimal | None = None  # per piece, in the company's currency
    transfer_days: int = 1


class _File:
    def __init__(self) -> None:
        self.entities: dict[tuple[str, str], Row] = {}
        self.relations: list[Row] = []

    def entity(self, kind: str, key: str, name: str, **attributes: Any) -> tuple[str, str]:
        kept = {k: v for k, v in attributes.items() if v not in (None, False)}
        self.entities[kind, key] = {"type": kind, "key": key, "name": name, "attributes": kept}
        return kind, key

    def relation(
        self, kind: str, source: tuple[str, str], target: tuple[str, str], **attributes: Any
    ) -> None:
        ends = {end: {"type": t, "key": k} for end, (t, k) in (("from", source), ("to", target))}
        self.relations.append({"type": kind, **ends, "attributes": attributes})


def each(amount: float) -> dict[str, str]:
    return {"amount": f"{amount:.3f}".rstrip("0").rstrip("."), "unit": "EACH"}


async def export(odoo: Odoo, now: datetime, *, known: Known) -> dict[str, Any]:
    number, currency = await odoo.company()
    company = ("company_id", "in", [number, False])
    since = f"{now - RECENT:%Y-%m-%d %H:%M:%S}"
    file = _File()

    transfer: dict[str, Any] = {}
    if known.transfer_cost is not None:
        cost = {"amount": str(known.transfer_cost), "currency": currency}
        transfer = {"transfer_cost_per_unit": cost, "transfer_days": known.transfer_days}
    warehouses = {
        w["id"]: file.entity("WAREHOUSE", w["code"], w["name"], **transfer)
        for w in await odoo.rows("stock.warehouse", [company], "code", "name")
    }
    variants = await odoo.rows(
        "product.product", [("type", "=", "consu"), company],
        "default_code", "name", "uom_id", "product_tmpl_id",
    )  # fmt: skip
    keys = product_keys(variants)
    counted = {p["id"]: p for p in variants if p["uom_id"][1] == COUNTED}
    products: dict[int, tuple[str, str]] = {}

    def product(number: int) -> tuple[str, str] | None:
        if number in counted and number not in products:
            products[number] = file.entity(
                "PRODUCT", keys[number], counted[number]["name"], unit_of_measure="EACH"
            )
        return products.get(number)

    await _receipts(odoo, file, company, since, warehouses, product)
    reserved = await _orders(odoo, file, company, since, warehouses, product)
    await _stock(odoo, file, warehouses, product, reserved)
    await _offers(odoo, file, company, f"{now:%Y-%m-%d}", products, counted, known)
    return {
        "source_system": SOURCE_SYSTEM,
        "entities": list(file.entities.values()),
        "relations": file.relations,
    }


def _supplier(file: _File, partner: list[Any]) -> tuple[str, str]:
    return file.entity("SUPPLIER", supplier_key(partner[0]), partner[1])


async def _receipts(
    odoo: Odoo, file: _File, company: Any, since: str, warehouses: Mapping[int, Any], product: Any
) -> None:
    receipts = await odoo.rows(
        "stock.picking",
        [("picking_type_code", "=", "incoming"), company, ("partner_id", "!=", False),
         "|", OPEN, ("write_date", ">=", since)],
        "name", "partner_id", "state", "scheduled_date", "date_deadline", "picking_type_id",
    )  # fmt: skip
    types = {
        t["id"]: t["warehouse_id"]
        for t in await odoo.rows("stock.picking.type", [("code", "=", "incoming")], "warehouse_id")
    }
    over = {"done": "delivered", "cancel": "cancelled"}
    shipments = {}
    for r in receipts:
        shipments[r["id"]] = shipment = file.entity(
            "SHIPMENT", r["name"], r["name"],
            status=over.get(r["state"], "planned"),
            planned_arrival=moment(r["date_deadline"] or r["scheduled_date"]),
            expected_arrival=moment(r["scheduled_date"]),
        )  # fmt: skip
        file.relation("SENT_BY", shipment, _supplier(file, r["partner_id"]))
        if (site := types[r["picking_type_id"][0]]) and site[0] in warehouses:
            file.relation("DESTINED_FOR", shipment, warehouses[site[0]])
    goods: dict[tuple[int, int], float] = defaultdict(float)
    for m in await odoo.rows(
        "stock.move",
        [("picking_id", "in", list(shipments)), ("state", "!=", "cancel")],
        "picking_id", "product_id", "product_qty",
    ):  # fmt: skip
        goods[m["picking_id"][0], m["product_id"][0]] += m["product_qty"]
    for (receipt, number), quantity in goods.items():
        if (item := product(number)) and quantity > 0:
            file.relation("CARRIES", shipments[receipt], item, quantity=each(quantity))


async def _orders(
    odoo: Odoo, file: _File, company: Any, since: str, warehouses: Mapping[int, Any], product: Any
) -> dict[tuple[int, int], float]:
    """The open orders. Returns what is reserved for them, by (product, warehouse)."""
    moves = await odoo.rows(
        "stock.move",
        [("sale_line_id", "!=", False), ("picking_code", "=", "outgoing"), OPEN, company],
        "product_id", "product_qty", "quantity", "sale_line_id",
    )  # fmt: skip
    lines = await odoo.rows(
        "sale.order.line", [("id", "in", [m["sale_line_id"][0] for m in moves])], "order_id"
    )
    order_of = {line["id"]: line["order_id"][0] for line in lines}
    orders = await odoo.rows(
        "sale.order",
        [company, "|", ("id", "in", list(set(order_of.values()))),
         "&", ("write_date", ">=", since), "|", ("state", "=", "cancel"),
         ("delivery_status", "=", "full")],
        "name", "partner_id", "state", "commitment_date", "expected_date", "warehouse_id",
        "effective_date", "delivery_status",
    )  # fmt: skip
    known, site_of = {}, {}
    for o in orders:
        done = o["delivery_status"] == "full" and o["effective_date"]
        due = o["commitment_date"] or o["expected_date"]
        known[o["id"]] = order = file.entity(
            "CUSTOMER_ORDER", o["name"], o["name"],
            status="cancelled" if o["state"] == "cancel" else "shipped" if done else "open",
            promised_date=moment(due) if due else None,
            delivered_at=moment(done) if done else None,
        )  # fmt: skip
        partner = o["partner_id"]
        customer = file.entity("CUSTOMER", f"CUSTOMER-{partner[0]}", partner[1])
        file.relation("PLACED_BY", order, customer)
        if o["warehouse_id"] and o["warehouse_id"][0] in warehouses:
            site_of[o["id"]] = o["warehouse_id"][0]
            file.relation("FULFILLED_FROM", order, warehouses[o["warehouse_id"][0]])

    left: dict[tuple[int, int], float] = defaultdict(float)
    held: dict[tuple[int, int], float] = defaultdict(float)
    for m in moves:
        at = order_of[m["sale_line_id"][0]], m["product_id"][0]
        left[at] += m["product_qty"]
        held[at] += m["quantity"]
    reserved: dict[tuple[int, int], float] = defaultdict(float)
    for (number, goods), quantity in left.items():
        item = product(goods)
        if item is None or number not in known:
            continue
        order = known[number]
        file.relation("REQUIRES", order, item, quantity=each(quantity))
        if number in site_of:
            site, taken = site_of[number], held[number, goods]
            reserved[goods, site] += taken
            name = f"{order[1]}:{item[1]}"
            allocation = file.entity(
                "ALLOCATION", name, name, status="reserved" if taken > 0 else "released"
            )
            lot = "INVENTORY_LOT", f"{item[1]}@{warehouses[site][1]}"
            if taken > 0:
                file.relation("ALLOCATES", allocation, lot, quantity=each(taken))
            file.relation("FOR_ORDER", allocation, order)
    return reserved


async def _stock(
    odoo: Odoo,
    file: _File,
    warehouses: Mapping[int, Any],
    product: Any,
    reserved: Mapping[tuple[int, int], float],
) -> None:
    """One lot per product and warehouse: which shelf or batch to take is decided there."""
    there: dict[tuple[int, int], float] = defaultdict(float)
    for q in await odoo.rows(
        "stock.quant",
        [("location_id.usage", "=", "internal"), ("warehouse_id", "in", list(warehouses))],
        "product_id", "warehouse_id", "quantity", "reserved_quantity",
    ):  # fmt: skip
        if product(q["product_id"][0]):
            # What is reserved for anything but a sales order is not for TRACER to give away.
            free = q["quantity"] - q["reserved_quantity"]
            there[q["product_id"][0], q["warehouse_id"][0]] += free
    needed = [number for number, _ in reserved]
    for number in dict.fromkeys([*needed, *(n for n, _ in there)]):
        item = product(number)
        for site, warehouse in warehouses.items():
            quantity = max(0.0, there[number, site] + reserved.get((number, site), 0.0))
            name = f"{item[1]}@{warehouse[1]}"
            lot = file.entity("INVENTORY_LOT", name, name)
            file.relation("LOT_OF", lot, item, quantity=each(quantity))
            file.relation("STORED_AT", lot, warehouse)


async def _offers(
    odoo: Odoo,
    file: _File,
    company: Any,
    today: str,
    products: Mapping[int, tuple[str, str]],
    counted: Mapping[int, Row],
    known: Known,
) -> None:
    variants: dict[int, list[int]] = defaultdict(list)
    for number in products:
        variants[counted[number]["product_tmpl_id"][0]].append(number)
    offers = await odoo.rows(
        "product.supplierinfo",
        [("product_tmpl_id", "in", list(variants)), company,
         "|", ("date_end", "=", False), ("date_end", ">=", today)],
        "partner_id", "product_id", "product_tmpl_id", "price", "currency_id", "delay", "min_qty",
    )  # fmt: skip
    seen = set()
    for o in offers:  # in Odoo's own order of preference; the first price of a supplier counts
        one = o["product_id"]
        for number in [one[0]] if one else variants[o["product_tmpl_id"][0]]:
            if number not in products or (o["partner_id"][0], number) in seen or not o["price"]:
                continue
            seen.add((o["partner_id"][0], number))
            available = {"available_quantity": each(known.supply)} if known.supply else {}
            file.relation(
                "SUPPLIES", _supplier(file, o["partner_id"]), products[number],
                unit_price={"amount": f"{o['price']:.4f}".rstrip("0").rstrip("."),
                            "currency": o["currency_id"][1]},
                lead_time_days=o["delay"], minimum_order=each(o["min_qty"]), **available,
            )  # fmt: skip
