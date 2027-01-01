"""Deduction: what necessarily follows from the network, a disruption and a set of flows.

``net`` predicts who gets what if nobody intervenes: reservations are honoured, then free stock
at the site that needs it and inbound shipments serve whoever needs them first. Products that are
made here come after their components, so a late component makes the product late, and that the
order. A production that is late also has to wait until its machine is free. Sorting, then every
supply is passed once per site: O(n log n) for a product with n orders and supplies, and for the
whole network.

``evaluate`` derives the consequences of *any* set of flows (lateness, penalties, cost) and every
rule they break. It never trusts where the flows came from: the optimiser's plan is accepted only
if this independent check finds no violation, and it is run again just before execution.
"""

import math
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from heapq import heappop, heappush
from typing import Final

from tracer.modules.reasoning.domain.machines import Machines, moved
from tracer.modules.reasoning.domain.network import (
    Consumer,
    Cut,
    Disruption,
    Flow,
    Move,
    Network,
    Order,
    Production,
    SourceKind,
    arrival,
    making_order,
)
from tracer.shared.money import Money
from tracer.shared.quantity import UNITS

ZERO: Final = Decimal(0)
DAY: Final = timedelta(days=1)
_FINE: Final = Decimal("0.000001")  # of a kilogram, litre or metre

