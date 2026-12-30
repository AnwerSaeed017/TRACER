"""The parts of the Odoo connector that need no Odoo. tests/odoo tries the rest on a real one."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from tracer.entrypoints.odoo import app as connector
from tracer.entrypoints.odoo.client import Odoo, OdooError
from tracer.entrypoints.odoo.export import Known, each, export, product_keys
from tracer.entrypoints.odoo.operations import Operations

NOW = datetime(2027, 1, 1, tzinfo=UTC)
TOKEN = "connector-token-for-tests"

ROWS: dict[str, list[dict[str, Any]]] = {
    "stock.warehouse": [{"id": 1, "code": "WH", "name": "Main"}],
    "product.product": [
        {"id": 5, "default_code": "P9", "name": "Pump", "uom_id": [1, "Units"],
         "product_tmpl_id": [50, "Pump"]},
        {"id": 6, "default_code": "SAND", "name": "Sand", "uom_id": [2, "kg"],
         "product_tmpl_id": [60, "Sand"]},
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
         "price": 80.0, "currency_id": [1, "USD"], "delay": 30, "min_qty": 100.0},
        {"partner_id": [9, "Flow"], "product_id": False, "product_tmpl_id": [50, "Pump"],
         "price": 75.0, "currency_id": [1, "USD"], "delay": 30, "min_qty": 500.0},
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
        incoming = [
            {"picking_id": [7, "WH/IN/1"], "product_id": [number, ""], "product_qty": 40.0}
            for number in (5, 6)
        ]
        # A delivery in two parts: one reserved, one waiting for the receipt.
        outgoing = [
            {"sale_line_id": [3, ""], "product_id": [5, ""], "product_qty": q, "quantity": r}
            for q, r in ((30.0, 30.0), (20.0, 0.0))
        ]
        return incoming if domain[0][0] == "picking_id" else outgoing


async def test_the_export_says_what_odoo_says() -> None:
    file = await export(SomeOdoo(), NOW, known=Known(300, Decimal(4), 2))

    things = {(e["type"], e["key"]): e["attributes"] for e in file["entities"]}
    links = {(r["type"], r["from"]["key"], r["to"]["key"]): r["attributes"]
             for r in file["relations"]}  # fmt: skip
    assert things["SHIPMENT", "WH/IN/1"] == {
        "status": "planned",
        "planned_arrival": "2027-01-04T08:00:00Z",
        "expected_arrival": "2027-01-09T08:00:00Z",
    }
    assert things["CUSTOMER_ORDER", "S1"]["promised_date"] == "2027-01-06T00:00:00Z"
    assert things["CUSTOMER_ORDER", "S0"]["delivered_at"] == "2026-12-22T10:00:00Z"
    assert ("PRODUCT", "SAND") not in things  # kilograms: plans count pieces
    assert links["REQUIRES", "S1", "P9"]["quantity"] == each(50)
    assert links["ALLOCATES", "S1:P9", "P9@WH"]["quantity"] == each(30)
    # 100 there, 90 reserved, 30 of them for sales orders: 60 are not TRACER's to give away.
    assert links["LOT_OF", "P9@WH", "P9"]["quantity"] == each(40)
    offer = links["SUPPLIES", "SUPPLIER-9", "P9"]
    assert offer["unit_price"] == {"amount": "80", "currency": "USD"}
    assert offer["minimum_order"] == each(100)
    assert things["WAREHOUSE", "WH"]["transfer_days"] == 2


async def test_what_odoo_cannot_know_is_left_out_not_guessed() -> None:
    file = await export(SomeOdoo(), NOW, known=Known())

    text = json.dumps(file)
    assert "available_quantity" not in text
    assert "transfer_cost" not in text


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
    settings = connector.ConnectorSettings(
        odoo_url="http://odoo.test", odoo_database="d", odoo_login="l",
        odoo_api_key="k", connector_token=TOKEN,
    )  # fmt: skip
    return TestClient(connector.create_connector(settings), raise_server_exceptions=False)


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


async def test_things_are_sent_before_the_links_between_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connector, "ROWS_PER_FILE", 2)
    sent: list[tuple[int, int]] = []

    def tracer(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        sent.append((len(body["entities"]), len(body["relations"])))
        return httpx2.Response(200, json={})

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(tracer), base_url="http://tracer.test"
    ) as client:
        file = {"source_system": "odoo", "entities": [{}] * 3, "relations": [{}]}
        await connector._send(client, file)

    assert sent == [(2, 0), (1, 0), (0, 1)]
