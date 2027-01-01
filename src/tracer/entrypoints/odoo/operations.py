"""Approved actions as Odoo documents. Each happens once, however often it is asked for.

Two kinds of action, and for both the key is an external id in Odoo's own database:

* **Something new** (a purchase order, a transfer, a production, a task for a person): the document
  and the id are created in one transaction, so the id says whether it exists.
* **A change** (reserved for an order, promised to it from a receipt, a purchase called off, a
  production begun later): first
  a note on the document says "S00023, pump: 6 → 10" and carries the id, then the quantity is
  brought to the number in the note. Doing that twice leads to the same number, so an interrupted
  action is finished by looking it up. The note is also what a person in the warehouse sees.

Goods go to a sales order or to a manufacturing order (``order`` or ``production`` in the payload)
and come from stock, a receipt or a production (``lot``, ``shipment``, ``from_production``).
Quantities are in the unit of the product, as Odoo counts it.
"""

import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from tracer.entrypoints.connector import RefusedError, Row
from tracer.entrypoints.odoo.client import Odoo, OdooError
from tracer.entrypoints.odoo.export import OPEN
from tracer.entrypoints.odoo.units import units_of

ARROW: Final = " → "
UNDO: Final = "-undo"
# How the moves of a document are found, by what is written in a note.
_ARRIVING: Final = {"receipt": "picking_id.name", "made_by": "production_id.name"}
_GOING: Final = {
    "order": "sale_line_id.order_id.name",
    "production": "raw_material_production_id.name",
}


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
                    await self._change(key, payload, 1)
                case "release_stock" | "release_inbound":
                    await self._change(key, payload, -1)
                case "transfer_stock":
                    await self._transfer(key, payload)
                case "create_purchase_order":
                    await self._purchase(key, payload)
                case "create_production_order":
                    await self._produce(key, payload)
                case "cancel_purchase":
                    await self._call_off(key, payload)
                case "reschedule_production":
                    await self._begin_later(key, payload)
                case "expedite_shipment":
                    receipt = await self._receipt(payload["shipment"])
                    await self._task(key, "stock.picking", receipt["id"], "Expedite this receipt")
                case "notify_customer":
                    order = await self._one("sale.order", payload["order"])
                    when = payload.get("new_date") or "not known yet"
                    text = f"Tell the customer about the delay; new date: {when}"
                    await self._task(key, "sale.order", order["id"], text)
                case _:
                    raise RefusedError(f"this connector does not know {operation}")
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
            if model in ("stock.picking", "mrp.production"):
                await self._odoo.call(model, "action_cancel", [number])
                return True
            note = await self._note(number) if model == "mail.message" else {}
            if "begins" in note:
                if await self._odoo.created(key + UNDO) is None:
                    await self._note_begin(key + UNDO, note["move"], note["begins"], note["was"])
                await self._find(key)
                return True
            if "to" not in note:
                raise RefusedError("this has to be undone by a person in Odoo")
            if await self._odoo.created(key + UNDO) is None:
                level = await self._level(note)
                await self._write_down(key + UNDO, note, level, level - (note["to"] - note["from"]))
            await self._find(key)
            return True

    # ------------------------------------------------------------- something new

    async def _transfer(self, key: str, payload: Mapping[str, str]) -> None:
        source, target = [await self._warehouse(payload[k]) for k in ("from_site", "to_site")]
        product = await self._product(payload["product"])
        quantity = await self._own(product, payload["quantity"])
        await self._must_be_free(product, source, quantity)
        kind, start, end = source["int_type_id"][0], source["lot_stock_id"], target["lot_stock_id"]
        await self._odoo.create_once(key, "stock.picking", {
            "picking_type_id/.id": kind,
            "location_id/.id": start[0],
            "location_dest_id/.id": end[0],
            "origin": payload.get("order") or payload.get("production") or "TRACER",
            "move_ids/name": product["display_name"],
            "move_ids/product_id/.id": product["id"],
            "move_ids/product_uom_qty": quantity,
            "move_ids/product_uom/.id": product["uom_id"][0],
            "move_ids/location_id/.id": start[0],
            "move_ids/location_dest_id/.id": end[0],
        })  # fmt: skip

    async def _purchase(self, key: str, payload: Mapping[str, str]) -> None:
        """In the unit the product is bought in: nine boxes, not 108 pieces."""
        product = await self._product(payload["product"])
        own, bought = product["uom_id"][0], product["uom_po_id"][0]
        quantity = await self._own(product, payload["quantity"])
        values: dict[str, Any] = {
            "partner_id/.id": int(payload["supplier"].rpartition("-")[2]),
            "origin": "TRACER",
            "order_line/product_id/.id": product["id"],
            "order_line/product_qty": round(
                (await units_of(self._odoo)).convert(quantity, own, bought), 6
            ),
            "order_line/product_uom/.id": bought,
        }
        if "to_site" in payload:
            warehouse = await self._warehouse(payload["to_site"])
            values["picking_type_id/.id"] = warehouse["in_type_id"][0]
        await self._odoo.create_once(key, "purchase.order", values)

    async def _produce(self, key: str, payload: Mapping[str, str]) -> None:
        product = await self._product(payload["product"])
        values: dict[str, Any] = {
            "product_id/.id": product["id"],
            "product_qty": await self._own(product, payload["quantity"]),
            "product_uom_id/.id": product["uom_id"][0],
            "origin": "TRACER",
        }
        if "to_site" in payload:
            warehouse = await self._warehouse(payload["to_site"])
            [making] = await self._odoo.rows(
                "stock.warehouse", [("id", "=", warehouse["id"])], "manu_type_id"
            )
            values["picking_type_id/.id"] = making["manu_type_id"][0]
        await self._odoo.create_once(key, "mrp.production", values)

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
            if model != "purchase.order":
                await self._odoo.call(model, "action_assign", [number])
        return str(document["name"])

    # ------------------------------------------------------------------ a change

    async def _change(self, key: str, payload: Mapping[str, str], sign: int) -> None:
        product = await self._product(payload["product"])
        by = sign * await self._own(product, payload["quantity"])
        kind = "production" if "production" in payload else "order"
        about: Row = {kind: payload[kind], "product": product["id"]}
        if "shipment" in payload:
            about["receipt"] = (await self._receipt(payload["shipment"]))["name"]
        elif "from_production" in payload:
            about["made_by"] = payload["from_production"]
        level = await self._level(about)
        if by < 0:
            by = max(by, -level)  # already released: nothing left to do
        elif comes := _comes(about):
            coming = sum(m["product_qty"] for m in await self._arriving(about))
            free = coming - await self._linked(about, anybody=True)
            if free < by:
                raise RefusedError(f"only {free:g} of {comes} are not promised yet")
        else:
            warehouse = await self._warehouse(payload["lot"].rpartition("@")[2])
            await self._must_be_free(product, warehouse, by)
            wanted = sum(m["product_qty"] for m in await self._delivery(about))
            if level + by > wanted:
                raise RefusedError(f"{payload[kind]} only needs {wanted - level:g} more")
        await self._write_down(key, about, level, level + by)
        try:
            await self._find(key)
        except OdooError:  # refused halfway: leave nothing behind, neither goods nor note
            await self._forget(key)
            await self._bring_to(about, level)
            raise

    async def _write_down(self, key: str, about: Row, before: float, after: float) -> None:
        moves, who = await self._delivery(about), _goes(about)
        if not moves:
            raise RefusedError(f"{who} has no open delivery of this product")
        picking, production = moves[0]["picking_id"], moves[0]["raw_material_production_id"]
        what = f"from {comes}" if (comes := _comes(about)) else "in stock"
        await self._say(
            key,
            "stock.picking" if picking else "mrp.production",
            (picking or production)[0],
            {k: v for k, v in about.items() if k not in ("from", "to")}
            | {"from": before, "to": after},
            f"{moves[0]['product_id'][1]} reserved {what} for {who}: {before:g}{ARROW}{after:g}",
        )

    async def _call_off(self, key: str, payload: Mapping[str, str]) -> None:
        """All of a purchase, or some of one product. Only a purchase that is this receipt and
        nothing else."""
        receipt = payload["shipment"]
        found = await self._one(
            "stock.picking", receipt, "purchase_id", "origin", more=[OPEN]
        )  # fmt: skip
        if not found["purchase_id"]:
            raise RefusedError(f"{receipt} does not come from a purchase order")
        number, name = found["purchase_id"]
        others = await self._odoo.rows(
            "stock.picking",
            [("purchase_id", "=", number), ("name", "!=", receipt), ("state", "!=", "cancel")],
            "name",
        )
        if others:
            raise RefusedError(f"{name} also brings {others[0]['name']}; call it off by hand")
        note, text = {"cancel": number}, f"{name} is called off, its goods would come too late"
        if "product" in payload:
            note, text = await self._part_of(number, payload)
        await self._say(key, "purchase.order", number, note, text)
        try:
            await self._find(key)
        except OdooError:  # something was delivered in the meantime
            await self._forget(key)
            if "line" in note:
                await self._leave(note | {"leaves": note["was"]})
            raise

    async def _part_of(self, purchase: int, payload: Mapping[str, str]) -> tuple[Row, str]:
        product = await self._product(payload["product"])
        lines = await self._odoo.rows(
            "purchase.order.line",
            [("order_id", "=", purchase), ("product_id", "=", product["id"])],
            "product_qty", "qty_received", "product_uom",
        )  # fmt: skip
        what = product["display_name"]
        if len(lines) != 1:
            raise RefusedError(f"{what} is on {len(lines)} lines of this purchase; change it there")
        [line], own = lines, product["uom_id"][0]
        less = await self._own(product, payload["quantity"])
        unit, name = line["product_uom"]
        less = round((await units_of(self._odoo)).convert(less, own, unit), 6)
        if unit != own and less != int(less):
            raise RefusedError(f"{what} was bought by the {name}, {less:g} of them cannot be split")
        leaves = line["product_qty"] - less
        if leaves < line["qty_received"]:
            raise RefusedError(f"only {line['product_qty']:g} {name} of {what} were ordered")
        text = f"{what}: {line['product_qty']:g}{ARROW}{leaves:g} {name}, the rest comes too late"
        return {"line": line["id"], "was": line["product_qty"], "leaves": leaves}, text

    async def _leave(self, note: Row) -> str:
        """That much of a line, first on what still has to arrive for it, then on the purchase: the
        other way round, Odoo adds a return to the supplier for what is no longer wanted."""
        [line] = await self._odoo.rows(
            "purchase.order.line", [("id", "=", note["line"])],
            "product_qty", "qty_received", "product_uom", "order_id",
        )  # fmt: skip
        moves = await self._odoo.rows(
            "stock.move",
            [("purchase_line_id", "=", line["id"]), ("picking_code", "=", "incoming"), OPEN],
            "product_uom_qty", "product_uom",
        )  # fmt: skip
        units, ordered_in = await units_of(self._odoo), line["product_uom"][0]
        coming = note["leaves"] - line["qty_received"]
        for move in moves:
            there, unit = move["product_uom_qty"], move["product_uom"][0]
            most = round(units.convert(coming, ordered_in, unit), 6)
            stays = most if move is moves[-1] else min(there, most)
            if stays != there:
                values = {"product_uom_qty": stays}
                await self._odoo.call("stock.move", "write", [move["id"]], values)
            coming -= units.convert(stays, unit, ordered_in)
        if line["product_qty"] != note["leaves"]:
            values = {"product_qty": note["leaves"]}
            await self._odoo.call("purchase.order.line", "write", [line["id"]], values)
        return str(line["order_id"][1])

    async def _begin_later(self, key: str, payload: Mapping[str, str]) -> None:
        found = await self._one("mrp.production", payload["production"], "state", "date_start")
        if found["state"] != "confirmed":
            raise RefusedError(f"{payload['production']} has started, or was never confirmed")
        begins = f"{datetime.fromisoformat(payload['starts_at']).astimezone(UTC):%Y-%m-%d %H:%M:%S}"
        await self._note_begin(key, found["id"], found["date_start"], begins)

    async def _note_begin(self, key: str, number: int, was: str, begins: str) -> None:
        """Odoo takes the work orders of a production that is moved off the calendar."""
        planned = await self._odoo.rows(
            "mrp.production", [("id", "=", number), ("is_planned", "=", True)], "name"
        )
        again = "; its work orders have to be planned again" if planned else ""
        note = {"move": number, "was": was, "begins": begins}
        text = f"begins {was}{ARROW}{begins} UTC, so that another one can use the machine{again}"
        await self._say(key, "mrp.production", number, note, text)

    async def _begin(self, note: Row) -> str:
        [production] = await self._odoo.rows(
            "mrp.production", [("id", "=", note["move"])], "name", "date_start"
        )
        if production["date_start"] != note["begins"]:
            values = {"date_start": note["begins"]}
            await self._odoo.call("mrp.production", "write", [note["move"]], values)
        return str(production["name"])

    async def _forget(self, key: str) -> None:
        _, note = await self._odoo.created(key) or ("", 0)
        await self._odoo.call("mail.message", "unlink", [note])

    async def _say(self, key: str, model: str, number: int, note: Row, text: str) -> None:
        await self._odoo.create_once(key, "mail.message", {
            "model": model,
            "res_id": number,
            "message_type": "comment",
            "subtype_id/id": "mail.mt_note",
            "subject": json.dumps(note),
            "body": f"<p>TRACER: {text}</p>",
        })  # fmt: skip

    async def _note(self, number: int) -> Row:
        [note] = await self._odoo.rows("mail.message", [("id", "=", number)], "subject")
        found: Row = json.loads(note["subject"])
        return found

    async def _cancelled(self, number: int) -> str:
        [purchase] = await self._odoo.rows("purchase.order", [("id", "=", number)], "name", "state")
        if purchase["state"] != "cancel":
            await self._odoo.call("purchase.order", "button_cancel", [number])
        return str(purchase["name"])

    async def _bring_to(self, about: Row, target: float) -> str:
        moves = await self._delivery(about)
        if _comes(about):
            await self._link(about, target)
        else:
            change = target - await self._level(about)
            for move in moves:
                step = max(-move["held"], min(change, move["product_qty"] - move["held"]))
                if step:
                    values = {"quantity": (move["held"] + step) * move["counted_in"]}
                    await self._odoo.call("stock.move", "write", [move["id"]], values)
                    change -= step
        if moves and abs(await self._level(about) - target) > 1e-6:
            raise OdooError(f"Odoo did not accept {target:g} for {_goes(about)}")
        document = moves[0]["picking_id"] if moves else None
        return str(document[1]) if document else _goes(about)

    async def _link(self, about: Row, target: float) -> None:
        """What Odoo calls Allocation on a receipt, with the same two buttons."""
        report = "report.stock.report_reception"
        arriving = [m["id"] for m in await self._arriving(about)]
        change = target - await self._level(about)
        for move in await self._delivery(about):
            if change < 0 and set(move["move_orig_ids"]) & set(arriving):  # all of it, then less
                size = move["product_qty"]
                await self._odoo.call(report, "action_unassign", [], move["id"], size, arriving)
                change += size
        for move in await self._delivery(about):
            if change > 0 and not move["move_orig_ids"]:
                step = min(change, move["product_qty"])
                await self._odoo.call(
                    report, "action_assign", [], [move["id"]], [step], [arriving]
                )  # fmt: skip
                change -= step

    async def _level(self, about: Row) -> float:
        if _comes(about):
            return await self._linked(about)
        return float(sum(m["held"] for m in await self._delivery(about)))

    async def _linked(self, about: Row, *, anybody: bool = False) -> float:
        arriving = {m["id"] for m in await self._arriving(about)}
        moves = await self._odoo.rows(
            "stock.move",
            [("move_orig_ids", "in", list(arriving)), OPEN]
            + ([] if anybody else [_one_of(_GOING, about)]),
            "product_qty",
        )
        return float(sum(m["product_qty"] for m in moves))

    # ------------------------------------------------------------------ look up

    async def _find(self, key: str) -> str | None:
        found = await self._odoo.created(key)
        if found is None:
            return None
        model, number = found
        if model != "mail.message":
            return await self._finish(model, number)
        undone = await self._odoo.created(key + UNDO)  # then that note has the last word
        note = await self._note(undone[1] if undone else number)
        if "cancel" in note:
            return await self._cancelled(note["cancel"])
        if "line" in note:
            return await self._leave(note)
        if "begins" in note:
            return await self._begin(note)
        return await self._bring_to(note, note["to"])

    async def _own(self, product: Row, amount: str) -> float:
        """TRACER's quantity as Odoo counts this product. The units are read every time: someone
        may have added the one that matters a minute ago."""
        measure = (await units_of(self._odoo)).measures.get(product["uom_id"][0])
        if measure is None:
            raise RefusedError(f"the unit of {product['display_name']} is not known")
        return measure.back(amount)

    async def _must_be_free(self, product: Row, warehouse: Row, quantity: float) -> None:
        stock = await self._odoo.rows(
            "stock.quant",
            [("product_id", "=", product["id"]), ("location_id.usage", "=", "internal"),
             ("warehouse_id", "=", warehouse["id"])],
            "quantity", "reserved_quantity",
        )  # fmt: skip
        free = sum(q["quantity"] - q["reserved_quantity"] for q in stock)
        if free < quantity:
            raise RefusedError(
                f"only {free:g} x {product['display_name']} are free in {warehouse['name']}"
            )

    async def _delivery(self, about: Row) -> list[Row]:
        """The moves that take these goods to their order or production, with what they hold in the
        unit of the product: a move can count in another one."""
        kind = [("picking_code", "=", "outgoing")] if "order" in about else []
        # Without Manufacturing, Odoo does not know the field.
        production = ["raw_material_production_id"] if "production" in about else []
        moves = await self._odoo.rows(
            "stock.move",
            [_one_of(_GOING, about), OPEN, ("product_id", "=", about["product"]), *kind],
            "product_uom_qty", "product_qty", "quantity", "picking_id", "product_id",
            "move_orig_ids", *production,
        )  # fmt: skip
        for m in moves:
            m["counted_in"] = m["product_uom_qty"] / m["product_qty"] if m["product_qty"] else 1.0
            m["held"] = m["quantity"] / m["counted_in"]
            m.setdefault("raw_material_production_id", None)
        return moves

    async def _arriving(self, about: Row) -> list[Row]:
        return await self._odoo.rows(
            "stock.move",
            [_one_of(_ARRIVING, about), OPEN, ("product_id", "=", about["product"])],
            "product_qty",
        )

    async def _product(self, key: str) -> Row:
        number = key.removeprefix("PRODUCT-")
        by = ("id", int(number)) if number != key and number.isdigit() else ("default_code", key)
        return await self._one(
            "product.product", by[1], "display_name", "uom_id", "uom_po_id", field=by[0]
        )

    async def _receipt(self, name: str) -> Row:
        return await self._one("stock.picking", name, more=[OPEN])

    async def _warehouse(self, code: str) -> Row:
        return await self._one(
            "stock.warehouse", code, "name", "lot_stock_id", "int_type_id", "in_type_id",
            field="code",
        )  # fmt: skip

    async def _one(
        self, model: str, value: Any, *fields: str, field: str = "name", more: Any = ()
    ) -> Row:
        found = await self._odoo.rows(model, [(field, "=", value), *more], *(fields or ("name",)))
        if len(found) != 1:
            raise RefusedError(f"{len(found) or 'no'} open documents in Odoo are called {value}")
        return found[0]


def _one_of(fields: Mapping[str, str], about: Row) -> tuple[str, str, Any]:
    kind = next(k for k in fields if k in about)
    return fields[kind], "=", about[kind]


def _comes(about: Row) -> str | None:
    return about.get("receipt") or about.get("made_by")


def _goes(about: Row) -> str:
    return str(about.get("order") or about.get("production"))