type Arrivals = dict[str, list[tuple[datetime, str]]]  # consumer -> when and why it gets goods
type Purchases = dict[tuple[str, str, str | None], Decimal]  # supplier, product, site -> wanted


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
class ProductionOutcome:
    production_id: str
    label: str
    product_id: str
    quantity: Decimal  # that somebody gets; the rest of a planned one is for stock
    ready_at: datetime
    because: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Outcome:
    orders: tuple[OrderOutcome, ...]
    spend: Money  # transfers, expedites, purchases, production and cancellation fees
    saved: Money  # what cancelled purchases need not cost
    violations: tuple[str, ...]  # "RULE: explanation"; empty when the flows are possible
    productions: tuple[ProductionOutcome, ...] = ()

    @property
    def penalty(self) -> Money:
        total = Money(ZERO, self.spend.currency)
        for order in self.orders:
            total = total + order.penalty
        return total

    @property
    def total_cost(self) -> Money:
        return self.spend + self.penalty - self.saved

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
    planned = [p for p in making_order(network.productions) if p.planned]
    consumers: dict[str, tuple[datetime, Consumer]] = {o.id: (o.due_at, o) for o in network.orders}
    consumers |= {p.id: (p.starts_at, p) for p in planned}
    need = {(i, p): q for i, (_, c) in consumers.items() for p, q in c.needs.items()}
    got: dict[str, list[datetime]] = defaultdict(list)  # production -> when its components come
    from_production: dict[str, list[Flow]] = defaultdict(list)  # promised, by product

    def take(
        to: str, product: str, kind: SourceKind, source: str, most: Decimal, at: datetime
    ) -> None:
        quantity = min(most, left.get((kind, source, product), ZERO), need[to, product])
        if quantity > ZERO:
            left[kind, source, product] -= quantity
            need[to, product] -= quantity
            got[to].append(at)
            flows.append(Flow(to, product, kind, source, quantity))

    for reservation in network.reservations:
        lot_id, to = reservation.lot_id, reservation.order_id
        if lot_id in lots and (to, lots[lot_id].product_id) in need:
            take(
                to,
                lots[lot_id].product_id,
                SourceKind.LOT,
                lot_id,
                reservation.quantity,
                network.now,
            )
    ready = {
        s.id: arrival(network, disruption, s, expedited=False) for s in network.shipments
    }  # and below: every production
    for flow in network.promised:
        if flow.source is SourceKind.PRODUCTION:
            from_production[flow.product_id].append(flow)
            continue  # once it is known how much of it there will be
        if flow.source is SourceKind.OFFER:  # bought earlier: it comes unless the supplier fails
            if flow.source_id in disruption.unavailable_suppliers:
                continue
            left[flow.source, flow.source_id, flow.product_id] = flow.quantity
        if (flow.order_id, flow.product_id) in need:
            at = ready.get(flow.source_id, network.now)
            take(flow.order_id, flow.product_id, flow.source, flow.source_id, flow.quantity, at)
    # What is reserved for an order outside this network must not be given away either.
    for reservation in network.reservations:
        outside = lots.get(reservation.lot_id)
        if outside is not None and reservation.order_id not in consumers:
            left[SourceKind.LOT, outside.id, outside.product_id] -= reservation.quantity

    supplies: dict[str, list[tuple[datetime, SourceKind, str, str | None]]] = defaultdict(list)
    for lot in lots.values():
        supplies[lot.product_id].append((network.now, SourceKind.LOT, lot.id, lot.site_id))
    for shipment in network.shipments:
        for product in shipment.carries:
            supplies[product].append(
                (ready[shipment.id], SourceKind.SHIPMENT, shipment.id, shipment.site_id)
            )
    waiting: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
    for i, (when, consumer) in consumers.items():
        for product in consumer.needs:
            waiting[product].append((when, i))
    makers: dict[str, list[Production]] = defaultdict(list)
    for production in planned:
        makers[production.product_id].append(production)

    def give_out(product: str) -> None:
        """Once it is known when all of it will be there."""
        for m in makers.get(product, ()):
            left[SourceKind.PRODUCTION, m.id, product] = _makeable(network, m, need)
            supplies[product].append((ready[m.id], SourceKind.PRODUCTION, m.id, m.site_id))
        for flow in from_production[product]:
            if flow.source_id in ready and (flow.order_id, product) in need:
                at = ready[flow.source_id]
                take(flow.order_id, product, flow.source, flow.source_id, flow.quantity, at)
        available = sorted(supplies[product], key=lambda s: (s[0], s[1], s[2]))
        reaching: dict[str | None, deque[tuple[datetime, SourceKind, str]]] = {}
        for _, i in sorted(waiting[product]):
            site = consumers[i][1].site_id
            if site not in reaching:
                reaching[site] = deque(
                    s[:3] for s in available if site is None or s[3] in (None, site)
                )
            queue = reaching[site]
            while queue and need[i, product] > ZERO:
                at, kind, source = queue[0]
                take(i, product, kind, source, need[i, product], at)
                if left[kind, source, product] <= ZERO:
                    queue.popleft()  # empty for everybody after this one too

    for product in waiting:
        if product not in makers:
            give_out(product)
    # Components first; and of all that have theirs, whoever has them first gets its machine first.
    machines, unmade = Machines(network), {p: len(ms) for p, ms in makers.items()}
    missing = {m.id: sum(c in makers for c in m.needs) for m in planned}
    users: dict[str, list[Production]] = defaultdict(list)
    for m in planned:
        for component in m.needs:
            users[component].append(m)
    can_start: list[tuple[datetime, datetime, str, Production]] = []

    def queue_up(m: Production) -> None:
        heappush(can_start, (max([m.starts_at, network.now, *got[m.id]]), m.starts_at, m.id, m))

    for m in planned:
        if not missing[m.id]:
            queue_up(m)
    while can_start:
        *_, m = heappop(can_start)
        ready[m.id] = machines.place(m, got[m.id]).ready
        unmade[m.product_id] -= 1
        if not unmade[m.product_id]:
            give_out(m.product_id)
            for user in users[m.product_id]:
                missing[user.id] -= 1
                if not missing[user.id]:
                    queue_up(user)
    return tuple(flows)


def _makeable(
    network: Network, m: Production, missing: Mapping[tuple[str, str], Decimal]
) -> Decimal:
    """What the components a production got are enough for."""
    enough_for = (m.possible_from(c, q - missing[m.id, c]) for c, q in m.needs.items())
    most = min([m.quantity, *enough_for])
    unit = UNITS.get(network.units.get(m.product_id, ""))
    return most.quantize(
        _FINE if unit is not None and not unit.integral else Decimal(1), ROUND_FLOOR
    )


