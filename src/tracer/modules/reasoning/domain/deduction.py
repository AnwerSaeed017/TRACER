"""Deduction: what necessarily follows from the network, a disruption and a set of flows.

``net`` predicts who gets what if nobody intervenes: reservations are honoured, then free stock
at the order's own site and inbound shipments serve orders earliest due date first. Sorting plus
one pass over supplies: O((orders + supplies) log) per product.

``evaluate`` derives the consequences of *any* set of flows (lateness, penalties, cost) and every
rule they break. It never trusts where the flows came from: the optimiser's plan is accepted only
if this independent check finds no violation, and it is run again just before execution.
"""

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

from tracer.modules.reasoning.domain.network import (
    Disruption,
    Flow,
    Network,
    Order,
    SourceKind,
    arrival,
)
from tracer.shared.money import Money

ZERO: Final = Decimal(0)
DAY: Final = timedelta(days=1)


@dataclass(frozen=True, slots=True, kw_only=True)
class OrderOutcome:
    order_id: str
    label: str
    customer: str
    due_at: datetime
    complete_at: datetime | None  # None: part of it is never delivered
    late_days: int
    short: Mapping[str, Decimal]  # product -> quantity nobody supplies
    penalty: Money
    because: tuple[str, ...]  # the premises, in words


@dataclass(frozen=True, slots=True, kw_only=True)
class Outcome:
    orders: tuple[OrderOutcome, ...]
    spend: Money  # transfers, expedites and purchases
    violations: tuple[str, ...]  # "RULE: explanation"; empty when the flows are possible

    @property
    def penalty(self) -> Money:
        total = Money(ZERO, self.spend.currency)
        for order in self.orders:
            total = total + order.penalty
        return total

    @property
    def total_cost(self) -> Money:
        return self.spend + self.penalty

    @property
    def late_orders(self) -> tuple[OrderOutcome, ...]:
        return tuple(o for o in self.orders if o.late_days > 0)

    @property
    def late_days(self) -> int:
        return sum(o.late_days for o in self.orders)


def late_by(due: datetime, at: datetime) -> int:
    """Whole days late; any part of a day counts."""
    return max(0, math.ceil((at - due) / DAY))


def net(network: Network, disruption: Disruption) -> tuple[Flow, ...]:
    """Who gets what if nobody intervenes."""
    flows: list[Flow] = []
    left: dict[tuple[SourceKind, str, str], Decimal] = {}
    lots = {lot.id: lot for lot in network.lots if lot.id not in disruption.unusable_lots}
    for lot in lots.values():
        left[SourceKind.LOT, lot.id, lot.product_id] = lot.quantity
    for shipment in network.shipments:
        for product, quantity in shipment.carries.items():
            left[SourceKind.SHIPMENT, shipment.id, product] = quantity
    need = {(o.id, p): q for o in network.orders for p, q in o.needs.items()}

    def take(order_id: str, product: str, kind: SourceKind, source: str, most: Decimal) -> None:
        quantity = min(most, left.get((kind, source, product), ZERO), need[order_id, product])
        if quantity > ZERO:
            left[kind, source, product] -= quantity
            need[order_id, product] -= quantity
            flows.append(Flow(order_id, product, kind, source, quantity))

    orders = {o.id: o for o in network.orders}
    for reservation in network.reservations:
        reserved = lots.get(reservation.lot_id)
        if (
            reserved is not None
            and reservation.order_id in orders
            and reserved.product_id in orders[reservation.order_id].needs
        ):
            take(
                reservation.order_id,
                reserved.product_id,
                SourceKind.LOT,
                reserved.id,
                reservation.quantity,
            )
    for flow in network.promised:
        if flow.source is SourceKind.OFFER:  # bought earlier: it comes unless the supplier fails
            if flow.source_id in disruption.unavailable_suppliers:
                continue
            left[flow.source, flow.source_id, flow.product_id] = flow.quantity
        if (flow.order_id, flow.product_id) in need:
            take(flow.order_id, flow.product_id, flow.source, flow.source_id, flow.quantity)
    # What is reserved for an order outside this network must not be given away either.
    for reservation in network.reservations:
        lot_left = lots.get(reservation.lot_id)
        if lot_left is not None and reservation.order_id not in orders:
            left[SourceKind.LOT, lot_left.id, lot_left.product_id] -= reservation.quantity

    supplies: dict[str, list[tuple[datetime, SourceKind, str, str | None]]] = defaultdict(list)
    for lot in lots.values():
        supplies[lot.product_id].append((network.now, SourceKind.LOT, lot.id, lot.site_id))
    for shipment in network.shipments:
        at = arrival(network, disruption, shipment, expedited=False)
        for product in shipment.carries:
            supplies[product].append((at, SourceKind.SHIPMENT, shipment.id, shipment.site_id))
    for available in supplies.values():
        available.sort(key=lambda s: (s[0], s[1], s[2]))
    for order in sorted(network.orders, key=lambda o: (o.due_at, o.id)):
        for product in order.needs:
            for _, kind, source, site in supplies[product]:
                if need[order.id, product] == ZERO:
                    break
                if site is None or order.site_id is None or site == order.site_id:
                    take(order.id, product, kind, source, need[order.id, product])
    return tuple(flows)


