"""Small supply networks for reasoning tests. Quantities and prices are chosen to be checkable
by hand; the module of each test says what the right answer is and why."""

from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from typing import Any

from tests.support import T0
from tracer.modules.reasoning.domain.network import (
    InboundShipment,
    Lot,
    Network,
    Offer,
    Order,
    Production,
    Site,
    WorkCenter,
)
from tracer.shared.money import Money

PUMP = "pump"


def usd(amount: int | str) -> Money:
    return Money.of(amount, "USD")


def day(days: float) -> Any:
    return T0 + timedelta(days=days)


def order(name: str, need: int | Mapping[str, int], due: float, penalty: int = 100) -> Order:
    needs = need if isinstance(need, Mapping) else {PUMP: need}
    return Order(
        id=name,
        label=name,
        customer=f"customer of {name}",
        site_id="north",
        due_at=day(due),
        needs={p: Decimal(q) for p, q in needs.items()},
        penalty_per_day=usd(penalty),
    )


def shipment(name: str, quantity: int, arrives: float, **options: Any) -> InboundShipment:
    product = options.pop("product", PUMP)
    values = {"site_id": "north", "carries": {product: Decimal(quantity)}} | options
    return InboundShipment(id=name, label=name, arrives_at=day(arrives), **values)


def lot(name: str, quantity: int, site: str = "north", product: str = PUMP) -> Lot:
    return Lot(id=name, label=name, product_id=product, site_id=site, quantity=Decimal(quantity))


def offer(
    supplier: str,
    price: int,
    days: int,
    available: int = 1000,
    minimum: int = 0,
    pack: int | None = None,
    product: str = PUMP,
) -> Offer:
    return Offer(
        supplier_id=supplier,
        label=supplier,
        product_id=product,
        unit_price=usd(price),
        lead_time_days=days,
        available=Decimal(available),
        minimum_order=Decimal(minimum),
        pack=None if pack is None else Decimal(pack),
    )


def production(
    name: str, product: str, quantity: int, needs: Mapping[str, int], **options: Any
) -> Production:
    """``needs`` for the whole quantity; starts on ``starts`` and takes ``days``."""
    starts, days = options.pop("starts", 0), options.pop("days", 1)
    return Production(
        id=name,
        label=name,
        product_id=product,
        site_id=options.pop("site_id", "north"),
        quantity=Decimal(quantity),
        needs={p: Decimal(q) for p, q in needs.items()},
        starts_at=day(starts),
        takes=timedelta(days=days),
        **options,
    )


def network(**parts: Any) -> Network:
    values: dict[str, Any] = {
        "now": T0,
        "currency": "USD",
        "products": {PUMP: "Pump", "valve": "Valve", "set": "Pump set", "motor": "Motor"},
        "units": {PUMP: "EACH", "valve": "EACH", "set": "EACH", "motor": "EACH"},
        "work_centers": (WorkCenter(id="line", label="Line"),),
        "sites": (
            Site(id="north", label="North"),
            Site(id="south", label="South", transfer_cost_per_unit=usd(2), transfer_days=1),
        ),
    }
    return Network(**(values | parts))