def evaluate(
    network: Network,
    disruption: Disruption,
    flows: Iterable[Flow],
    expedited: frozenset[str] = frozenset(),
    cancelled: frozenset[Cut] = frozenset(),
    moves: frozenset[Move] = frozenset(),
) -> Outcome:
    flows = tuple(flows)
    network, violations = moved(network, moves)
    consumers = network.consumers
    lots = {lot.id: lot for lot in network.lots}
    sites = {s.id: s for s in network.sites}
    shipments = {s.id: s for s in network.shipments}
    offers = {(o.supplier_id, o.product_id): o for o in network.offers}
    productions = {p.id: p for p in network.productions}
    labels = {lot.id: lot.label for lot in network.lots}
    labels |= {s.id: s.label for s in network.shipments}
    labels |= {o.supplier_id: o.label for o in network.offers}
    labels |= {p.id: p.label for p in network.productions}
    products = network.products

    def label(source_id: str) -> str:
        return labels.get(source_id, "a source that is no longer available")

    spend = saved = Money(ZERO, network.currency)
    used: dict[tuple[SourceKind, str, str], Decimal] = defaultdict(lambda: ZERO)
    served: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    arrives: Arrivals = defaultdict(list)
    wanted: Purchases = defaultdict(lambda: ZERO)

    for shipment_id in sorted(expedited):
        shipment = shipments.get(shipment_id)
        if shipment is None or shipment.expedite_cost is None:
            violations.append(f"EXPEDITE_POSSIBLE: {label(shipment_id)} cannot be expedited")
        else:
            spend = spend + shipment.expedite_cost

    for flow in flows:
        order = consumers.get(flow.order_id)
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
        if (
            isinstance(order, Production)
            and not order.planned
            and flow.source not in (SourceKind.LOT, SourceKind.OFFER)
        ):
            violations.append(f"NEW_PRODUCTION: {order.label} can use stock and purchases only")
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
        elif flow.source is SourceKind.OFFER:
            offer = offers.get((flow.source_id, flow.product_id))
            if offer is None or offer.supplier_id in disruption.unavailable_suppliers:
                violations.append(f"SOURCE_EXISTS: {label(flow.source_id)} cannot supply this now")
                continue
            wanted[offer.supplier_id, offer.product_id, order.site_id] += flow.quantity
            late = disruption.purchase_delay_days
            at = network.now + timedelta(days=offer.lead_time_days + late)
            why = f"{offer.label} delivers in {offer.lead_time_days} d"
            why += f" and is {late} d late" if late else ""
        else:
            source = (
                shipments.get(flow.source_id)
                if flow.source is SourceKind.SHIPMENT
                else productions.get(flow.source_id)
            )
            if source is None or (
                isinstance(source, Production) and source.product_id != flow.product_id
            ):
                violations.append(
                    f"SOURCE_EXISTS: {label(flow.source_id)} cannot serve {order.label}"
                )
                continue
            if None not in (order.site_id, source.site_id) and source.site_id != order.site_id:
                violations.append(f"DESTINATION: {source.label} does not go to {order.label}")
            if isinstance(source, Production):
                continue  # when it is ready is known only after its components: below
            at = arrival(network, disruption, source, expedited=source.id in expedited)
            why = f"{source.label} arrives {at:%d %b}"
        arrives[flow.order_id].append((at, why))

    bought: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    for (supplier, product, _), quantity in wanted.items():  # one purchase per place it goes to
        offer = offers[supplier, product]
        size = offer.order_size(quantity)
        bought[supplier, product] += size
        spend = spend + offer.cost(size)
    for (supplier, product), quantity in bought.items():
        if quantity > offers[supplier, product].available:
            violations.append(
                f"SUPPLY: {label(supplier)} can deliver {offers[supplier, product].available}, "
                f"{quantity} would have to be bought"
            )

    replaced: dict[str, Decimal] = defaultdict(lambda: ZERO)
    cuts: dict[str, dict[str, Decimal]] = defaultdict(dict)
    for cut in sorted(cancelled):
        cuts[cut.shipment_id][cut.product_id] = cut.quantity
    for shipment_id, lost in cuts.items():
        shipment = shipments.get(shipment_id)
        if shipment is None or shipment.cancel_fee is None or not shipment.can_be_cancelled:
            violations.append(f"CANCEL_POSSIBLE: {label(shipment_id)} cannot be cancelled")
            continue
        wrong = [f"{q} of {products.get(p, p)}" for p, q in lost.items()
                 if not shipment.can_lose(p, q)]  # fmt: skip
        if not shipment.in_parts:
            wrong += [f"{products[p]} alone" for p in shipment.carries if p not in lost]
        if wrong:
            violations.append(
                f"CANCEL_POSSIBLE: {', '.join(wrong)} cannot be cancelled of {shipment.label}"
            )
            continue
        spend = spend + shipment.cancel_fee
        if shipment.in_parts:
            for product, quantity in lost.items():
                saved = saved + shipment.worth(product, quantity)
        elif shipment.value is not None:
            saved = saved + shipment.value
        for product, quantity in lost.items():
            replaced[product] += quantity
            counted_on = used[SourceKind.SHIPMENT, shipment_id, product]
            if counted_on > shipment.carries[product] - quantity:
                violations.append(
                    f"CANCELLED: {counted_on} of {products[product]} are counted on, "
                    f"but {quantity} of {shipment.label} would be cancelled"
                )
    instead: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for (_, product), quantity in bought.items():  # also what goes into stock: it did before
        instead[product] += quantity
    for product, quantity in replaced.items():
        # Goods nobody ordered yet have a purpose too: a plan replaces a purchase, never drops it.
        if instead[product] < quantity:
            violations.append(
                f"REPLACED: {quantity} of {network.products[product]} would be cancelled, "
                f"only {instead[product]} bought instead"
            )

    capacity = capacities(network)
    for (kind, source_id, product), quantity in used.items():
        if kind is not SourceKind.OFFER and quantity > capacity.get(
            (kind, source_id, product), ZERO
        ):
            violations.append(
                f"CONSERVATION: {quantity} taken from {label(source_id)}, "
                f"which has {capacity.get((kind, source_id, product), ZERO)}"
            )
    for (order_id, product), quantity in served.items():
        to = consumers[order_id]
        if quantity > (to.most_of(product) if isinstance(to, Production) else to.needs[product]):
            violations.append(f"NO_OVER_DELIVERY: {to.label} gets too much")

    made = []
    given: dict[str, dict[str, None]] = defaultdict(dict)
    for flow in flows:
        if flow.source is SourceKind.PRODUCTION and flow.order_id in consumers:
            given[flow.source_id][flow.order_id] = None
    running = {
        m.id: m
        for m in network.productions
        if used[SourceKind.PRODUCTION, m.id, m.product_id] or (m.planned and m.uses)
    }
    slots = _scheduled(network, running, arrives, given)
    for m in making_order(running.values()):
        quantity = used[SourceKind.PRODUCTION, m.id, m.product_id]
        if quantity == ZERO:
            continue  # for stock; it only keeps its machine busy
        for component, need in m.needs.items():
            if served[m.id, component] * m.batch < need * quantity:
                violations.append(
                    f"COMPONENTS: {m.label} does not get enough "
                    f"{network.products[component]} for {quantity}"
                )
        if m.cost_per_unit is not None:
            spend = spend + m.cost_per_unit * quantity
        slot = slots[m.id]
        made.append(
            ProductionOutcome(
                production_id=m.id,
                label=m.label,
                product_id=m.product_id,
                quantity=quantity,
                ready_at=slot.ready,
                because=tuple(dict.fromkeys([*slot.because, *_reasons(arrives[m.id])])),
            )
        )

    return Outcome(
        orders=tuple(
            _order_outcome(network, o, served, arrives[o.id])
            for o in sorted(network.orders, key=lambda o: (o.due_at, o.label))
        ),
        spend=spend,
        saved=saved,
        violations=tuple(dict.fromkeys(violations)),
        productions=tuple(made),
    )


