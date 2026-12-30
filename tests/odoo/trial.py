"""A disruption from the report to the documents in a real Odoo 18, and back out again.

    bash tests/odoo/trial.sh      starts everything, runs this, and leaves it running to look at

Creates a small trading company in Odoo, lets the connector export it, reports a late receipt,
approves the plan and checks what Odoo has afterwards. Then every operation is asked for twice and
undone, because "once and only once" is a promise about Odoo's database, not about our code.
"""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx2

from tests.deployment import Tracer, say
from tracer.entrypoints.odoo.client import Odoo

PUMP = "PUMP-P9"
OPEN = ["state", "not in", ["done", "cancel"]]


def expect(condition: bool, what: str) -> None:
    if not condition:
        raise RuntimeError(f"not as expected: {what}")
    say(f"  ok: {what}")


async def company(odoo: Odoo) -> tuple[str, str, str]:
    """30 pumps here, 60 in Lahore, 120 on the way; orders for 60 (day 6) and 40 (day 9)."""

    async def new(model: str, values: dict[str, Any]) -> int:
        return int(await odoo.call(model, "create", values))

    async def confirmed(model: str, method: str, values: dict[str, Any]) -> str:
        number = await new(model, values)
        await odoo.call(model, method, [number])
        [row] = await odoo.rows(model, [["id", "=", number]], "name")
        return str(row["name"])

    def day(number: int) -> str:
        return f"{datetime.now(UTC) + timedelta(days=number):%Y-%m-%d %H:%M:%S}"

    number, _ = await odoo.company()
    if await odoo.rows("product.product", [["default_code", "=", PUMP]], "id"):
        raise RuntimeError("this Odoo was used before; start with a new one")
    await new("stock.warehouse", {"name": "Lahore", "code": "LHE", "company_id": number})
    partner = {
        name: await new("res.partner", {"name": name, "is_company": True})
        for name in ("Shenzhen Flow Systems", "Milano Pompe", "City Hospital", "Water Authority")
    }
    pump = await new("product.product", {
        "name": "Centrifugal pump P9", "default_code": PUMP, "type": "consu", "is_storable": True,
    })  # fmt: skip
    [row] = await odoo.rows("product.product", [["id", "=", pump]], "product_tmpl_id")
    for name, price, days, least in (
        ("Shenzhen Flow Systems", 16, 30, 100), ("Milano Pompe", 20, 3, 50),
    ):  # fmt: skip
        await new("product.supplierinfo", {
            "partner_id": partner[name], "product_tmpl_id": row["product_tmpl_id"][0],
            "price": price, "delay": days, "min_qty": least,
        })  # fmt: skip
    for warehouse in await odoo.rows("stock.warehouse", [], "code", "lot_stock_id"):
        quant = await new("stock.quant", {
            "product_id": pump, "location_id": warehouse["lot_stock_id"][0],
            "inventory_quantity": 60 if warehouse["code"] == "LHE" else 30,
        })  # fmt: skip
        await odoo.call("stock.quant", "action_apply_inventory", [quant])
    await confirmed("purchase.order", "button_confirm", {
        "partner_id": partner["Shenzhen Flow Systems"], "date_planned": day(4),
        "order_line": [(0, 0, {"product_id": pump, "product_qty": 120, "date_planned": day(4)})],
    })  # fmt: skip
    orders = [
        await confirmed("sale.order", "action_confirm", {
            "partner_id": partner[name], "commitment_date": day(due),
            "order_line": [(0, 0, {"product_id": pump, "product_uom_qty": quantity})],
        })
        for name, quantity, due in (("City Hospital", 60, 6), ("Water Authority", 40, 9))
    ]  # fmt: skip
    [receipt] = await odoo.rows(
        "stock.picking", [["picking_type_code", "=", "incoming"], OPEN], "name"
    )
    return receipt["name"], orders[0], orders[1]


async def reserved(odoo: Odoo, order: str) -> dict[str, float]:
    moves = await odoo.rows(
        "stock.move", [["sale_line_id.order_id.name", "=", order], OPEN],
        "quantity", "product_uom_qty", "move_orig_ids",
    )  # fmt: skip
    return {
        "stock": sum(m["quantity"] for m in moves),
        "inbound": sum(m["product_uom_qty"] for m in moves if m["move_orig_ids"]),
    }


