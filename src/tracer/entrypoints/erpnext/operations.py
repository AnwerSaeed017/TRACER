"""Approved actions as ERPNext documents. Each happens once, however often it is asked for.

The key of an action is stored in a field that is unique in ERPNext's own database:

* **Something new** (a purchase, a production, a request to move goods, a task for a person): the
  document is created and submitted together with its key, in one transaction.
* **A change** (stock reserved for an order, a purchase called off, a production begun later):
  first a closed task on the document says "pump for SAL-ORD-1: 6 → 10" and carries the key, then
  the quantity is brought to the number in it. Doing that twice leads to the same number.

What ERPNext has no document for becomes a task for a person on the order it is about: to expedite
a purchase, to tell a customer, and to keep goods that are still on their way for one order. Goods
are moved between sites with a request to the warehouse, because an ERPNext transfer would book
them as arrived at once.
"""

import asyncio
import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from tracer.entrypoints.connector import RefusedError, Row
from tracer.entrypoints.erpnext.client import (
    CANCELLED,
    NOTE,
    SUBMITTED,
    ErpNext,
    ErpNextError,
)
from tracer.entrypoints.erpnext.export import SALE, ErpNextSettings, Item, items_of, prices_of

ARROW: Final = " → "
UNDO: Final = "-undo"
RESERVATION: Final = "Stock Reservation Entry"
WORK: Final = "Work Order"