@dataclass(frozen=True, slots=True)
class _Scheduled:
    ready: datetime
    because: tuple[str, ...]


def _scheduled(
    network: Network,
    running: Mapping[str, Production],
    arrives: Arrivals,
    given: Mapping[str, Iterable[str]],
) -> dict[str, _Scheduled]:
    """When each production is ready, and tells whoever gets something of it: ``arrives``."""
    machines, slots = Machines(network), dict[str, _Scheduled]()
    waits = dict.fromkeys(running, 0)
    for source in running:
        for to in given.get(source, ()):
            if to in waits:
                waits[to] += 1
    queue: list[tuple[datetime, datetime, str]] = []

    def queue_up(m: Production) -> None:
        last = max((at for at, _ in arrives[m.id]), default=network.now)
        heappush(queue, (max(m.starts_at, network.now, last), m.starts_at, m.id))

    for i, m in running.items():
        if not waits[i]:
            queue_up(m)
    while queue:
        m = running[heappop(queue)[2]]
        slot = machines.place(m, (at for at, _ in arrives[m.id]))
        last, why = max(arrives[m.id], default=(network.now, ""))
        text = f"{m.label} is ready {slot.ready:%d %b}"
        reasons = []
        if slot.waits_for is not None:
            reasons.append(f"{slot.waits_for} is busy until {slot.begins:%d %b}")
        if last > max(m.starts_at, network.now):
            reasons.append(why)
        if reasons:
            text += f", because {' and '.join(reasons)}"
        slots[m.id] = _Scheduled(slot.ready, tuple(reasons[:1] if slot.waits_for else ()))
        for to in given.get(m.id, ()):
            arrives[to].append((slot.ready, text))
            if to in waits:
                waits[to] -= 1
                if not waits[to]:
                    queue_up(running[to])
    return slots