def evaluate(
    network: Network,
    disruption: Disruption,
    flows: Iterable[Flow],
    expedited: frozenset[str] = frozenset(),
) -> Outcome:
    flows = tuple(flows)
    orders = {o.id: o for o in network.orders}
    lots = {lot.id: lot for lot in network.lots}
    sites = {s.id: s for s in network.sites}
    shipments = {s.id: s for s in network.shipments}
    offers = {(o.supplier_id, o.product_id): o for o in network.offers}
    labels = {lot.id: lot.label for lot in network.lots}
    labels |= {s.id: s.label for s in network.shipments}
    labels |= {o.supplier_id: o.label for o in network.offers}
    violations: list[str] = []

    def label(source_id: str) -> str:
        return labels.get(source_id, "a source that is no longer available")

    spend = Money(ZERO, network.currency)
    used: dict[tuple[SourceKind, str, str], Decimal] = defaultdict(lambda: ZERO)
    served: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    arrives: dict[str, list[tuple[datetime, str]]] = defaultdict(list)

    for shipment_id in sorted(expedited):
        shipment = shipments.get(shipment_id)
        if shipment is None or shipment.expedite_cost is None:
            violations.append(f"EXPEDITE_POSSIBLE: {label(shipment_id)} cannot be expedited")
        else:
            spend = spend + shipment.expedite_cost

    for flow in flows:
        order = orders.get(flow.order_id)
        if order is None or flow.product_id not in order.needs:
            violations.append(
                "DEMAND_EXISTS: "
                + (f"{order.label} does not need" if order else "an order no longer waits for")
                + " all the goods planned for it"
            )
            continue
        if flow.quantity <= ZERO:
            violations.append(f"POSITIVE_QUANTITY: {flow.quantity} for {order.label}")
            continue
        used[flow.source, flow.source_id, flow.product_id] += flow.quantity
        served[flow.order_id, flow.product_id] += flow.quantity
        if flow.source is SourceKind.LOT:
            lot = lots.get(flow.source_id)
            if lot is None or lot.product_id != flow.product_id:
                violations.append(
                    f"SOURCE_EXISTS: {label(flow.source_id)} cannot serve {order.label}"
                )
                continue
            if lot.id in disruption.unusable_lots:
                violations.append(f"QUALITY_HOLD: {lot.label} must not be used")
            at, why = network.now, f"{lot.label} is in stock"
            if order.site_id is not None and lot.site_id != order.site_id:
                site = sites[lot.site_id]
                if site.transfer_cost_per_unit is None:
                    violations.append(f"TRANSFER_POSSIBLE: stock cannot leave {site.label}")
                    continue
                spend = spend + site.transfer_cost_per_unit * flow.quantity
                at = network.now + timedelta(days=site.transfer_days)
                why = f"{lot.label} is transferred from {site.label} in {site.transfer_days} d"
        elif flow.source is SourceKind.SHIPMENT:
            shipment = shipments.get(flow.source_id)
            if shipment is None:
                violations.append(
                    f"SOURCE_EXISTS: {label(flow.source_id)} cannot serve {order.label}"
                )
                continue
            if (
                order.site_id is not None
                and shipment.site_id is not None
                and shipment.site_id != order.site_id
            ):
                violations.append(f"DESTINATION: {shipment.label} does not go to {order.label}")
            at = arrival(network, disruption, shipment, expedited=shipment.id in expedited)
            why = f"{shipment.label} arrives {at:%d %b}"
        else:
            offer = offers.get((flow.source_id, flow.product_id))
            if offer is None or offer.supplier_id in disruption.unavailable_suppliers:
                violations.append(f"SOURCE_EXISTS: {label(flow.source_id)} cannot supply this now")
                continue
            spend = spend + offer.unit_price * flow.quantity
            at = network.now + timedelta(days=offer.lead_time_days)
            why = f"{offer.label} delivers in {offer.lead_time_days} d"
        arrives[flow.order_id].append((at, why))

    capacity = capacities(network)
    for (kind, source, product), quantity in used.items():
        if quantity > capacity.get((kind, source, product), ZERO):
            violations.append(
                f"CONSERVATION: {quantity} taken from {label(source)}, "
                f"which has {capacity.get((kind, source, product), ZERO)}"
            )
    for offer in network.offers:
        bought = used.get((SourceKind.OFFER, offer.supplier_id, offer.product_id), ZERO)
        if ZERO < bought < offer.minimum_order:
            violations.append(
                f"MINIMUM_ORDER: {offer.label} sells at least {offer.minimum_order}, not {bought}"
            )
    for (order_id, product), quantity in served.items():
        if quantity > orders[order_id].needs[product]:
            violations.append(f"NO_OVER_DELIVERY: {orders[order_id].label} gets too much")

    return Outcome(
        orders=tuple(
            _order_outcome(network, o, served, arrives[o.id])
            for o in sorted(network.orders, key=lambda o: (o.due_at, o.label))
        ),
        spend=spend,
        violations=tuple(dict.fromkeys(violations)),
    )


