"""The slice of the supply network one disruption can touch, as plain facts.

A ``Network`` is a snapshot: what we hold, what is on its way, what customers need and by when,
what else could be bought. It is built from the knowledge graph elsewhere; here it is only data.
Everything is in one currency and, per product, one unit (the builder converts or refuses).

What is made here is a ``Production``: it uses up products like an order and delivers one like a
shipment, and it is ready only when its last component has arrived. That is all it takes for a
late component to reach the customer waiting for the finished product, through any number of steps.

``Disruption`` is kept apart from the network on purpose: the same network with another
disruption (none, or a longer one) *is* the counterfactual question.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from enum import StrEnum
from graphlib import CycleError, TopologicalSorter
from typing import Final

from tracer.shared.errors import InvalidValueError
from tracer.shared.guards import require_utc
from tracer.shared.money import Money

CENT: Final = Decimal("0.01")


@dataclass(frozen=True, slots=True, kw_only=True)
class Site:
    id: str
    label: str
    # Moving one unit from here to any other site.
    transfer_cost_per_unit: Money | None = None  # None: stock here cannot be moved
    transfer_days: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class Lot:
    id: str
    label: str
    product_id: str
    site_id: str
    quantity: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class Reservation:
    """Part of a lot already promised to an order."""

    lot_id: str
    order_id: str
    quantity: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class InboundShipment:
    id: str
    label: str
    site_id: str | None
    arrives_at: datetime  # before counting the disruption
    carries: Mapping[str, Decimal]  # product -> quantity
    expedite_cost: Money | None = None  # None: cannot be expedited
    expedite_days_saved: int = 0
    # Cancelling: the supplier charges the fee once, however much is cancelled, and what is
    # cancelled need not be paid. If each product's price is known, any part of it can be
    # cancelled; if only the ``value`` of everything is, all or nothing.
    cancel_fee: Money | None = None  # None: cannot be cancelled, or nobody knows what it costs
    value: Money | None = None
    line_values: Mapping[str, Money] = field(default_factory=dict)  # product -> of all of it
    packs: Mapping[str, Decimal] = field(default_factory=dict)  # bought in multiples of this

    @property
    def in_parts(self) -> bool:
        return self.carries.keys() <= self.line_values.keys()

    @property
    def can_be_cancelled(self) -> bool:
        return self.cancel_fee is not None and (self.in_parts or self.value is not None)

    def can_lose(self, product: str, quantity: Decimal) -> bool:
        there = self.carries.get(product, Decimal(0))
        if quantity == there > 0:
            return True
        return self.in_parts and 0 < quantity < there and not quantity % self.packs.get(product, 1)

    def worth(self, product: str, quantity: Decimal) -> Money:
        """Of a part of a line; to the cent, and never said to be more than it is."""
        whole = self.line_values[product]
        if quantity == self.carries[product]:
            return whole
        part = whole.amount * quantity / self.carries[product]
        return Money(part.quantize(CENT, ROUND_FLOOR), whole.currency)


@dataclass(frozen=True, slots=True, kw_only=True)
class Order:
    id: str
    label: str
    customer: str
    site_id: str | None
    due_at: datetime
    needs: Mapping[str, Decimal]  # product -> quantity
    penalty_per_day: Money


@dataclass(frozen=True, slots=True, kw_only=True)
class Offer:
    """A supplier that could deliver more of a product."""

    supplier_id: str
    label: str
    product_id: str
    unit_price: Money  # of one pack, if it is sold in packs
    lead_time_days: int
    available: Decimal
    minimum_order: Decimal = Decimal(0)
    pack: Decimal | None = None  # sold only in multiples of this quantity

    def order_size(self, wanted: Decimal) -> Decimal:
        """What must be bought to get ``wanted``: the rest goes into stock."""
        size = max(wanted, self.minimum_order)
        if self.pack is not None:
            size = (size / self.pack).to_integral_value(ROUND_CEILING) * self.pack
        return size

    def cost(self, size: Decimal) -> Money:
        return self.unit_price * (size if self.pack is None else size / self.pack)


@dataclass(frozen=True, slots=True, kw_only=True)
class Production:
    """Something made here from other products."""

    id: str
    label: str
    product_id: str
    site_id: str | None  # takes its components there and puts the product there
    quantity: Decimal  # at most
    needs: Mapping[str, Decimal]  # component -> what ``batch`` of the product takes
    starts_at: datetime  # not before
    takes: timedelta  # from the last component to the finished product
    planned: bool = True  # False: nobody ordered it yet, it is one of the things one could do
    cost_per_unit: Money | None = None  # of making it, without the components
    recipe_for: Decimal | None = None  # None: the needs are those of the whole ``quantity``
    uses: str | None = None  # the work center it occupies meanwhile; None: always free, or unknown

    @property
    def batch(self) -> Decimal:
        return self.recipe_for or self.quantity

    def most_of(self, component: str) -> Decimal:
        """More of it than this is never used."""
        need = self.needs[component]
        if self.recipe_for is None:
            return need
        return (need * self.quantity / self.recipe_for).to_integral_value(ROUND_CEILING)

    def possible_from(self, component: str, quantity: Decimal) -> Decimal:
        """How much can be made if there is this much of one component."""
        return self.batch * quantity / self.needs[component]


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkCenter:
    """A machine or a line, with the people who work there."""

    id: str
    label: str
    lanes: int = 1  # productions it works on at the same time


@dataclass(frozen=True, slots=True)
class Booking:
    """Time a work center spends on something that is not part of this network."""

    work_center_id: str
    begins: datetime
    ends: datetime


@dataclass(frozen=True, slots=True, order=True)
class Cut:
    """What is cancelled of a purchase that is on its way."""

    shipment_id: str
    product_id: str
    quantity: Decimal


@dataclass(frozen=True, slots=True, order=True)
class Move:
    """A planned production begins later than planned, so that another one can go first."""

    production_id: str
    starts_at: datetime


type Consumer = Order | Production


@dataclass(frozen=True, slots=True, kw_only=True)
class Network:
    now: datetime
    currency: str
    products: Mapping[str, str]  # product -> label
    units: Mapping[str, str]  # product -> unit code
    sites: tuple[Site, ...] = ()
    lots: tuple[Lot, ...] = ()
    reservations: tuple[Reservation, ...] = ()
    shipments: tuple[InboundShipment, ...] = ()
    orders: tuple[Order, ...] = ()
    offers: tuple[Offer, ...] = ()
    productions: tuple[Production, ...] = ()
    work_centers: tuple[WorkCenter, ...] = ()
    bookings: tuple[Booking, ...] = ()
    promised: tuple["Flow", ...] = ()  # goods still to come that an earlier plan gave to an order
    horizon_days: int = 60  # "never delivered" counts as this many days late

    def __post_init__(self) -> None:
        object.__setattr__(self, "now", require_utc(self.now, "now"))
        amounts = [
            *(o.penalty_per_day for o in self.orders),
            *(o.unit_price for o in self.offers),
            *(s.expedite_cost for s in self.shipments if s.expedite_cost),
            *(s.transfer_cost_per_unit for s in self.sites if s.transfer_cost_per_unit),
            *(
                m
                for s in self.shipments
                for m in (s.cancel_fee, s.value, *s.line_values.values())
                if m
            ),
            *(p.cost_per_unit for p in self.productions if p.cost_per_unit),
        ]
        if any(a.currency != self.currency for a in amounts):
            raise InvalidValueError(f"every amount in a network must be in {self.currency}")
        if self.productions:
            making_order(self.productions)  # refuses a product that is made out of itself

    @property
    def consumers(self) -> dict[str, Consumer]:
        """Whatever goods can be given to."""
        return {o.id: o for o in self.orders} | {p.id: p for p in self.productions}


@dataclass(frozen=True, slots=True)
class Disruption:
    """What went wrong, as changes to the network."""

    delay_days: Mapping[str, int] = field(default_factory=dict)  # shipment -> days
    unusable_lots: frozenset[str] = frozenset()  # quality hold
    unavailable_suppliers: frozenset[str] = frozenset()
    purchase_delay_days: int = 0  # what is bought now comes later than its supplier says

    def later(self, days: int, purchase_days: int = 0) -> "Disruption":
        """The same disruption, lasting ``days`` longer, with new purchases late as well."""
        return Disruption(
            {shipment: max(0, d + days) for shipment, d in self.delay_days.items()},
            self.unusable_lots,
            self.unavailable_suppliers,
            self.purchase_delay_days + purchase_days,
        )


NO_DISRUPTION = Disruption()


class SourceKind(StrEnum):
    LOT = "lot"
    SHIPMENT = "shipment"
    OFFER = "offer"
    PRODUCTION = "production"


@dataclass(frozen=True, slots=True, order=True)
class Flow:
    """``quantity`` of a product for an order or a production, out of one source."""

    order_id: str
    product_id: str
    source: SourceKind
    source_id: str  # lot, shipment, supplier or production
    quantity: Decimal


def arrival(
    network: Network, disruption: Disruption, shipment: InboundShipment, *, expedited: bool
) -> datetime:
    """Expediting cannot deliver earlier than now, nor earlier than planned."""
    delayed = shipment.arrives_at + timedelta(days=disruption.delay_days.get(shipment.id, 0))
    if expedited:
        delayed = max(shipment.arrives_at, delayed - timedelta(days=shipment.expedite_days_saved))
    return max(network.now, delayed)


def making_order(productions: Iterable[Production]) -> list[Production]:
    """Components before what is made from them."""
    of_product: dict[str, list[Production]] = {}
    for p in productions:
        of_product.setdefault(p.product_id, []).append(p)
    made_from = {
        product: {c for p in makers for c in p.needs if c in of_product}
        for product, makers in of_product.items()
    }
    try:
        order = list(TopologicalSorter(made_from).static_order())
    except CycleError as error:
        raise InvalidValueError(f"products are made out of each other: {error.args[1]}") from None
    return [p for product in order for p in of_product[product]]