def capacities(network: Network) -> dict[tuple[SourceKind, str, str], Decimal]:
    """How much each source has to give, per product."""
    lots = {lot.id: lot for lot in network.lots}
    capacity = {(SourceKind.LOT, i, lot.product_id): lot.quantity for i, lot in lots.items()}
    known = network.consumers
    for r in network.reservations:  # promised to orders outside this network: not ours to give
        if r.order_id not in known and r.lot_id in lots:
            capacity[SourceKind.LOT, r.lot_id, lots[r.lot_id].product_id] -= r.quantity
    for s in network.shipments:
        capacity |= {(SourceKind.SHIPMENT, s.id, p): q for p, q in s.carries.items()}
    capacity |= {
        (SourceKind.OFFER, o.supplier_id, o.product_id): o.available for o in network.offers
    }
    capacity |= {
        (SourceKind.PRODUCTION, p.id, p.product_id): p.quantity for p in network.productions
    }
    return capacity


def _reasons(arrives: Iterable[tuple[datetime, str]]) -> tuple[str, ...]:
    """What decides the date first."""
    latest_first = sorted(arrives, key=lambda a: a[0], reverse=True)
    return tuple(dict.fromkeys(why for _, why in latest_first))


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
    missing = [f"no supply for {q} of {network.products[p]}" for p, q in short.items()]
    return OrderOutcome(
        order_id=order.id,
        label=order.label,
        customer=order.customer,
        due_at=order.due_at,
        complete_at=complete,
        late_days=late,
        short=short,
        penalty=order.penalty_per_day * Decimal(late),
        because=tuple(dict.fromkeys([*_reasons(arrives), *missing])),
    )
