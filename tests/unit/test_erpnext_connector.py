"""The parts of the ERPNext connector that need no ERPNext. tests/connectors tries the rest."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from tracer.entrypoints.erpnext.client import ErpNext, ErpNextError
from tracer.entrypoints.erpnext.export import ErpNextSettings, export

NOW = datetime(2027, 1, 1, tzinfo=UTC)

_ITEM = {"min_order_qty": 0, "lead_time_days": 0, "safety_stock": 0, "purchase_uom": None,
         "default_bom": None}  # fmt: skip
_LINE = {"received_qty": 0, "conversion_factor": 1, "expected_delivery_date": None,
         "warehouse": "Stores - A"}  # fmt: skip
ROWS: dict[str, list[dict[str, Any]]] = {
    "Company": [{"default_currency": "PKR"}],
    "Supplier": [{"name": "SUP-1", "supplier_name": "Flow"}],
    "Warehouse": [
        {"name": "Stores - A", "warehouse_type": None, "is_rejected_warehouse": 0},
        {"name": "Finished - A", "warehouse_type": None, "is_rejected_warehouse": 0},
        {"name": "On the road - A", "warehouse_type": "Transit", "is_rejected_warehouse": 0},
    ],
    "Item": [
        {"name": "FAN", "item_name": "Fan", "stock_uom": "Nos", **_ITEM},
        {"name": "WIRE", "item_name": "Wire", "stock_uom": "Meter", **_ITEM},
        {"name": "ODD", "item_name": "Odd", "stock_uom": "Fathom", **_ITEM},
    ],
    "UOM Conversion Detail": [{"parent": "WIRE", "uom": "Roll", "conversion_factor": 100}],
    "Purchase Order": [
        {"name": "PO-1", "supplier": "SUP-1", "schedule_date": "2027-01-04", "currency": "PKR",
         "per_received": 0, "per_billed": 0},
        {"name": "PO-2", "supplier": "SUP-1", "schedule_date": "2027-01-04", "currency": "PKR",
         "per_received": 50, "per_billed": 0},
    ],
    "Purchase Order Item": [
        {"parent": "PO-1", "idx": 1, "item_code": "WIRE", "qty": 3, "net_amount": 9000.0,
         "schedule_date": "2027-01-04", **_LINE, "conversion_factor": 100, "uom": "Roll"},
        # One order, two dates: two shipments, and each answers to the number of the order.
        {"parent": "PO-2", "idx": 1, "item_code": "FAN", "qty": 5, "net_amount": 1.0,
         "schedule_date": "2027-01-04", **_LINE, "received_qty": 2},
        {"parent": "PO-2", "idx": 2, "item_code": "FAN", "qty": 7, "net_amount": 1.0,
         "schedule_date": "2027-02-04", **_LINE, "expected_delivery_date": "2027-02-09"},
        {"parent": "PO-2", "idx": 3, "item_code": "ODD", "qty": 0, "net_amount": 0.0,
         "schedule_date": "2027-02-04", **_LINE},
    ],
    "Sales Order": [
        {"name": "SO-1", "customer": "CUS-1", "customer_name": "Hospital",
         "delivery_date": "2027-01-09"},
    ],
    "Sales Order Item": [
        {"parent": "SO-1", "idx": 1, "item_code": "FAN", "qty": 10, "delivered_qty": 4,
         "conversion_factor": 1, "delivery_date": "2027-01-09", "warehouse": "Finished - A"},
    ],
    "Work Order": [
        {"name": "WO-1", "production_item": "FAN", "qty": 8, "produced_qty": 2,
         "status": "Not Started", "planned_start_date": "2027-01-05 08:00:00",
         "planned_end_date": None, "expected_delivery_date": "2027-01-07",
         "fg_warehouse": "Finished - A", "source_warehouse": "Stores - A"},
    ],
    "Work Order Item": [
        {"parent": "WO-1", "idx": 1, "item_code": "WIRE", "required_qty": 16,
         "transferred_qty": 4},
    ],
    "Stock Reservation Entry": [
        {"item_code": "FAN", "warehouse": "Finished - A", "voucher_type": "Sales Order",
         "voucher_no": "SO-1", "reserved_qty": 3, "delivered_qty": 0},
        {"item_code": "FAN", "warehouse": "Stores - A", "voucher_type": "Sales Order",
         "voucher_no": "SO-OF-ANOTHER-KIND", "reserved_qty": 2, "delivered_qty": 0},
    ],
    "BOM": [{"name": "BOM-1", "item": "FAN", "quantity": 4, "base_operating_cost": 100.0}],
    "BOM Operation": [{"parent": "BOM-1", "workstation": "Press", "time_in_mins": 5.0}],
    "Work Order Operation": [
        {"parent": "WO-1", "workstation": "Saw", "time_in_mins": 9.0},
        {"parent": "WO-1", "workstation": "Press", "time_in_mins": 50.0},
        {"parent": "WO-1", "workstation": None, "time_in_mins": 99.0},
    ],
    "Workstation": [{"name": "Saw", "production_capacity": 1},
                    {"name": "Press", "production_capacity": 2}],
    "BOM Item": [{"parent": "BOM-1", "item_code": "WIRE", "stock_qty": 8}],
    "Bin": [
        {"item_code": "FAN", "warehouse": "Stores - A", "actual_qty": 5},
        {"item_code": "FAN", "warehouse": "Finished - A", "actual_qty": 4},
    ],
    "Item Price": [
        {"item_code": "WIRE", "supplier": "SUP-1", "uom": "Roll", "currency": "PKR",
         "price_list_rate": rate, "lead_time_days": 6, "valid_from": since, "valid_upto": until,
         "price_list": "Standard Buying"}
        for rate, since, until in (
            (2500.0, "2026-01-01", None), (3000.0, "2026-12-01", None),
            (100.0, "2026-12-02", "2026-12-31"),
        )
    ],
}  # fmt: skip


class SomeErpNext(ErpNext):
    def __init__(self) -> None:
        super().__init__(httpx2.AsyncClient())

    async def rows(
        self, doctype: str, filters: Sequence[Any], *fields: str, of: str | None = None
    ) -> list[dict[str, Any]]:
        return ROWS[doctype]

    async def setting(self, doctype: str, field: str) -> Any:
        return {"time_zone": "Asia/Karachi", "default_fg_warehouse": "Finished - A"}[field]


async def test_the_export_says_what_erpnext_says() -> None:
    settings = ErpNextSettings(
        connector_token=SecretStr("connector-token-for-tests"), erpnext_company="A",
        same_place={"Finished - A": "Stores - A"}, assumed_production=50, cancellation_percent=10,
    )  # fmt: skip
    file = await export(SomeErpNext(), NOW, known=settings)
    things = {key: e["attributes"] for key, e in file.entities.items()}
    links = {(r["type"], r["from"]["key"], r["to"]["key"]): r["attributes"]
             for r in file.relations}  # fmt: skip

    # Two warehouses in one building are one place; goods on the road are nowhere yet.
    assert [key for kind, key in things if kind == "WAREHOUSE"] == ["Stores - A"]
    assert ("PRODUCT", "ODD") not in things
    assert things["SHIPMENT", "PO-1"] == {
        "status": "planned",
        "planned_arrival": "2027-01-04T00:00:00+05:00",
        "expected_arrival": "2027-01-04T00:00:00+05:00",
        "purchase_value": {"amount": "9000.00", "currency": "PKR"},
        "cancellation_fee": {"amount": "900.00", "currency": "PKR"},
    }
    assert links["CARRIES", "PO-1", "WIRE"] == {  # whole rolls of it can be called off
        "quantity": {"amount": "300", "unit": "M"},
        "value": {"amount": "9000.00", "currency": "PKR"},
        "sold_in": {"amount": "100", "unit": "M"},
    }  # fmt: skip
    assert links["CARRIES", "PO-2/1", "FAN"]["quantity"]["amount"] == "3"
    assert file.entities["SHIPMENT", "PO-2/2"]["aliases"] == ["PO-2"]
    late = things["SHIPMENT", "PO-2/2"]
    assert (late["planned_arrival"][:10], late["expected_arrival"][:10]) == (
        "2027-02-04", "2027-02-09")  # fmt: skip
    assert "purchase_value" not in late  # a part of it has come: it cannot be cancelled
    assert links["REQUIRES", "SO-1", "FAN"]["quantity"]["amount"] == "6"
    assert things["CUSTOMER_ORDER", "SO-1"]["promised_date"] == "2027-01-09T23:59:59+05:00"
    assert links["REQUIRES", "WO-1", "WIRE"]["quantity"]["amount"] == "12"
    assert links["PRODUCES", "WO-1", "FAN"]["quantity"]["amount"] == "6"
    # 9 are there, 2 belong to an order that is not exported.
    assert links["LOT_OF", "FAN@Stores - A", "FAN"]["quantity"]["amount"] == "7"
    [taken] = [v for (kind, *_), v in links.items() if kind == "ALLOCATES"]
    assert taken["quantity"]["amount"] == "3"
    assert ("OCCUPIES", "WO-1", "Press") in links  # the narrow one, where two run side by side
    assert ("OCCUPIES", "FAN", "Press") in links
    assert file.entities["WORK_CENTER", "Press"]["attributes"] == {"parallel": 2}
    assert links["MADE_FROM", "FAN", "WIRE"] == {
        "quantity": {"amount": "8", "unit": "M"}, "makes": {"amount": "4", "unit": "EACH"},
    }  # fmt: skip
    assert links["MADE_AT", "FAN", "Stores - A"]["cost_per_unit"]["amount"] == "25"
    offer = links["SUPPLIES", "SUP-1", "WIRE"]
    assert offer["unit_price"]["amount"] == "3000"  # the newest one that is valid today
    assert offer["sold_in"] == {"amount": "100", "unit": "M"}


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"_server_messages": json.dumps([json.dumps(
            {"message": "Row 1: <b>Stock</b> can&#39;t be reserved"})])},
         "Row 1: Stock can't be reserved"),
        ({"exc_type": "DuplicateEntryError"}, "DuplicateEntryError"),
        ({}, "ERPNext refused (417)"),
    ],
)  # fmt: skip
async def test_a_refusal_is_told_in_the_words_of_erpnext(body: dict[str, Any], said: str) -> None:
    answer = httpx2.MockTransport(lambda _: httpx2.Response(417, json=body))
    async with httpx2.AsyncClient(transport=answer, base_url="http://erp.test") as client:
        with pytest.raises(ErpNextError) as refused:
            await ErpNext(client).update("Purchase Order", "PO-1", {"docstatus": 2})
    assert str(refused.value) == said
