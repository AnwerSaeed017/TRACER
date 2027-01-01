"""The parts of the Odoo connector that need no Odoo; tests/connectors tries the rest."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tracer.entrypoints.connector import ConnectorSettings, Export, Measure, send
from tracer.entrypoints.odoo.app import OdooSettings, create_connector
from tracer.entrypoints.odoo.client import Odoo, OdooError
from tracer.entrypoints.odoo.export import export, product_keys
from tracer.entrypoints.odoo.operations import Operations

NOW = datetime(2027, 1, 1, tzinfo=UTC)
TOKEN = "connector-token-for-tests"
EACH, KG = Measure("EACH"), Measure("KG")


def known(**settings: Any) -> ConnectorSettings:
    return ConnectorSettings(connector_token=SecretStr(TOKEN), **settings)


ROWS: dict[str, list[dict[str, Any]]] = {
    "stock.warehouse": [{"id": 1, "code": "WH", "name": "Main"}],
    "product.product": [
        {"id": 5, "default_code": "P9", "name": "Pump", "uom_id": [1, "Units"],
         "product_tmpl_id": [50, "Pump"]},
        {"id": 6, "default_code": "SAND", "name": "Sand", "uom_id": [2, "kg"],
         "product_tmpl_id": [60, "Sand"]},
        {"id": 9, "default_code": "HOUR", "name": "Rent", "uom_id": [8, "Hours"],
         "product_tmpl_id": [90, "Rent"]},
    ],
    # A carton of 24 is this company's own unit; hours are nothing that is kept in stock.
    "uom.uom": [
        {"id": 1, "category_id": [1, "Unit"], "factor_inv": 1.0},
        {"id": 5, "category_id": [1, "Unit"], "factor_inv": 24.0},
        {"id": 2, "category_id": [2, "Weight"], "factor_inv": 1.0},
        {"id": 3, "category_id": [2, "Weight"], "factor_inv": 0.45359237},
        {"id": 8, "category_id": [3, "Time"], "factor_inv": 1.0},
    ],
    "ir.model.data": [
        {"id": 1, "name": "product_uom_unit", "res_id": 1},
        {"id": 2, "name": "product_uom_kgm", "res_id": 2},
        {"id": 3, "name": "product_uom_lb", "res_id": 3},
        {"id": 4, "name": "product_uom_hour", "res_id": 8},
    ],
    "ir.model": [{"id": 1, "model": "mrp.production"}],
    "mrp.production": [
        {"id": 11, "name": "WH/MO/1", "state": "confirmed", "product_id": [5, "Pump"],
         "product_qty": 10.0, "product_uom_qty": 10.0, "qty_produced": 4.0,
         "date_start": "2027-01-10 08:00:00", "date_finished": "2027-01-12 08:00:00",
         "picking_type_id": [1, "Manufacturing"]},
    ],
    "mrp.bom": [
        {"id": 12, "product_tmpl_id": [50, "Pump"], "product_id": False, "product_qty": 2.0,
         "product_uom_id": [1, "Units"], "produce_delay": 3, "picking_type_id": False},
    ],
    "mrp.bom.line": [
        {"id": 13, "bom_id": [12, ""], "product_id": [6, "Sand"], "product_qty": 5.0,
         "product_uom_id": [3, "lb"], "bom_product_template_attribute_value_ids": []},
    ],
    "mrp.workorder": [
        {"id": 14, "production_id": [11, ""], "workcenter_id": [1, "Saw"], "duration_expected": 9},
        {"id": 15, "production_id": [11, ""], "workcenter_id": [2, "Press"],
         "duration_expected": 50},
        {"id": 16, "production_id": [11, ""], "workcenter_id": [1, "Saw"], "duration_expected": 9},
    ],
    "mrp.routing.workcenter": [
        {"id": 17, "bom_id": [12, ""], "workcenter_id": [2, "Press"], "time_cycle": 5},
    ],
    "purchase.order.line": [
        {"id": 21, "order_id": [20, "P1"], "price_subtotal": 3200.0, "qty_received": 0.0,
         "currency_id": [1, "USD"], "product_id": [5, "Pump"], "product_uom": [5, "Carton"]},
    ],
    "stock.picking": [
        {"id": 7, "name": "WH/IN/1", "partner_id": [9, "Flow"], "state": "assigned",
         "scheduled_date": "2027-01-09 08:00:00", "date_deadline": "2027-01-04 08:00:00",
         "picking_type_id": [1, "Receipts"]},
    ],
    "stock.picking.type": [{"id": 1, "warehouse_id": [1, "Main"]}],
    "sale.order.line": [{"id": 3, "order_id": [2, "S1"]}],
    "sale.order": [
        {"id": 2, "name": "S1", "partner_id": [8, "Hospital"], "state": "sale",
         "commitment_date": False, "expected_date": "2027-01-06 00:00:00",
         "warehouse_id": [1, "Main"], "effective_date": False, "delivery_status": "pending"},
        {"id": 4, "name": "S0", "partner_id": [8, "Hospital"], "state": "sale",
         "commitment_date": "2026-12-20 00:00:00", "expected_date": False,
         "warehouse_id": [1, "Main"], "effective_date": "2026-12-22 10:00:00",
         "delivery_status": "full"},
    ],
    "stock.quant": [
        {"product_id": [5, "Pump"], "warehouse_id": [1, "Main"], "quantity": 100.0,
         "reserved_quantity": 90.0},
    ],
    "product.supplierinfo": [
        {"partner_id": [9, "Flow"], "product_id": False, "product_tmpl_id": [50, "Pump"],
         "price": 80.0, "currency_id": [1, "USD"], "delay": 30, "min_qty": 5.0,
         "product_uom": [5, "Carton"]},
        {"partner_id": [9, "Flow"], "product_id": False, "product_tmpl_id": [50, "Pump"],
         "price": 75.0, "currency_id": [1, "USD"], "delay": 30, "min_qty": 50.0,
         "product_uom": [5, "Carton"]},
    ],
}  # fmt: skip


class SomeOdoo(Odoo):
    def __init__(self) -> None:
        super().__init__(httpx2.AsyncClient(), database="", login="", password="")

    async def company(self) -> tuple[int, str]:
        return 1, "USD"

    async def rows(self, model: str, domain: Sequence[Any], *fields: str) -> list[dict[str, Any]]:
        if model != "stock.move":
            return ROWS[model]
        moves = {
            "picking_id": [
                {"picking_id": [7, "WH/IN/1"], "product_id": [number, ""], "product_qty": 40.0,
                 "purchase_line_id": [21, "P1"]}
                for number in (5, 6, 9)
            ],
            # A delivery in two parts: one reserved, counted in cartons, one waiting.
            "sale_line_id": [
                {"sale_line_id": [3, ""], "product_id": [5, ""], "product_qty": q,
                 "product_uom_qty": q / 24, "quantity": r / 24}
                for q, r in ((48.0, 48.0), (20.0, 0.0))
            ],
            "raw_material_production_id": [
                {"raw_material_production_id": [11, ""], "product_id": [6, ""],
                 "product_qty": 7.5, "product_uom_qty": 7.5, "quantity": 7.5},
            ],
        }  # fmt: skip
        return moves[domain[0][0]]


async def test_the_export_says_what_odoo_says() -> None:
    file = await export(
        SomeOdoo(), NOW,
        known=known(assumed_supply=300, transfer_cost=4, transfer_days=2, cancellation_percent=10,
                    assumed_production=50),
    )  # fmt: skip

    things = {key: e["attributes"] for key, e in file.entities.items()}
    links = {(r["type"], r["from"]["key"], r["to"]["key"]): r["attributes"]
             for r in file.relations}  # fmt: skip
    assert things["SHIPMENT", "WH/IN/1"] == {
        "status": "planned",
        "planned_arrival": "2027-01-04T08:00:00Z",
        "expected_arrival": "2027-01-09T08:00:00Z",
        "purchase_value": {"amount": "3200.00", "currency": "USD"},
        "cancellation_fee": {"amount": "320.00", "currency": "USD"},
    }
    assert links["CARRIES", "WH/IN/1", "P9"] == {  # whole cartons of it can be called off
        "quantity": EACH.amount(40), "value": {"amount": "3200.00", "currency": "USD"},
        "sold_in": EACH.amount(24),
    }  # fmt: skip
    assert things["CUSTOMER_ORDER", "S1"]["promised_date"] == "2027-01-06T00:00:00Z"
    assert things["CUSTOMER_ORDER", "S0"]["delivered_at"] == "2026-12-22T10:00:00Z"
    assert ("PRODUCT", "HOUR") not in things  # nothing that can be moved or bought in pieces
    assert links["CARRIES", "WH/IN/1", "SAND"]["quantity"] == KG.amount(40)
    assert links["REQUIRES", "S1", "P9"]["quantity"] == EACH.amount(68)
    assert links["ALLOCATES", "S1:P9", "P9@WH"]["quantity"] == EACH.amount(48)
    # 100 there, 90 reserved, 48 of them for sales orders: 42 are not TRACER's to give away.
    assert links["LOT_OF", "P9@WH", "P9"]["quantity"] == EACH.amount(58)
    offer = links["SUPPLIES", "SUPPLIER-9", "P9"]
    assert offer["unit_price"] == {"amount": "80", "currency": "USD"}
    assert offer["sold_in"] == {"amount": "24", "unit": "EACH"}
    assert offer["minimum_order"] == EACH.amount(120)
    assert things["WAREHOUSE", "WH"]["transfer_days"] == 2


async def test_what_is_made_and_from_what() -> None:
    file = await export(SomeOdoo(), NOW, known=known(assumed_production=50))
    links = {(r["type"], r["from"]["key"], r["to"]["key"]): r["attributes"]
             for r in file.relations}  # fmt: skip
    assert file.entities["PRODUCTION_ORDER", "WH/MO/1"]["attributes"]["status"] == "planned"
    assert links["PRODUCES", "WH/MO/1", "P9"]["quantity"] == EACH.amount(6)  # 4 of 10 are ready
    assert links["REQUIRES", "WH/MO/1", "SAND"]["quantity"] == KG.amount(7.5)
    assert links["ALLOCATES", "WH/MO/1:SAND", "SAND@WH"]["quantity"] == KG.amount(7.5)
    recipe = links["MADE_FROM", "P9", "SAND"]
    assert recipe == {"quantity": {"amount": "5", "unit": "LB"}, "makes": EACH.amount(2)}
    assert file.entities["WORK_CENTER", "WORKCENTER-2"]["name"] == "Press"  # the narrow one
    assert ("OCCUPIES", "P9", "WORKCENTER-2") in links
    assert [to for kind, of, to in links if (kind, of) == ("OCCUPIES", "WH/MO/1")] == [
        "WORKCENTER-2"
    ]
    assert links["MADE_AT", "P9", "WH"] == {"days": 3, "available_quantity": EACH.amount(50)}


async def test_what_odoo_cannot_know_is_left_out_not_guessed() -> None:
    file = await export(SomeOdoo(), NOW, known=known())

    text = json.dumps(list(file.requests()))
    assert "available_quantity" not in text
    assert "transfer_cost" not in text
    assert "cancellation_fee" not in text


def test_a_reference_two_products_share_does_not_name_either() -> None:
    rows: list[dict[str, Any]] = [{"id": 1, "default_code": "A"}, {"id": 2, "default_code": "A"},
            {"id": 3, "default_code": False}, {"id": 4, "default_code": "B"}]  # fmt: skip
    assert product_keys(rows) == {1: "PRODUCT-1", 2: "PRODUCT-2", 3: "PRODUCT-3", 4: "B"}


def _client(monkeypatch: pytest.MonkeyPatch, answer: Any) -> TestClient:
    async def submit(*_: Any) -> str:
        if isinstance(answer, Exception):
            raise answer
        return str(answer)

    monkeypatch.setattr(Operations, "submit", submit)
    settings = OdooSettings(
        odoo_url="http://odoo.test", odoo_database="d", odoo_login="l",
        odoo_api_key=SecretStr("k"), connector_token=SecretStr(TOKEN),
    )  # fmt: skip
    return TestClient(create_connector(settings), raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ("WH/OUT/1", 200),
        (OdooError("not enough stock"), 422),  # it did not happen and will not
        (httpx2.ConnectError("down"), 503),  # it did not happen, try again
        (httpx2.ReadTimeout("silence"), 500),  # nobody knows
    ],
)
def test_tracer_hears_whether_it_happened(
    monkeypatch: pytest.MonkeyPatch, answer: Any, status: int
) -> None:
    client = _client(monkeypatch, answer)
    body = {"operation": "reserve_stock", "payload": {"order": "S1"}}
    headers = {"Idempotency-Key": "12345678"}

    assert client.post("/operations", json=body, headers=headers).status_code == 401
    headers["Authorization"] = f"Bearer {TOKEN}"
    assert client.post("/operations", json=body, headers=headers).status_code == status


async def test_things_are_sent_before_links_and_complete_lists_in_one_piece(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("tracer.entrypoints.connector.ROWS_PER_REQUEST", 2)
    sent: list[tuple[int, int, list[str]]] = []

    def tracer(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        ends = [c["type"] for c in body.get("complete", [])]
        sent.append((len(body["entities"]), len(body["relations"]), ends))
        return httpx2.Response(200, json={})

    file = Export("odoo", complete={"SHIPMENT": ("CARRIES",), "ALLOCATION": (), "PORT": ()})
    products = [file.entity("PRODUCT", str(i), "") for i in range(3)]
    shipment = file.entity("SHIPMENT", "S", "")
    file.relation("CARRIES", shipment, products[0], quantity=EACH.amount(1))
    for i in range(3):
        file.entity("PORT", str(i), "")  # more than fit in one request
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(tracer), base_url="http://tracer.test"
    ) as client:
        await send(client, file)

    assert sent == [
        (2, 0, []), (2, 0, []), (2, 0, []),  # products and ports
        (1, 0, []),
        (1, 1, ["SHIPMENT"]),
        (0, 0, ["ALLOCATION"]),  # there are none left: also worth saying
    ]  # fmt: skip