async def each_operation(odoo: Odoo, connector: httpx2.AsyncClient, names: list[str]) -> None:
    receipt, first, second = names
    pumps = {"product": PUMP, "unit": "EACH"}

    async def ask(key: str, operation: str, **payload: str) -> httpx2.Response:
        body = {"operation": operation, "payload": payload}
        headers = {"Idempotency-Key": key}
        answers = [
            await connector.post("/operations", json=body, headers=headers) for _ in range(2)
        ]
        if answers[0].json() != answers[1].json():
            raise RuntimeError(f"{operation}: two answers for one key")
        return answers[0]

    async def undo(key: str) -> None:
        for _ in range(2):
            (await connector.post(f"/operations/{key}/reversal")).raise_for_status()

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
    missing = await connector.get(f"/operations/{uuid4().hex}")
    expect(missing.status_code == 404, "an unknown key is unknown")


async def full_case(odoo: Odoo, tracer: Tracer, connector: httpx2.AsyncClient, late: str) -> None:
    file = (await connector.get("/export")).raise_for_status().json()
    report = await tracer.call("import", "POST", "/master-data", json=file)
    expect(report["rejected"] == 0, f"export understood: {report['created']} new, none refused")
    summary = f"Receipt {late} is delayed by 20 days ({uuid4().hex[:6]})"
    now = datetime.now(UTC)
    await tracer.call(
        "report", "POST", "/reports",
        json={
            "kind": "shipment_delay", "summary": summary, "references": {"shipments": [late]},
            "impact_start": now.isoformat(), "impact_end": (now + timedelta(days=20)).isoformat(),
        },
        headers={"Idempotency-Key": str(uuid4())},
    )  # fmt: skip
    case = await tracer.wait(summary, lambda c: c["needs"] == "decision")
    detail = await tracer.call("case", "GET", f"/cases/{case['id']}")
    [option] = [o for o in detail["analysis"]["options"]["items"] if o["recommended"]]
    actions = [a["description"] for a in option["actions"]]
    say("  the plan: " + "; ".join(actions))
    await tracer.call(
        "approve", "POST", f"/cases/{case['id']}/approve",
        json={"fingerprint": detail["plan"]["fingerprint"]},
    )  # fmt: skip
    await tracer.wait(summary, lambda c: c["status"] == "resolved", show="closed")
    detail = await tracer.call("case", "GET", f"/cases/{case['id']}")
    references = [a["reference"] for a in detail["attempts"]]
    expect(len(references) == len(actions) and all(references), f"documents: {references}")
    for reference in references:
        model = {"P": "purchase.order", "T": "mail.activity"}.get(reference[0], "stock.picking")
        if model != "mail.activity":
            rows = await odoo.rows(model, [["name", "=", reference]], "state")
            expect(rows[0]["state"] not in ("draft", "cancel"), f"{reference} is in Odoo, valid")


async def main() -> None:
    connector_token = {"Authorization": f"Bearer {os.environ['CONNECTOR_TOKEN']}"}
    async with (
        httpx2.AsyncClient(base_url=os.environ["ODOO_URL"], timeout=60) as at_odoo,
        httpx2.AsyncClient(
            base_url=os.environ["CONNECTOR_URL"], headers=connector_token, timeout=90
        ) as connector,
        httpx2.AsyncClient(
            base_url=os.environ["TRACER_URL"],
            headers={"Authorization": f"Bearer {os.environ['TRACER_TOKEN']}"},
            timeout=60,
        ) as at_tracer,
    ):
        odoo = Odoo(at_odoo, database="acme", login="admin", password="admin")
        names = list(await company(odoo))
        say(f"Odoo has receipt {names[0]} and orders {names[1]}, {names[2]}")
        await each_operation(odoo, connector, names)
        await full_case(odoo, Tracer(at_tracer), connector, names[0])
    say("done")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (RuntimeError, httpx2.HTTPError) as error:
        sys.exit(f"FAILED: {error}")
