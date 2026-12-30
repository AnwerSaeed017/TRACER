"""Approved actions as Odoo documents. Each happens once, however often it is asked for.

Two kinds of action, and for both the key is an external id in Odoo's own database:

* **Something new** (a purchase order, a transfer, a task for a person): the document and the id
  are created in one transaction, so the id says whether it exists.
* **A different quantity** (reserved for an order, or promised to it from a receipt): first a note
  on the document says "S00023, pump: 6 → 10" and carries the id, then the quantity is brought to
  the number in the note. Doing that twice leads to the same number, so an interrupted action is
  finished by looking it up. The note is also what a person in the warehouse sees.
"""

import asyncio
from collections.abc import Mapping
from typing import Any, Final

from tracer.entrypoints.odoo.client import Odoo, OdooError, Row
from tracer.entrypoints.odoo.export import OPEN

ARROW: Final = " → "
UNDO: Final = "-undo"


class NotPossibleError(Exception):
    """Refused before anything was changed; the message is for the person who approved it."""


class Operations:
    def __init__(self, odoo: Odoo) -> None:
        self._odoo = odoo
        self._one_at_a_time = asyncio.Lock()

    async def submit(self, key: str, operation: str, payload: Mapping[str, str]) -> str:
        async with self._one_at_a_time:
            if (known := await self._find(key)) is not None:
                return known
            match operation:
                case "reserve_stock" | "allocate_inbound":
                    await self._change(key, payload, float(payload["quantity"]))
                case "release_stock" | "release_inbound":
                    await self._change(key, payload, -float(payload["quantity"]))
                case "transfer_stock":
                    await self._transfer(key, payload)
                case "create_purchase_order":
                    await self._purchase(key, payload)
                case "expedite_shipment":
                    receipt = await self._receipt(payload["shipment"])
                    await self._task(key, "stock.picking", receipt["id"], "Expedite this receipt")
                case "notify_customer":
                    order = await self._order(payload["order"])
                    when = payload.get("new_date") or "not known yet"
                    text = f"Tell the customer about the delay; new date: {when}"
                    await self._task(key, "sale.order", order["id"], text)
                case _:
                    raise NotPossibleError(f"this connector does not know {operation}")
            return await self._find(key) or key

    async def find(self, key: str) -> str | None:
        async with self._one_at_a_time:
            return await self._find(key)

    async def reverse(self, key: str) -> bool:
        """False: there is nothing under this key."""
        async with self._one_at_a_time:
            found = await self._odoo.created(key)
            if found is None:
                return False
            model, number = found
            if model == "stock.picking":
                await self._odoo.call(model, "action_cancel", [number])
            elif model == "mail.message":
                if await self._odoo.created(key + UNDO) is None:
                    about, before, after = await self._note(number)
                    level = await self._level(about)
                    await self._write_down(key + UNDO, about, level, level - (after - before))
                await self._find(key)
            else:
                raise NotPossibleError("this has to be undone by a person in Odoo")
            return True

    # ------------------------------------------------------------- something new

    async def _transfer(self, key: str, payload: Mapping[str, str]) -> None:
        source, target = [await self._warehouse(payload[k]) for k in ("from_site", "to_site")]
        product, order = (
            await self._product(payload["product"]),
            await self._order(payload["order"]),
        )
        await self._must_be_free(product, source, float(payload["quantity"]))
        kind, start, end = source["int_type_id"][0], source["lot_stock_id"], target["lot_stock_id"]
        await self._odoo.create_once(key, "stock.picking", {
            "picking_type_id/.id": kind,
            "location_id/.id": start[0],
            "location_dest_id/.id": end[0],
            "origin": order["name"],
            "move_ids/name": product["display_name"],
            "move_ids/product_id/.id": product["id"],
            "move_ids/product_uom_qty": payload["quantity"],
            "move_ids/product_uom/.id": product["uom_id"][0],
            "move_ids/location_id/.id": start[0],
            "move_ids/location_dest_id/.id": end[0],
        })  # fmt: skip

    async def _purchase(self, key: str, payload: Mapping[str, str]) -> None:
        product = await self._product(payload["product"])
        supplier = int(payload["supplier"].rpartition("-")[2])
        values: dict[str, Any] = {
            "partner_id/.id": supplier,
            "origin": "TRACER",
            "order_line/product_id/.id": product["id"],
            "order_line/product_qty": payload["quantity"],
        }
        if "to_site" in payload:
            warehouse = await self._warehouse(payload["to_site"])
            values["picking_type_id/.id"] = warehouse["in_type_id"][0]
        await self._odoo.create_once(key, "purchase.order", values)

    async def _task(self, key: str, model: str, number: int, summary: str) -> None:
        [which] = await self._odoo.rows("ir.model", [("model", "=", model)], "id")
        await self._odoo.create_once(key, "mail.activity", {
            "res_model_id/.id": which["id"],
            "res_id": number,
            "activity_type_id/id": "mail.mail_activity_data_todo",
            "summary": f"{summary} (TRACER)",
        })  # fmt: skip

    async def _finish(self, model: str, number: int) -> str:
        """Whatever still has to happen to a new document; looking at it again changes nothing."""
        if model == "mail.activity":
            [task] = await self._odoo.rows(model, [("id", "=", number)], "res_name")
            return f"Task on {task['res_name']}"
        [document] = await self._odoo.rows(model, [("id", "=", number)], "name", "state")
        if document["state"] == "draft":
            confirm = "button_confirm" if model == "purchase.order" else "action_confirm"
            await self._odoo.call(model, confirm, [number])
            if model == "stock.picking":
                await self._odoo.call(model, "action_assign", [number])
        return str(document["name"])

    # ------------------------------------------------------- a different quantity

    async def _change(self, key: str, payload: Mapping[str, str], by: float) -> None:
        product, order = (
            await self._product(payload["product"]),
            await self._order(payload["order"]),
        )
        about = {"order": order["name"], "product": product["id"]}
        if "shipment" in payload:
            about["receipt"] = (await self._receipt(payload["shipment"]))["name"]
        level = await self._level(about)
        if by < 0:
            by = max(by, -level)  # already released: nothing left to do
        elif "receipt" in about:
            coming = sum(m["product_qty"] for m in await self._arriving(about))
            free = coming - await self._linked(about, anybody=True)
            if free < by:
                raise NotPossibleError(f"only {free:g} of {about['receipt']} are not promised yet")
        else:
            warehouse = await self._warehouse(payload["lot"].rpartition("@")[2])
            await self._must_be_free(product, warehouse, by)
            wanted = sum(m["product_uom_qty"] for m in await self._delivery(about))
            if level + by > wanted:
                raise NotPossibleError(f"{order['name']} only needs {wanted - level:g} more")
        await self._write_down(key, about, level, level + by)
        try:
            await self._find(key)
        except OdooError:  # refused halfway: leave nothing behind, neither goods nor note
            _, note = await self._odoo.created(key) or ("", 0)
            await self._odoo.call("mail.message", "unlink", [note])
            await self._bring_to(about, level)
            raise

    async def _write_down(self, key: str, about: Row, before: float, after: float) -> None:
        moves = await self._delivery(about)
        if not moves:
            raise NotPossibleError(f"{about['order']} has no open delivery of this product")
        what = f"from {about['receipt']}" if "receipt" in about else "in stock"
        await self._odoo.create_once(key, "mail.message", {
            "model": "stock.picking",
            "res_id": moves[0]["picking_id"][0],
            "message_type": "comment",
            "subtype_id/id": "mail.mt_note",
            "subject": "|".join([about["order"], str(about["product"]), about.get("receipt", "")])
            + f"|{before:g}{ARROW}{after:g}",
            "body": f"<p>TRACER: {moves[0]['product_id'][1]} reserved {what} for {about['order']}: "
            f"{before:g}{ARROW}{after:g}</p>",
        })  # fmt: skip

    async def _note(self, number: int) -> tuple[Row, float, float]:
        [note] = await self._odoo.rows("mail.message", [("id", "=", number)], "subject")
        order, product, receipt, numbers = note["subject"].split("|")
        before, after = map(float, numbers.split(ARROW))
        about: Row = {"order": order, "product": int(product)}
        return (about | {"receipt": receipt} if receipt else about), before, after

    async def _bring_to(self, about: Row, target: float) -> str:
        moves = await self._delivery(about)
        if "receipt" in about:
            await self._link(about, target)
        else:
            change = target - await self._level(about)
            for move in moves:
                room = move["product_uom_qty"] - move["quantity"]
                step = max(-move["quantity"], min(change, room))
                if step:
                    values = {"quantity": move["quantity"] + step}
                    await self._odoo.call("stock.move", "write", [move["id"]], values)
                    change -= step
        if moves and await self._level(about) != target:
            raise OdooError(f"Odoo did not accept {target:g} for {about['order']}")
        return str(moves[0]["picking_id"][1]) if moves else str(about["order"])

    async def _link(self, about: Row, target: float) -> None:
        """What Odoo calls Allocation on a receipt, with the same two buttons."""
        report = "report.stock.report_reception"
        arriving = [m["id"] for m in await self._arriving(about)]
        change = target - await self._level(about)
        for move in await self._delivery(about):
            if change < 0 and set(move["move_orig_ids"]) & set(arriving):  # all of it, then less
                size = move["product_uom_qty"]
                await self._odoo.call(report, "action_unassign", [], move["id"], size, arriving)
                change += size
        for move in await self._delivery(about):
            if change > 0 and not move["move_orig_ids"]:
                step = min(change, move["product_uom_qty"])
                await self._odoo.call(
                    report, "action_assign", [], [move["id"]], [step], [arriving]
                )  # fmt: skip
                change -= step

    async def _level(self, about: Row) -> float:
        if "receipt" in about:
            return await self._linked(about)
        return float(sum(m["quantity"] for m in await self._delivery(about)))

    async def _linked(self, about: Row, *, anybody: bool = False) -> float:
        arriving = {m["id"] for m in await self._arriving(about)}
        moves = await self._odoo.rows(
            "stock.move",
            [("move_orig_ids", "in", list(arriving)), OPEN]
            + ([] if anybody else [("sale_line_id.order_id.name", "=", about["order"])]),
            "product_uom_qty",
        )  # fmt: skip
        return float(sum(m["product_uom_qty"] for m in moves))

    # ------------------------------------------------------------------ look up

    async def _find(self, key: str) -> str | None:
        found = await self._odoo.created(key)
        if found is None:
            return None
        model, number = found
        if model == "mail.message":
            undone = await self._odoo.created(key + UNDO)  # then that note has the last word
            about, _, after = await self._note(undone[1] if undone else number)
            return await self._bring_to(about, after)
        return await self._finish(model, number)

    async def _must_be_free(self, product: Row, warehouse: Row, quantity: float) -> None:
        stock = await self._odoo.rows(
            "stock.quant",
            [("product_id", "=", product["id"]), ("location_id.usage", "=", "internal"),
             ("warehouse_id", "=", warehouse["id"])],
            "quantity", "reserved_quantity",
        )  # fmt: skip
        free = sum(q["quantity"] - q["reserved_quantity"] for q in stock)
        if free < quantity:
            raise NotPossibleError(
                f"only {free:g} x {product['display_name']} are free in {warehouse['name']}"
            )

    async def _delivery(self, about: Row) -> list[Row]:
        return await self._odoo.rows(
            "stock.move",
            [("sale_line_id.order_id.name", "=", about["order"]), OPEN,
             ("product_id", "=", about["product"]), ("picking_code", "=", "outgoing")],
            "product_uom_qty", "quantity", "picking_id", "product_id", "move_orig_ids",
        )  # fmt: skip

    async def _arriving(self, about: Row) -> list[Row]:
        return await self._odoo.rows(
            "stock.move",
            [("picking_id.name", "=", about["receipt"]), OPEN,
             ("product_id", "=", about["product"])],
            "product_qty",
        )  # fmt: skip

    async def _product(self, key: str) -> Row:
        number = key.removeprefix("PRODUCT-")
        domain = (
            [("id", "=", int(number))]
            if number != key and number.isdigit()
            else [("default_code", "=", key)]
        )
        return await self._one("product.product", domain, key, "display_name", "uom_id")

    async def _order(self, name: str) -> Row:
        return await self._one("sale.order", [("name", "=", name)], name, "name")

    async def _receipt(self, name: str) -> Row:
        return await self._one("stock.picking", [("name", "=", name), OPEN], name, "name")

    async def _warehouse(self, code: str) -> Row:
        return await self._one(
            "stock.warehouse", [("code", "=", code)], code,
            "name", "lot_stock_id", "int_type_id", "in_type_id",
        )  # fmt: skip

    async def _one(self, model: str, domain: list[Any], key: str, *fields: str) -> Row:
        found = await self._odoo.rows(model, domain, *fields)
        if len(found) != 1:
            raise NotPossibleError(f"{len(found) or 'no'} open documents in Odoo are called {key}")
        return found[0]