class Operations:
    def __init__(self, erpnext: ErpNext, settings: ErpNextSettings) -> None:
        self._erpnext = erpnext
        self._settings = settings
        self._company = settings.erpnext_company
        self._one_at_a_time = asyncio.Lock()

    async def submit(self, key: str, operation: str, payload: Mapping[str, str]) -> str:
        async with self._one_at_a_time:
            if (known := await self._find(key)) is not None:
                return known
            match operation:
                case "reserve_stock":
                    await self._reserve(key, payload, 1)
                case "release_stock":
                    await self._reserve(key, payload, -1)
                case "allocate_inbound":
                    await self._keep(key, payload, "Keep")
                case "release_inbound":
                    await self._keep(key, payload, "No longer keep")
                case "transfer_stock":
                    await self._transfer(key, payload)
                case "create_purchase_order":
                    await self._purchase(key, payload)
                case "create_production_order":
                    await self._produce(key, payload)
                case "cancel_purchase" if "product" in payload:
                    await self._cancel_part(key, payload)
                case "cancel_purchase":
                    await self._change(
                        key, "Purchase Order", payload["shipment"], {"cancel": payload["shipment"]},
                        "called off, its goods would come too late",
                    )  # fmt: skip
                case "reschedule_production":
                    await self._begin_later(key, payload)
                case "expedite_shipment":
                    number = payload["shipment"].partition("/")[0]
                    await self._task(key, "Purchase Order", number, "Ask for a faster delivery")
                case "notify_customer":
                    when = payload.get("new_date") or "not known yet"
                    text = f"Tell the customer about the delay; new date: {when}"
                    await self._task(key, SALE, payload["order"], text)
                case _:
                    raise RefusedError(f"this connector does not know {operation}")
            return await self._find(key) or key

    async def find(self, key: str) -> str | None:
        async with self._one_at_a_time:
            return await self._find(key)

    async def reverse(self, key: str) -> bool:
        """False: there is nothing under this key."""
        async with self._one_at_a_time:
            found = await self._erpnext.created(key)
            if found is None:
                return False
            doctype, document = found
            if doctype != "ToDo":
                if document["docstatus"] != CANCELLED:
                    await self._erpnext.update(doctype, document["name"], {"docstatus": CANCELLED})
                return True
            note = json.loads(document[NOTE] or "{}")
            if "cancel" in note or "line" in note:
                raise RefusedError("a cancelled purchase has to be ordered again by a person")
            if "begins" in note:
                if await self._erpnext.created(key + UNDO) is None:
                    back = note | {"begins": note["was"], "was": note["begins"]}
                    await self._write_down(key + UNDO, WORK, note["move"], back, _moved(back))
                    await self._erpnext.update("ToDo", document["name"], {"status": "Cancelled"})
            elif "to" not in note:
                await self._erpnext.update("ToDo", document["name"], {"status": "Cancelled"})
            elif await self._erpnext.created(key + UNDO) is None:
                level = sum(e["reserved_qty"] for e in await self._reserved(note))
                back = note | {"from": level, "to": level - (note["to"] - note["from"])}
                await self._write_down(key + UNDO, SALE, note["order"], back, _said(back))
            await self._find(key)
            return True

    # ------------------------------------------------------------- something new

    async def _transfer(self, key: str, payload: Mapping[str, str]) -> None:
        item = await self._item(payload["product"])
        quantity = item.measure.back(payload["quantity"])
        source = await self._with_enough(item, payload["from_site"], quantity)
        day = await self._day(self._settings.transfer_days)
        await self._erpnext.create_once(key, "Material Request", {
            "material_request_type": "Material Transfer",
            "company": self._company,
            "schedule_date": day,
            "docstatus": SUBMITTED,
            "items": [{"item_code": item.row["name"], "qty": quantity, "from_warehouse": source,
                       "uom": item.row["stock_uom"], "conversion_factor": 1,
                       "warehouse": payload["to_site"],
                       "schedule_date": day}],
        })  # fmt: skip

    async def _purchase(self, key: str, payload: Mapping[str, str]) -> None:
        """At the price the plan was made with, and in its unit: nine boxes, not 108 pieces."""
        item = await self._item(payload["product"])
        found = await prices_of(
            self._erpnext, await self._day(0), ["item_code", "=", payload["product"]],
            ["supplier", "=", payload["supplier"]],
        )  # fmt: skip
        if not found:
            raise RefusedError(f"{payload['supplier']} has no price for {payload['product']} today")
        price = found[0]
        factor = item.factors.get(price["uom"], 1) if price["uom"] else 1
        day = await self._day(price["lead_time_days"] or item.row["lead_time_days"] or 0)
        line = {
            "item_code": item.row["name"],
            "qty": item.measure.back(payload["quantity"]) / float(factor),
            "uom": price["uom"] or item.row["stock_uom"],
            "conversion_factor": float(factor),
            "rate": price["price_list_rate"],
            "schedule_date": day,
        } | ({"warehouse": payload["to_site"]} if "to_site" in payload else {})
        await self._erpnext.create_once(key, "Purchase Order", {
            "supplier": payload["supplier"],
            "company": self._company,
            "currency": price["currency"],
            "buying_price_list": price["price_list"],
            "schedule_date": day,
            "docstatus": SUBMITTED,
            "items": [line],
        })  # fmt: skip

    async def _produce(self, key: str, payload: Mapping[str, str]) -> None:
        item = await self._item(payload["product"])
        if not item.row["default_bom"]:
            raise RefusedError(f"{payload['product']} has no default bill of materials")
        ask = self._erpnext.setting
        done = await ask("Manufacturing Settings", "default_fg_warehouse")
        working = await ask("Manufacturing Settings", "default_wip_warehouse")
        site = payload.get("to_site") or done
        same = self._settings.same_place
        await self._erpnext.create_once(key, WORK, {
            "production_item": item.row["name"],
            "bom_no": item.row["default_bom"],
            "qty": item.measure.back(payload["quantity"]),
            "company": self._company,
            "planned_start_date": f"{await self._day(0)} 00:00:00",
            "fg_warehouse": done if done and same.get(done, done) == site else site,
            "source_warehouse": site,
            # Without a place for work in progress, components are taken when the product is ready.
            **({"wip_warehouse": working} if working else {"skip_transfer": 1}),
            "docstatus": SUBMITTED,
        })  # fmt: skip

    async def _keep(self, key: str, payload: Mapping[str, str], verb: str) -> None:
        comes = payload.get("shipment") or payload.get("from_production")
        doctype = WORK if "production" in payload else SALE
        goes = payload.get("production") or payload["order"]
        what = f"{payload['quantity']} x {payload['product']} from {comes}"
        await self._task(key, doctype, goes, f"{verb} {what} for {goes}")

    async def _task(
        self, key: str, doctype: str, name: str, text: str, **more: Any
    ) -> None:  # fmt: skip
        if not await self._erpnext.rows(doctype, [["name", "=", name]]):
            raise RefusedError(f"there is no {doctype} {name} in ERPNext")
        await self._erpnext.create_once(key, "ToDo", {
            "reference_type": doctype, "reference_name": name, "description": f"{text} (TRACER)",
            "status": "Open", "priority": "High",
        } | more)  # fmt: skip

    # ------------------------------------------------------------------ a change

    async def _change(self, key: str, doctype: str, name: str, note: Row, text: str) -> None:
        await self._write_down(key, doctype, name, note, text)
        try:
            await self._find(key)
        except ErpNextError:  # refused halfway: leave nothing behind, neither goods nor note
            _, task = await self._erpnext.created(key) or ("", {"name": ""})
            if "from" in note:
                await self._bring_to(note, note["from"])
            await self._erpnext.delete("ToDo", task["name"])
            raise

    async def _cancel_part(self, key: str, payload: Mapping[str, str]) -> None:
        number, item = payload["shipment"], await self._item(payload["product"])
        lines = [e for e in await self._bought(number) if e["item_code"] == item.row["name"]]
        what = item.row["item_name"]
        if len(lines) != 1:
            raise RefusedError(f"{what} is on {len(lines)} lines of {number}; change it there")
        [line] = lines
        less = round(item.measure.back(payload["quantity"]) / line["conversion_factor"], 6)
        if line["conversion_factor"] != 1 and less != int(less):
            raise RefusedError(f"{what} was bought by the {line['uom']}, {less:g} cannot be split")
        leaves = line["qty"] - less
        if leaves < line["received_qty"]:
            raise RefusedError(f"only {line['qty']:g} {line['uom']} of {what} were ordered")
        note = {"line": line["name"], "of": number, "leaves": leaves}
        text = f"{what}: {line['qty']:g}{ARROW}{leaves:g} {line['uom']}, the rest comes too late"
        await self._change(key, "Purchase Order", number, note, text)

    async def _begin_later(self, key: str, payload: Mapping[str, str]) -> None:
        """A submitted Work Order may still be moved. Its Job Cards stay where they are, ERPNext
        has no way to move them along: then the note stays open, as a task for a person."""
        found = await self._erpnext.rows(
            WORK, [["name", "=", payload["production"]], ["docstatus", "=", SUBMITTED]],
            "status", "planned_start_date",
        )  # fmt: skip
        if not found or found[0]["status"] not in ("Submitted", "Not Started"):
            raise RefusedError(f"{payload['production']} has started, or was never submitted")
        begins = datetime.fromisoformat(payload["starts_at"]).astimezone(await self._zone())
        was = found[0]["planned_start_date"]
        cards = await self._erpnext.rows("Job Card", [["work_order", "=", payload["production"]]])
        note = {
            "move": payload["production"],
            "was": was,
            "begins": f"{begins:%Y-%m-%d %H:%M:%S}",
            "cards": bool(cards),
        }
        await self._change(key, WORK, payload["production"], note, _moved(note))

    async def _begin(self, note: Row) -> str:
        [order] = await self._erpnext.rows(
            WORK, [["name", "=", note["move"]]], "planned_start_date", "planned_end_date"
        )
        was, begins = order["planned_start_date"], note["begins"]
        if was != begins:
            values = {"planned_start_date": begins}
            if end := order["planned_end_date"]:
                read = datetime.fromisoformat
                values["planned_end_date"] = str(read(end) + (read(begins) - read(was)))
            await self._erpnext.update(WORK, note["move"], values)
        return str(note["move"])

    async def _bought(self, number: str) -> list[Row]:
        return await self._erpnext.rows(
            "Purchase Order Item", [["parent", "=", number]],
            "item_code", "qty", "received_qty", "rate", "uom", "conversion_factor",
            "schedule_date", of="Purchase Order",
        )  # fmt: skip

    async def _leave(self, note: Row) -> str:
        """That much of a line. ERPNext wants to see every line that stays."""
        lines = await self._bought(note["of"])
        before = {e["name"]: e["qty"] for e in lines}
        if before.get(note["line"], 0) != note["leaves"]:
            quantities = before | {note["line"]: note["leaves"]}
            same = ("item_code", "rate", "uom", "conversion_factor", "schedule_date")
            asked = [
                {"docname": e["name"], "qty": quantities[e["name"]], **{k: e[k] for k in same}}
                for e in lines
            ]
            await self._erpnext.run(
                "erpnext.controllers.accounts_controller.update_child_qty_rate",
                parent_doctype="Purchase Order", parent_doctype_name=note["of"],
                trans_items=json.dumps([e for e in asked if e["qty"] > 0]),
            )  # fmt: skip
        return str(note["of"])

    async def _write_down(self, key: str, doctype: str, name: str, note: Row, text: str) -> None:
        more = {NOTE: json.dumps(note), "status": "Open" if note.get("cards") else "Closed"}
        await self._task(key, doctype, name, text, **more)

    async def _reserve(self, key: str, payload: Mapping[str, str], sign: int) -> None:
        if "production" in payload:  # ERPNext keeps nothing for a work order before it starts
            verb = "Keep" if sign > 0 else "No longer keep"
            return await self._keep(key, {**payload, "shipment": payload["lot"]}, verb)
        item = await self._item(payload["product"])
        note: Row = {
            "order": payload["order"],
            "item": item.row["name"],
            "place": payload["lot"].rpartition("@")[2],
        }
        level = sum(e["reserved_qty"] for e in await self._reserved(note))
        by = sign * item.measure.back(payload["quantity"])
        if by > 0:
            await self._with_enough(item, note["place"], by)
        note |= {"from": level, "to": max(0.0, level + by)}
        await self._change(key, SALE, payload["order"], note, _said(note))
        return None

    async def _bring_to(self, note: Row, target: float) -> str:
        entries = await self._reserved(note)
        change = target - sum(e["reserved_qty"] for e in entries)
        for entry in reversed(entries):
            if change < 0:  # an entry cannot shrink: all of it, and the rest again
                await self._erpnext.update(RESERVATION, entry["name"], {"docstatus": CANCELLED})
                change += entry["reserved_qty"]
        if change > 0:
            await self._reserve_more(note, change)
        return str(note["order"])

    async def _reserve_more(self, note: Row, quantity: float) -> None:
        item = await self._item(note["item"])
        warehouse = await self._with_enough(item, note["place"], quantity)
        lines = await self._erpnext.rows(
            "Sales Order Item", [["parent", "=", note["order"]], ["item_code", "=", note["item"]]],
            "stock_qty", "delivered_qty", "conversion_factor", "stock_reserved_qty", of=SALE,
        )  # fmt: skip
        for line in lines:
            open_ = line["stock_qty"] - line["delivered_qty"] * line["conversion_factor"]
            room = min(quantity, open_ - (line["stock_reserved_qty"] or 0))
            if room > 0:
                await self._erpnext.create_new(RESERVATION, {
                    "item_code": note["item"],
                    "warehouse": warehouse,
                    "company": self._company,
                    "voucher_type": SALE,
                    "voucher_no": note["order"],
                    "voucher_detail_no": line["name"],
                    "voucher_qty": line["stock_qty"],
                    "available_qty": await self._free(note["item"], warehouse),
                    "reserved_qty": room,
                    "stock_uom": item.row["stock_uom"],
                    "docstatus": SUBMITTED,
                })  # fmt: skip
                quantity -= room
        if quantity > 1e-6:
            raise ErpNextError(f"{note['order']} needs {quantity:g} less of {note['item']}")

    # ------------------------------------------------------------------ look up

    async def _find(self, key: str) -> str | None:
        found = await self._erpnext.created(key)
        if found is None:
            return None
        doctype, document = found
        if doctype != "ToDo" or not document[NOTE]:
            return str(document["name"])
        undone = await self._erpnext.created(key + UNDO)  # then that note has the last word
        note = json.loads((undone[1] if undone else document)[NOTE])
        if "line" in note:
            return await self._leave(note)
        if "begins" in note:
            return await self._begin(note)
        if "cancel" not in note:
            return await self._bring_to(note, note["to"])
        [purchase] = await self._erpnext.rows(
            "Purchase Order", [["name", "=", note["cancel"]]], "docstatus"
        )
        if purchase["docstatus"] != CANCELLED:
            await self._erpnext.update(
                "Purchase Order", purchase["name"], {"docstatus": CANCELLED}
            )  # fmt: skip
        return str(purchase["name"])

    async def _item(self, code: str) -> Item:
        items, _ = await items_of(self._erpnext, ["name", "=", code])
        if code not in items:
            raise RefusedError(f"{code} is not an item that ERPNext keeps in stock")
        return items[code]

    async def _reserved(self, note: Row) -> list[Row]:
        return await self._erpnext.rows(
            RESERVATION,
            [["docstatus", "=", SUBMITTED], ["voucher_no", "=", note["order"]],
             ["item_code", "=", note["item"]], ["warehouse", "in", self._within(note["place"])]],
            "reserved_qty",
        )  # fmt: skip

    def _within(self, place: str) -> list[str]:
        return [place, *(w for w, p in self._settings.same_place.items() if p == place)]

    async def _with_enough(self, item: Item, place: str, quantity: float) -> str:
        """The warehouse of this place that has it free."""
        free = {w: await self._free(item.row["name"], w) for w in self._within(place)}
        best = max(free, key=lambda w: free[w])
        if free[best] < quantity:
            raise RefusedError(f"only {free[best]:g} x {item.row['item_name']} are free in {best}")
        return best

    async def _free(self, code: str, warehouse: str) -> float:
        found = await self._erpnext.rows(
            "Bin", [["item_code", "=", code], ["warehouse", "=", warehouse]],
            "actual_qty", "reserved_stock",
        )  # fmt: skip
        return float(sum(b["actual_qty"] - b["reserved_stock"] for b in found))

    async def _zone(self) -> ZoneInfo:
        return ZoneInfo(await self._erpnext.setting("System Settings", "time_zone"))

    async def _day(self, days: int) -> str:
        """Where ERPNext is: it refuses a document that is due yesterday."""
        return f"{datetime.now(await self._zone()) + timedelta(days=days):%Y-%m-%d}"


def _moved(note: Row) -> str:
    cards = "; its job cards have to be moved too" if note["cards"] else ""
    numbers = f"{note['was']}{ARROW}{note['begins']}"
    return f"begins {numbers}, so that another one can use the machine{cards}"


def _said(note: Row) -> str:
    numbers = f"{note['from']:g}{ARROW}{note['to']:g}"
    return f"{note['item']} reserved in {note['place']} for {note['order']}: {numbers}"
