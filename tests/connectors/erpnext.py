"""The same trial as with Odoo, with a real ERPNext 15: a small company in Karachi that trades
pumps and makes fans from motors bought in boxes.

bash tests/connectors/trial.sh erpnext      starts everything, runs this, leaves it running
"""

import os
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx2

from tests.connectors.case import Connector, expect, full_case, run
from tests.deployment import Tracer, say
from tracer.entrypoints.erpnext.client import ErpNext

PUMP, FAN, MOTOR = "PUMP-P9", "FAN-1", "MOTOR-1"
HERE, LAHORE, READY = "Stores - A", "Lahore - A", "Finished Goods - A"
FAR, NEAR = "Shenzhen Flow Systems", "Milano Pompe"


def day(number: int) -> str:
    return f"{datetime.now(ZoneInfo('Asia/Karachi')) + timedelta(days=number):%Y-%m-%d}"


async def company(erp: ErpNext) -> tuple[str, str, str]:
    """30 pumps here, 60 in Lahore, 120 on the way; orders for 60 (day 6) and 40 (day 9)."""
    await erp.update("Stock Settings", "Stock Settings", {"enable_stock_reservation": 1})
    await erp.create_new("Warehouse", {
        "warehouse_name": "Lahore", "company": "Acme", "parent_warehouse": "All Warehouses - A",
    })  # fmt: skip
    for name in (FAR, NEAR):
        await erp.create_new("Supplier", {"supplier_name": name, "supplier_group": "Local"})
    for name in ("City Hospital", "Water Authority"):
        await erp.create_new("Customer", {"customer_name": name, "customer_type": "Company"})
    await item(erp, PUMP, "Centrifugal pump P9", [(FAR, 16, 30, "Nos"), (NEAR, 20, 3, "Nos")])
    await erp.create_new("Stock Entry", {
        "stock_entry_type": "Material Receipt", "company": "Acme", "docstatus": 1,
        "items": [{"item_code": PUMP, "qty": quantity, "t_warehouse": where, "basic_rate": 15}
                  for where, quantity in ((HERE, 30), (LAHORE, 60))],
    })  # fmt: skip
    purchase = await order(erp, "Purchase Order", FAR, PUMP, 120, 4, rate=16)
    return (
        purchase,
        await order(erp, "Sales Order", "City Hospital", PUMP, 60, 6, rate=40),
        await order(erp, "Sales Order", "Water Authority", PUMP, 40, 9, rate=40),
    )


async def item(
    erp: ErpNext, code: str, name: str, prices: list[tuple[str, int, int, str]], **more: Any
) -> None:
    """``prices``: supplier, price, days, unit."""
    await erp.create_new("Item", {
        "item_code": code, "item_name": name, "item_group": "Products", "stock_uom": "Nos",
        "is_stock_item": 1, **more,
    })  # fmt: skip
    for supplier, price, days, unit in prices:
        await erp.create_new("Item Price", {
            "item_code": code, "price_list": "Standard Buying", "supplier": supplier, "uom": unit,
            "price_list_rate": price, "lead_time_days": days,
        })  # fmt: skip


async def order(
    erp: ErpNext, doctype: str, party: str, code: str, quantity: int, due: int, **more: Any
) -> str:
    buying = doctype == "Purchase Order"
    when = "schedule_date" if buying else "delivery_date"
    return await erp.create_new(doctype, {
        "supplier" if buying else "customer": party, "company": "Acme", when: day(due),
        "docstatus": 1,
        "items": [{"item_code": code, "qty": quantity, "warehouse": HERE, when: day(due), **more}],
    })  # fmt: skip


async def reserved(erp: ErpNext, order: str) -> float:
    entries = await erp.rows(
        "Stock Reservation Entry", [["voucher_no", "=", order], ["docstatus", "=", 1]],
        "reserved_qty",
    )  # fmt: skip
    return float(sum(e["reserved_qty"] for e in entries))


