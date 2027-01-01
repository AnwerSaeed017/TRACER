"""A disruption from the report to the documents in a real Odoo 18, and back out again.

    bash tests/connectors/trial.sh odoo      starts everything, runs this, leaves it running

Creates a small trading company in Odoo, lets the connector export it, reports a late receipt,
approves the plan and checks what Odoo has afterwards. Before that every operation is asked for
twice and undone, because "once and only once" is a promise about Odoo's database, not about our
code. Then the same with something that is made here from a part bought in boxes.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx2

from tests.connectors.case import Connector, expect, exported, full_case, run
from tests.deployment import Tracer, say
from tracer.entrypoints.odoo.client import Odoo

PUMP, FAN, MOTOR = "PUMP-P9", "FAN-1", "MOTOR-1"
OPEN = ["state", "not in", ["done", "cancel"]]


def day(number: int) -> str:
    return f"{datetime.now(UTC) + timedelta(days=number):%Y-%m-%d %H:%M:%S}"


async def new(odoo: Odoo, model: str, values: dict[str, Any]) -> int:
    return int(await odoo.call(model, "create", values))


async def confirmed(odoo: Odoo, model: str, values: dict[str, Any]) -> str:
    number = await new(odoo, model, values)
    method = "button_confirm" if model == "purchase.order" else "action_confirm"
    await odoo.call(model, method, [number])
    [row] = await odoo.rows(model, [["id", "=", number]], "name")
    return str(row["name"])


async def product(odoo: Odoo, name: str, key: str, offers: list[tuple[int, int, int, int]],
                  **more: Any) -> int:  # fmt: skip
    """``offers``: supplier, price, days, least."""
    number = await new(odoo, "product.product", {
        "name": name, "default_code": key, "type": "consu", "is_storable": True, **more,
    })  # fmt: skip
    [row] = await odoo.rows("product.product", [["id", "=", number]], "product_tmpl_id")
    for supplier, price, days, least in offers:
        await new(odoo, "product.supplierinfo", {
            "partner_id": supplier, "product_tmpl_id": row["product_tmpl_id"][0],
            "price": price, "delay": days, "min_qty": least,
        })  # fmt: skip
    return number


async def company(odoo: Odoo) -> tuple[str, str, str]:
    """30 pumps here, 60 in Lahore, 120 on the way; orders for 60 (day 6) and 40 (day 9)."""
    number, _ = await odoo.company()
    if await odoo.rows("product.product", [["default_code", "=", PUMP]], "id"):
        raise RuntimeError("this Odoo was used before; start with a new one")
    await new(odoo, "stock.warehouse", {"name": "Lahore", "code": "LHE", "company_id": number})
    partner = {
        name: await new(odoo, "res.partner", {"name": name, "is_company": True})
        for name in ("Shenzhen Flow Systems", "Milano Pompe", "City Hospital", "Water Authority")
    }
    far, near = partner["Shenzhen Flow Systems"], partner["Milano Pompe"]
    pump = await product(odoo, "Centrifugal pump P9", PUMP, [(far, 16, 30, 100), (near, 20, 3, 50)])
    for warehouse in await odoo.rows("stock.warehouse", [], "code", "lot_stock_id"):
        quant = await new(odoo, "stock.quant", {
            "product_id": pump, "location_id": warehouse["lot_stock_id"][0],
            "inventory_quantity": 60 if warehouse["code"] == "LHE" else 30,
        })  # fmt: skip
        await odoo.call("stock.quant", "action_apply_inventory", [quant])
    await confirmed(odoo, "purchase.order", {
        "partner_id": far, "date_planned": day(4),
        "order_line": [(0, 0, {"product_id": pump, "product_qty": 120, "date_planned": day(4)})],
    })  # fmt: skip
    orders = [
        await confirmed(odoo, "sale.order", {
            "partner_id": partner[name], "commitment_date": day(due),
            "order_line": [(0, 0, {"product_id": pump, "product_uom_qty": quantity})],
        })
        for name, quantity, due in (("City Hospital", 60, 6), ("Water Authority", 40, 9))
    ]  # fmt: skip
    [receipt] = await odoo.rows(
        "stock.picking", [["picking_type_code", "=", "incoming"], OPEN], "name"
    )
    return receipt["name"], orders[0], orders[1]


async def factory(odoo: Odoo) -> tuple[str, str, str]:
    """40 fans for an order on day 9, made on day 5 from 40 motors: six boxes of 12, day 4."""
    far, near = [
        (await odoo.rows("res.partner", [["name", "=", name]], "name"))[0]["id"]
        for name in ("Shenzhen Flow Systems", "Milano Pompe")
    ]
    piece = (await odoo.call("ir.model.data", "check_object_reference", "uom", "product_uom_unit"))[
        1
    ]
    [unit] = await odoo.rows("uom.uom", [["id", "=", piece]], "category_id")
    box = await new(odoo, "uom.uom", {
        "name": "Box of 12", "category_id": unit["category_id"][0], "uom_type": "bigger",
        "factor_inv": 12,
    })  # fmt: skip
    motor = await product(
        odoo, "Electric motor", MOTOR, [(far, 240, 30, 1), (near, 300, 2, 1)], uom_po_id=box
    )
    fan = await product(odoo, "Factory fan", FAN, [])
    [row] = await odoo.rows("product.product", [["id", "=", fan]], "product_tmpl_id")
    bench = await new(odoo, "mrp.workcenter", {"name": "Bench"})
    await new(odoo, "mrp.bom", {
        "operation_ids": [(0, 0, {
            "name": "Assembly", "workcenter_id": bench, "time_mode": "manual",
            "time_cycle_manual": 10,
        })],
        "product_tmpl_id": row["product_tmpl_id"][0], "product_qty": 1, "produce_delay": 1,
        "bom_line_ids": [(0, 0, {"product_id": motor, "product_qty": 1})],
    })  # fmt: skip
    bought = await six_boxes(odoo, 4)
    production = await confirmed(odoo, "mrp.production", {
        "product_id": fan, "product_qty": 40, "date_start": day(5),
    })  # fmt: skip
    [customer] = await odoo.rows("res.partner", [["name", "=", "City Hospital"]], "name")
    order = await confirmed(odoo, "sale.order", {
        "partner_id": customer["id"], "commitment_date": day(9),
        "order_line": [(0, 0, {"product_id": fan, "product_uom_qty": 40})],
    })  # fmt: skip
    return bought, production, order


async def reserved(odoo: Odoo, order: str) -> dict[str, float]:
    moves = await odoo.rows(
        "stock.move", [["sale_line_id.order_id.name", "=", order], OPEN],
        "quantity", "product_uom_qty", "move_orig_ids",
    )  # fmt: skip
    return {
        "stock": sum(m["quantity"] for m in moves),
        "inbound": sum(m["product_uom_qty"] for m in moves if m["move_orig_ids"]),
    }


async def each_operation(odoo: Odoo, connector: Connector, names: list[str]) -> None:
    receipt, first, second = names
    pumps = {"product": PUMP, "unit": "EACH"}
    ask, undo = connector.ask, connector.undo

    key = uuid4().hex
    await ask(key, "release_stock", **pumps, lot=f"{PUMP}@WH", order=first, quantity="10")
    expect((await reserved(odoo, first))["stock"] == 20, "10 of 30 released, once")
    other = uuid4().hex
    await ask(other, "reserve_stock", **pumps, lot=f"{PUMP}@WH", order=second, quantity="10")
    expect((await reserved(odoo, second))["stock"] == 10, "and reserved for the other order")
    answer = await ask(
        uuid4().hex, "reserve_stock", **pumps, lot=f"{PUMP}@WH", order=second, quantity="10"
    )
    expect(answer.status_code == 422, f"what is not there is refused: {answer.json()['detail']}")
    await undo(other)
    await undo(key)
    expect((await reserved(odoo, first))["stock"] == 30, "undone")
    key = uuid4().hex
    await ask(key, "allocate_inbound", **pumps, shipment=receipt, order=second, quantity="40")
    expect((await reserved(odoo, second))["inbound"] == 40, "40 of the receipt promised")
    less = {**pumps, "shipment": receipt, "order": second, "quantity": "15"}
    await ask(uuid4().hex, "release_inbound", **less)
    expect((await reserved(odoo, second))["inbound"] == 25, "15 of them given back")
    await ask(uuid4().hex, "release_inbound", **less | {"quantity": "25"})
    key = uuid4().hex
    way = {"lot": f"{PUMP}@LHE", "order": second, "from_site": "LHE", "to_site": "WH"}
    name = (await ask(key, "transfer_stock", **pumps, **way, quantity="5")).json()["reference"]
    await undo(key)
    [transfer] = await odoo.rows("stock.picking", [["name", "=", name]], "state")
    expect(transfer["state"] == "cancel", f"transfer {name} created and cancelled")
    missing = await connector.client.get(f"/operations/{uuid4().hex}")
    expect(missing.status_code == 404, "an unknown key is unknown")


async def each_making(odoo: Odoo, connector: Connector, production: str, order: str) -> None:
    fans = {"product": FAN, "unit": "EACH"}
    key = uuid4().hex
    await connector.ask(key, "allocate_inbound", **fans, from_production=production, order=order,
                        quantity="25")  # fmt: skip
    expect((await reserved(odoo, order))["inbound"] == 25, f"25 of {production} promised")
    await connector.undo(key)
    expect((await reserved(odoo, order))["inbound"] == 0, "undone")
    key = uuid4().hex
    answer = await connector.ask(key, "create_production_order", **fans, quantity="5", to_site="WH")
    name = answer.json().get("reference", answer.text)
    [made] = await odoo.rows(
        "mrp.production", [["name", "=", name]], "state", "product_qty", "move_raw_ids"
    )
    expect(
        made["state"] == "confirmed"
        and made["product_qty"] == 5
        and len(made["move_raw_ids"]) == 1,
        f"{name}: 5 more fans, with their motors",
    )
    await odoo.call("mrp.production", "button_plan", [made["id"]])
    [was] = await odoo.rows("mrp.production", [["name", "=", name]], "date_start")
    later, starts_at = uuid4().hex, datetime.now(UTC).replace(microsecond=0) + timedelta(days=12)
    await connector.ask(later, "reschedule_production", production=name,
                        starts_at=starts_at.isoformat())  # fmt: skip
    [now] = await odoo.rows("mrp.production", [["name", "=", name]], "date_start")
    expect(now["date_start"] == f"{starts_at:%Y-%m-%d %H:%M:%S}", f"{name} begins later")
    await connector.undo(later)
    [now] = await odoo.rows("mrp.production", [["name", "=", name]], "date_start")
    expect(now["date_start"] == was["date_start"], "and on its old day again")
    await connector.undo(key)
    answer = await connector.ask(uuid4().hex, "reschedule_production", production=name,
                                 starts_at=starts_at.isoformat())  # fmt: skip
    expect(answer.status_code == 422, f"a cancelled one is refused: {answer.json()['detail']}")
    await exported(connector, FAN, production)


async def six_boxes(odoo: Odoo, arrives: int) -> str:
    [motor] = await odoo.rows("product.product", [["default_code", "=", MOTOR]], "uom_po_id")
    [far] = await odoo.rows("res.partner", [["name", "=", "Shenzhen Flow Systems"]], "name")
    return await confirmed(odoo, "purchase.order", {
        "partner_id": far["id"], "date_planned": day(arrives),
        "order_line": [(0, 0, {"product_id": motor["id"], "product_qty": 6,
                               "product_uom": motor["uom_po_id"][0],
                               "date_planned": day(arrives)})],
    })  # fmt: skip


async def each_cancellation(odoo: Odoo, connector: Connector) -> None:
    """Of six boxes: some, then something that is no box, then a purchase as a whole."""
    bought = await six_boxes(odoo, 40)
    cut = {"product": MOTOR, "unit": "EACH", "shipment": await receipt_of(odoo, bought)}
    answer = await connector.ask(uuid4().hex, "cancel_purchase", **cut, quantity="24")
    expect(answer.status_code == 200, f"two boxes called off: {answer.json()}")
    expect(await boxes(odoo, bought) == (4, 48), "four are left, and 48 motors arrive")
    documents = await odoo.rows("stock.picking", [["origin", "=", bought]], "name")
    expect(len(documents) == 1, "on the one receipt there was")
    for quantity in ("5", "60"):
        answer = await connector.ask(uuid4().hex, "cancel_purchase", **cut, quantity=quantity)
        expect(answer.status_code == 422, f"{quantity} refused: {answer.json()['detail']}")
    expect(await boxes(odoo, bought) == (4, 48), "and nothing changed")
    answer = await connector.ask(uuid4().hex, "cancel_purchase", shipment=cut["shipment"])
    [purchase] = await odoo.rows("purchase.order", [["name", "=", bought]], "state")
    expect(purchase["state"] == "cancel", f"{bought} called off as a whole: {answer.json()}")


async def receipt_of(odoo: Odoo, purchase: str) -> str:
    [receipt] = await odoo.rows("stock.picking", [["origin", "=", purchase]], "name")
    return str(receipt["name"])


async def boxes(odoo: Odoo, purchase: str) -> tuple[float, float]:
    """On the purchase, and in pieces on its receipt."""
    [line] = await odoo.rows(
        "purchase.order.line", [["order_id.name", "=", purchase]], "product_qty"
    )
    moves = await odoo.rows(
        "stock.move", [["purchase_line_id", "=", line["id"]], OPEN], "product_qty"
    )
    return line["product_qty"], sum(m["product_qty"] for m in moves)


async def main(erp: httpx2.AsyncClient, connector: Connector, tracer: Tracer) -> None:
    odoo = Odoo(erp, database="acme", login="admin", password="admin")
    names = list(await company(odoo))
    say(f"Odoo has receipt {names[0]} and orders {names[1]}, {names[2]}")
    await each_operation(odoo, connector, names)
    documents = await full_case(tracer, connector, names[0], {"Buy", "Cancel"})
    for name in documents:
        if not name.startswith("Task"):
            model = "purchase.order" if name[0] == "P" else "stock.picking"
            [document] = await odoo.rows(model, [["name", "=", name]], "state")
            expect(document["state"] not in ("draft", "cancel"), f"{name} is in Odoo, valid")

    bought, production, order = await factory(odoo)
    say(f"Odoo has production {production} from the motors of {bought}, for {order}")
    await each_making(odoo, connector, production, order)
    await each_cancellation(odoo, connector)
    late = await receipt_of(odoo, bought)
    documents = await full_case(tracer, connector, late, {"Buy", "Cancel"})
    [line] = await odoo.rows(
        "purchase.order.line",
        [["order_id.name", "in", documents], ["order_id.name", "!=", bought]],
        "product_qty", "product_uom", "price_unit",
    )  # fmt: skip
    expect(
        (line["product_qty"], line["product_uom"][1], line["price_unit"]) == (4, "Box of 12", 300),
        "four boxes were bought, at the price of a box",
    )
    expect(await boxes(odoo, bought) == (2, 24), f"{bought} is left with the other two")


if __name__ == "__main__":
    run(main)