def capacities(network: Network) -> dict[tuple[SourceKind, str, str], Decimal]:
    """How much each source has to give, per product."""
    lots = {lot.id: lot for lot in network.lots}
    capacity = {(SourceKind.LOT, i, lot.product_id): lot.quantity for i, lot in lots.items()}
    known = {o.id for o in network.orders}
    for r in network.reservations:  # promised to orders outside this network: not ours to give
        if r.order_id not in known and r.lot_id in lots:
            capacity[SourceKind.LOT, r.lot_id, lots[r.lot_id].product_id] -= r.quantity
    for s in network.shipments:
        capacity |= {(SourceKind.SHIPMENT, s.id, p): q for p, q in s.carries.items()}
    capacity |= {
        (SourceKind.OFFER, o.supplier_id, o.product_id): o.available for o in network.offers
    }
    return capacity


def _order_outcome(
    network: Network,
    order: Order,
    served: Mapping[tuple[str, str], Decimal],
    arrives: list[tuple[datetime, str]],
) -> OrderOutcome:
    short = {
        product: quantity - served.get((order.id, product), ZERO)
        for product, quantity in order.needs.items()
        if served.get((order.id, product), ZERO) < quantity
    }
    complete = None if short else max((at for at, _ in arrives), default=network.now)
    late = network.horizon_days if complete is None else late_by(order.due_at, complete)
    because = [why for _, why in sorted(arrives, key=lambda a: a[0], reverse=True)]
    because += [f"no supply for {q} of {network.products[p]}" for p, q in short.items()]
    return OrderOutcome(
        order_id=order.id,
        label=order.label,
        customer=order.customer,
        due_at=order.due_at,
        complete_at=complete,
        late_days=late,
        short=short,
        penalty=order.penalty_per_day * Decimal(late),
        because=tuple(dict.fromkeys(because)),
    )