async def each_operation(erp: ErpNext, connector: Connector, names: list[str]) -> None:
    purchase, first, second = names
    pumps, ask, undo = {"product": PUMP, "unit": "EACH"}, connector.ask, connector.undo
    here = {**pumps, "lot": f"{PUMP}@{HERE}"}
    answer = await ask(uuid4().hex, "reserve_stock", **here, order=first, quantity="30")
    expect(await reserved(erp, first) == 30, f"30 reserved, once: {answer.json()}")
    key = uuid4().hex
    await ask(key, "release_stock", **here, order=first, quantity="10")
    expect(await reserved(erp, first) == 20, "10 of 30 released, once")
    other = uuid4().hex
    await ask(other, "reserve_stock", **here, order=second, quantity="10")
    expect(await reserved(erp, second) == 10, "and reserved for the other order")
    answer = await ask(uuid4().hex, "reserve_stock", **here, order=second, quantity="10")
    expect(answer.status_code == 422, f"what is not there is refused: {answer.json()['detail']}")
    await undo(other)
    await undo(key)
    expect((await reserved(erp, first), await reserved(erp, second)) == (30, 0), "undone")
    key = uuid4().hex
    way = {"lot": f"{PUMP}@{LAHORE}", "order": second, "from_site": LAHORE, "to_site": HERE}
    answer = await ask(key, "transfer_stock", **pumps, **way, quantity="5")
    name = answer.json().get("reference", answer.text)
    await undo(key)
    [request] = await erp.rows("Material Request", [["name", "=", name]], "docstatus")
    expect(request["docstatus"] == 2, f"transfer {name} requested and cancelled")
    for operation in ("allocate_inbound", "release_inbound"):
        answer = await ask(
            uuid4().hex, operation, **pumps, shipment=purchase, order=second, quantity="40"
        )
        expect(answer.status_code == 200, f"{operation}: task {answer.json()}")
    missing = await connector.client.get(f"/operations/{uuid4().hex}")
    expect(missing.status_code == 404, "an unknown key is unknown")


async def factory(erp: ErpNext) -> tuple[str, str]:
    """40 fans for an order on day 9, made on day 5 from 40 motors: four boxes of 12, day 4."""
    await item(
        erp, MOTOR, "Electric motor", [(FAR, 240, 30, "Box"), (NEAR, 300, 2, "Box")],
        uoms=[{"uom": "Nos", "conversion_factor": 1}, {"uom": "Box", "conversion_factor": 12}],
    )  # fmt: skip
    await item(erp, FAN, "Factory fan", [], lead_time_days=1)
    recipe = await erp.create_new("BOM", {
        "item": FAN, "quantity": 1, "company": "Acme", "docstatus": 1,
        "items": [{"item_code": MOTOR, "qty": 1, "rate": 20}],
    })  # fmt: skip
    bought = await order(
        erp, "Purchase Order", FAR, MOTOR, 4, 4, uom="Box", conversion_factor=12, rate=240
    )
    production = await erp.create_new("Work Order", {
        "production_item": FAN, "bom_no": recipe, "qty": 40, "company": "Acme",
        "planned_start_date": f"{day(5)} 08:00:00", "expected_delivery_date": day(6),
        "source_warehouse": HERE, "fg_warehouse": READY, "wip_warehouse": "Work In Progress - A",
        "docstatus": 1,
    })  # fmt: skip
    await order(erp, "Sales Order", "City Hospital", FAN, 40, 9, rate=90)
    return bought, production


async def main(client: httpx2.AsyncClient, connector: Connector, tracer: Tracer) -> None:
    client.headers["Authorization"] = (
        f"token {os.environ['ERPNEXT_KEY']}:{os.environ['ERPNEXT_SECRET']}"
    )
    client.headers["X-Frappe-Site-Name"] = "acme.localhost"
    erp = ErpNext(client)
    # As the administrator would on the page Rules: this company counts in rupees.
    await tracer.call("rules", "PATCH", "/policy", json={
        "currency": "PKR", "time_zone": "Asia/Karachi", "exchange_rates": {},
        "default_penalty_per_day": "500", "dual_approval_above": None,
        "approval_limits": {"approver": "1000000", "admin": None},
    })  # fmt: skip
    names = list(await company(erp))
    say(f"ERPNext has purchase {names[0]} and orders {names[1]}, {names[2]}")
    await each_operation(erp, connector, names)
    documents = await full_case(tracer, connector, names[0], {"Transfer", "Buy"})
    say(f"  {documents}")

    bought, production = await factory(erp)
    say(f"ERPNext has production {production} from the motors of {bought}")
    key = uuid4().hex
    answer = await connector.ask(
        key, "create_production_order", product=FAN, unit="EACH", quantity="5", to_site=HERE
    )
    name = answer.json().get("reference", answer.text)
    [made] = await erp.rows("Work Order", [["name", "=", name]], "qty", "docstatus")
    expect((made["qty"], made["docstatus"]) == (5, 1), f"{name}: 5 more fans")
    await connector.undo(key)
    documents = await full_case(tracer, connector, bought, {"Buy", "Cancel"})
    [line] = await erp.rows(
        "Purchase Order Item", [["parent", "in", documents], ["docstatus", "=", 1]],
        "qty", "uom", "rate", of="Purchase Order",
    )  # fmt: skip
    expect(
        (line["qty"], line["uom"], line["rate"]) == (4, "Box", 300),
        "four boxes were bought, at the price of a box",
    )
    [old] = await erp.rows("Purchase Order", [["name", "=", bought]], "docstatus")
    expect(old["docstatus"] == 2, f"{bought} is called off")


if __name__ == "__main__":
    run(main)
