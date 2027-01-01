"""From a slice of the graph to the network plans are made with, and what is known about it.

Nothing is guessed silently. A fact that is missing becomes a *gap* (the item is left out and
named), a value that was filled in becomes an *assumption*. Both are shown to whoever decides.

Quantities are converted to the unit their product is counted in, by what the master data says
about its boxes and pallets. Without that they are a gap: two units are never added up.
"""

import math
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Final

from tracer.modules.decisioning.application.supply_holds import Hold, SourceKey
from tracer.modules.governance.domain.policy import Policy
from tracer.modules.knowledge.application.graph_explorer import Subgraph
from tracer.modules.knowledge.domain.assertions import Assertion
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.reasoning.domain.deduction import capacities
from tracer.modules.reasoning.domain.network import (
    Booking,
    Disruption,
    Flow,
    InboundShipment,
    Lot,
    Network,
    Offer,
    Order,
    Production,
    Reservation,
    Site,
    SourceKind,
    WorkCenter,
    making_order,
)
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.packaging import in_unit
from tracer.modules.supply_chain.domain.values import DisruptionKind
from tracer.shared.errors import DomainError, InvalidValueError
from tracer.shared.money import Money
from tracer.shared.quantity import Quantity, UnitOfMeasure, unit_of_measure

ZERO: Final = Decimal(0)
DAY: Final = timedelta(days=1)
OWN_SYSTEM: Final = "tracer"
OVER: Final = {"delivered", "cancelled", "shipped", "done"}
# Finer than this nobody weighs or prices; without a limit 100 LB is 45.359237 KG, and a price
# from another currency has a dozen decimals that the planner would have to count with.
QUANTITY_STEP: Final = Decimal("0.001")
PRICE_DECIMALS: Final = 4


@dataclass(frozen=True, slots=True, kw_only=True)
class Situation:
    case: DisruptionCase
    policy: Policy
    policy_version: int
    network: Network
    disruption: Disruption
    capacity: Mapping[SourceKey, Decimal]  # before subtracting other cases' holds
    lasts_until: datetime  # as far as known; other cases count with it until then
    broken: frozenset[Hold]  # what earlier plans promised and this disruption breaks
    keys: Mapping[str, str]  # node id -> the business key other systems know it by
    named: tuple[GraphNode, ...]  # what the report is about, resolved
    all_found: bool  # False: the report also names something nobody could find
    parties: Mapping[str, Mapping[str, tuple[str, ...]]]  # type -> party -> its shipments here
    late: Mapping[str, bool]  # shipment -> late, for every shipment in the network
    assumptions: tuple[str, ...]
    gaps: tuple[str, ...]
    data_as_of: datetime | None  # when the oldest system behind this was last imported

    @property
    def entity_ids(self) -> frozenset[str]:
        return frozenset(str(n.id) for n in self.named) | frozenset(self.network.products)


@dataclass(frozen=True, slots=True)
class Finding:
    """What one case found out, and which, so that a wrong report can be traced and dismissed."""

    case: str
    disruption: Disruption


class Notes:
    def __init__(self) -> None:
        self.gaps: dict[str, None] = {}
        self.assumptions: dict[str, None] = {}

    def gap(self, text: str) -> None:
        self.gaps[text] = None

    def assume(self, text: str) -> None:
        self.assumptions[text] = None


def _joined(findings: Sequence[Finding]) -> tuple[Disruption, dict[str, str]]:
    """All of them at once, and which case says so about each thing. Of two delays, the longer."""
    delays: dict[str, int] = {}
    said_by: dict[str, str] = {}
    lots: set[str] = set()
    suppliers: set[str] = set()
    for finding in findings:
        d, name = finding.disruption, f"the case '{finding.case}'"
        for shipment, days in d.delay_days.items():
            if days > delays.get(shipment, 0):
                delays[shipment], said_by[shipment] = days, name
        lots |= d.unusable_lots
        suppliers |= d.unavailable_suppliers
        said_by |= dict.fromkeys(d.unusable_lots | d.unavailable_suppliers, name)
    return Disruption(delays, frozenset(lots), frozenset(suppliers)), said_by


class Assembly:
    """Builds the network from one subgraph. One pass per relation: O(nodes + edges)."""

    def __init__(
        self,
        case: DisruptionCase,
        policy: Policy,
        policy_version: int,
        named: Mapping[GraphNodeId, GraphNode],
        hit: set[GraphNodeId],
        graph: Subgraph,
        held: Sequence[Hold],
        findings: Sequence[Finding],
        notes: Notes,
        now: datetime,
        as_of: datetime | None,
        *,
        all_found: bool,
        queue: Subgraph | None = None,  # what else is made on the machines of ``graph``
    ) -> None:
        self.all_found, self.queue = all_found, queue
        self.case, self.policy, self.policy_version = case, policy, policy_version
        self.named, self.hit, self.graph, self.held = named, hit, graph, held
        self.known, self.said_by = _joined(findings)
        self.notes, self.now, self.as_of = notes, now.astimezone(policy.zone), as_of
        self.labels = {str(i): label_of(n) for i, n in graph.nodes.items()}
        self.units: dict[str, UnitOfMeasure] = {}
        self.contents: dict[str, dict[str, Quantity]] = {}  # product -> package -> inside
        self.allocated: dict[GraphNodeId, Decimal] = {}
        self.edges: dict[str, list[Assertion]] = defaultdict(list)
        for edge in sorted(graph.edges, key=lambda e: str(e.id)):
            self.edges[edge.relation_key].append(edge)
        self.machine_of: dict[GraphNodeId, str] = {}
        for edge in (*self.edges["OCCUPIES"], *(queue.edges if queue else ())):
            self.machine_of.setdefault(edge.source_id, str(edge.target_id))
        self.recipes: dict[GraphNodeId, list[Assertion]] = defaultdict(list)
        for edge in self.edges["MADE_FROM"]:
            self.recipes[edge.source_id].append(edge)

    def build(self) -> Situation:
        products = {str(n.id): label_of(n) for n in self.graph.of_type("PRODUCT")}
        for node in self.graph.of_type("PRODUCT"):
            self._unit_of(node)
        lots = self._lots()
        productions = self._productions()
        network = Network(
            now=self.now,
            currency=self.policy.currency,
            products=products,
            units={p: unit.code for p, unit in self.units.items()},
            sites=self._sites(),
            lots=lots,
            reservations=self._reservations({lot.id for lot in lots}),
            shipments=self._shipments(),
            orders=self._orders(),
            offers=self._offers(),
            productions=productions,
            work_centers=tuple(
                WorkCenter(id=str(n.id), label=label_of(n), lanes=n.properties.get("parallel", 1))
                for n in self.graph.of_type("WORK_CENTER")
            ),
            bookings=self._bookings(productions),
            horizon_days=self.policy.horizon_days,
        )
        disruption = self._disruption(network)
        network = self._with_known(network, disruption)
        capacity = {(k.value, s, p): q for (k, s, p), q in capacities(network).items()}
        late = {
            s.id: max(
                disruption.delay_days.get(s.id, 0),
                self.known.delay_days.get(s.id, 0),
                self._own_delay(s.id),
            )
            > 0
            for s in network.shipments
        }
        broken = self._broken(disruption)
        return Situation(
            case=self.case,
            policy=self.policy,
            policy_version=self.policy_version,
            network=self._without_holds(network, broken),
            disruption=disruption,
            capacity=capacity,
            lasts_until=self._lasts_until(),
            broken=broken,
            keys={str(n.id): key_of(n) for n in self.graph.nodes.values()},
            named=tuple(self.named.values()),
            all_found=self.all_found,
            parties=self._parties(late),
            late=late,
            assumptions=tuple(self.notes.assumptions),
            gaps=tuple(self.notes.gaps),
            data_as_of=self.as_of,
        )

    # ------------------------------------------------------------------ parts

    def _local(self, moment: str) -> datetime:
        """In the company's own time zone: plans name days, and a day is a day there."""
        return datetime.fromisoformat(moment).astimezone(self.policy.zone)

    def _sites(self) -> tuple[Site, ...]:
        sites = []
        for node in self.graph.of_type("WAREHOUSE"):
            cost = self._money(node.properties.get("transfer_cost_per_unit"), label_of(node))
            sites.append(
                Site(
                    id=str(node.id),
                    label=label_of(node),
                    transfer_cost_per_unit=cost,
                    transfer_days=node.properties.get("transfer_days", 1),
                )
            )
            if cost is not None and "transfer_days" not in node.properties:
                self.notes.assume(f"a transfer from {label_of(node)} takes 1 day (not in the data)")
        return tuple(sites)

    def _lots(self) -> tuple[Lot, ...]:
        site_of = {e.source_id: e.target_id for e in self.edges["STORED_AT"]}
        product_of = {e.source_id: e.target_id for e in self.edges["LOT_OF"]}
        promised: dict[GraphNodeId, Decimal] = defaultdict(Decimal)
        for e in self.edges["ALLOCATES"]:
            if self._active(e.source_id) and e.target_id in product_of:
                quantity = self._quantity(
                    e.properties["quantity"], product_of[e.target_id], e.source_id
                )
                self.allocated[e.source_id] = quantity or ZERO
                promised[e.target_id] += quantity or ZERO
        lots = []
        for e in self.edges["LOT_OF"]:
            quantity = self._quantity(e.properties["quantity"], e.target_id, e.source_id)
            if quantity is None:
                continue
            if e.source_id not in site_of:
                self.notes.gap(f"{self._name(e.source_id)}: no warehouse recorded, not used")
                continue
            safety = self._quantity(e.properties.get("safety_stock"), e.target_id, e.source_id)
            # Safety stock is kept back, but never at the expense of what is already promised.
            usable = max(quantity - (safety or ZERO), min(quantity, promised[e.source_id]))
            lots.append(
                Lot(
                    id=str(e.source_id),
                    label=self._name(e.source_id),
                    product_id=str(e.target_id),
                    site_id=str(site_of[e.source_id]),
                    quantity=max(ZERO, usable),
                )
            )
        return tuple(lots)

    def _reservations(self, lots: set[str]) -> tuple[Reservation, ...]:
        order_of = {e.source_id: e.target_id for e in self.edges["FOR_ORDER"]}
        total: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for e in self.edges["ALLOCATES"]:
            order = order_of.get(e.source_id)
            quantity = self.allocated.get(e.source_id)
            if order is not None and quantity and str(e.target_id) in lots:
                total[str(e.target_id), str(order)] += quantity
        return tuple(
            Reservation(lot_id=lot, order_id=o, quantity=q) for (lot, o), q in total.items()
        )

    def _shipments(self) -> tuple[InboundShipment, ...]:
        carries: dict[GraphNodeId, dict[str, Decimal]] = defaultdict(dict)
        values: dict[GraphNodeId, dict[str, Money]] = defaultdict(dict)
        packs: dict[GraphNodeId, dict[str, Decimal]] = defaultdict(dict)
        unknown: set[GraphNodeId] = set()  # brings something nobody can count
        for e in self.edges["CARRIES"]:
            product, stated = str(e.target_id), e.properties["quantity"]
            quantity = self._quantity(stated, e.target_id, e.source_id)
            if quantity is None:
                unknown.add(e.source_id)
                continue
            carries[e.source_id][product] = quantity
            value = self._money(e.properties.get("value"), self._name(e.source_id))
            if value is not None:
                values[e.source_id][product] = value
            # Bought in boxes: cancelled in boxes.
            pack = e.properties.get("sold_in") or {"amount": "1", "unit": stated["unit"]}
            one = self._quantity(pack, e.target_id, e.source_id)
            packs[e.source_id][product] = one or quantity
        site_of = {e.source_id: e.target_id for e in self.edges["DESTINED_FOR"]}
        shipments = []
        for node in self.graph.of_type("SHIPMENT"):
            known = node.properties
            if known.get("status") in OVER or not carries[node.id]:
                continue
            planned = known.get("planned_arrival") or known.get("expected_arrival")
            if planned is None:
                self.notes.gap(f"{label_of(node)}: no arrival date, not counted on")
                continue
            # The disruption's own delay is added later; a delay from before it is a fact.
            arrives = planned if node.id in self.hit else known.get("expected_arrival") or planned
            site = site_of.get(node.id)
            shipments.append(
                InboundShipment(
                    id=str(node.id),
                    label=label_of(node),
                    site_id=None if site is None else str(site),
                    arrives_at=self._local(arrives),
                    carries=carries[node.id],
                    expedite_cost=self._money(known.get("expedite_cost"), label_of(node)),
                    expedite_days_saved=known.get("expedite_days_saved", 0),
                    cancel_fee=None
                    if node.id in unknown
                    else self._money(known.get("cancellation_fee"), label_of(node)),
                    value=self._money(known.get("purchase_value"), label_of(node)),
                    line_values=values[node.id],
                    packs=packs[node.id],
                )
            )
        return tuple(shipments)

    def _orders(self) -> tuple[Order, ...]:
        needs: dict[GraphNodeId, dict[str, Decimal]] = defaultdict(dict)
        need_by: dict[GraphNodeId, list[str]] = defaultdict(list)
        for e in self.edges["REQUIRES"]:
            quantity = self._quantity(e.properties["quantity"], e.target_id, e.source_id)
            if quantity is not None:
                needs[e.source_id][str(e.target_id)] = quantity
            if date := e.properties.get("need_by"):
                need_by[e.source_id].append(date)
        customer = {e.source_id: self._name(e.target_id) for e in self.edges["PLACED_BY"]}
        site_of = {e.source_id: str(e.target_id) for e in self.edges["FULFILLED_FROM"]}
        orders = []
        for node in self.graph.of_type("CUSTOMER_ORDER"):
            if node.properties.get("status") in OVER or not needs[node.id]:
                continue
            if node.properties.get("delivered_at"):
                continue
            due = node.properties.get("promised_date") or min(need_by[node.id], default=None)
            if due is None:
                self.notes.gap(f"{label_of(node)}: no promised date, so lateness is unknown")
                continue
            penalty = self._money(node.properties.get("late_penalty_per_day"), label_of(node))
            if penalty is None:
                penalty = Money(self.policy.default_penalty_per_day, self.policy.currency)
                self.notes.assume(
                    f"a late day costs {penalty} where the order does not say (policy default)"
                )
            orders.append(
                Order(
                    id=str(node.id),
                    label=label_of(node),
                    customer=customer.get(node.id, "unknown customer"),
                    site_id=site_of.get(node.id),
                    due_at=self._local(due),
                    needs=needs[node.id],
                    penalty_per_day=penalty,
                )
            )
        return tuple(orders)

    def _offers(self) -> tuple[Offer, ...]:
        offers = []
        for e in self.edges["SUPPLIES"]:
            who = f"{self._name(e.source_id)} for {self._name(e.target_id)}"
            price = self._money(e.properties.get("unit_price"), who)
            available = self._quantity(
                e.properties.get("available_quantity"), e.target_id, e.source_id
            )
            lead_time = e.properties.get("lead_time_days")
            missing = [
                name
                for name, value in (
                    ("price", price),
                    ("available quantity", available),
                    ("lead time", lead_time),
                )
                if value is None
            ]
            if missing or price is None or available is None or lead_time is None:
                self.notes.gap(f"{who}: no {', '.join(missing)}, so buying there is not considered")
                continue
            least = self._quantity(e.properties.get("minimum_order"), e.target_id, e.source_id)
            pack = self._quantity(e.properties.get("sold_in"), e.target_id, e.source_id)
            if "sold_in" in e.properties and pack is None:
                continue  # the price is for something we do not know the size of
            offers.append(
                Offer(
                    supplier_id=str(e.source_id),
                    label=self._name(e.source_id),
                    product_id=str(e.target_id),
                    unit_price=price,
                    lead_time_days=lead_time,
                    available=available,
                    minimum_order=least or ZERO,
                    pack=pack,
                )
            )
        return tuple(offers)

    def _productions(self) -> tuple[Production, ...]:
        planned, possible = self._planned_productions(), self._possible_productions()
        for found in ([*planned, *possible], planned):
            try:
                making_order(found)
            except InvalidValueError as error:
                self.notes.gap(f"not everything that is made here is considered: {error}")
            else:
                return tuple(found)
        return ()

    def _planned_productions(self) -> list[Production]:
        needs: dict[GraphNodeId, dict[str, Decimal | None]] = defaultdict(dict)
        for e in self.edges["REQUIRES"]:
            needs[e.source_id][str(e.target_id)] = self._quantity(
                e.properties["quantity"], e.target_id, e.source_id
            )
        gives = {e.source_id: e for e in self.edges["PRODUCES"]}
        site_of = {e.source_id: str(e.target_id) for e in self.edges["MADE_AT"]}
        found = []
        for node in self.graph.of_type("PRODUCTION_ORDER"):
            known, product = node.properties, gives.get(node.id)
            if known.get("status") in OVER or product is None:
                continue
            quantity = self._quantity(
                product.properties["quantity"], product.target_id, product.source_id
            )
            start, finish = known.get("planned_start"), known.get("planned_finish")
            uses = needs[node.id]
            if not uses and quantity is not None and (parts := self._recipe(product.target_id)):
                uses = {p: _share(quantity, q, per) for p, q, per in parts}
                self.notes.assume(f"{label_of(node)} needs what the recipe says")
            missing = [
                name
                for name, value in (
                    ("start", start),
                    ("finish", finish),
                    ("quantity", quantity),
                    ("components", None not in uses.values() or None),
                )
                if value is None
            ]
            if missing or quantity is None or start is None or finish is None:
                self.notes.gap(f"{label_of(node)}: no usable {', '.join(missing)}, not counted on")
                continue
            begins, ends = self._local(start), self._local(finish)
            started = known.get("status") == "started"  # it has what it needs
            found.append(
                Production(
                    id=str(node.id),
                    label=label_of(node),
                    product_id=str(product.target_id),
                    site_id=site_of.get(node.id),
                    quantity=quantity,
                    needs={} if started else {p: q for p, q in uses.items() if q},
                    starts_at=ends if started else begins,
                    takes=timedelta(0) if started else max(ends - begins, timedelta(0)),
                    uses=None if started else self.machine_of.get(node.id),
                )
            )
        if any(p.takes and p.uses is None for p in found):
            self.notes.assume(
                "people and machines are free when the components have arrived, where the data "
                "names no work center"
            )
        return found

    def _bookings(self, here: Collection[Production]) -> tuple[Booking, ...]:
        """What keeps the machines busy besides the productions of this network: those that have
        begun already, and those of products nobody asks about here."""
        ours = {p.id for p in here if p.uses is not None}
        orders = list(self.graph.of_type("PRODUCTION_ORDER"))
        orders += self.queue.of_type("PRODUCTION_ORDER") if self.queue else ()
        found = {}
        for node in orders:
            known, machine = node.properties, self.machine_of.get(node.id)
            start, finish = known.get("planned_start"), known.get("planned_finish")
            if str(node.id) in ours or known.get("status") in OVER or not (start and finish):
                continue
            if machine is not None:
                begins = self.now if known.get("status") == "started" else self._local(start)
                found[node.id] = Booking(machine, begins, self._local(finish))
        return tuple(found.values())

    def _recipe(self, product: GraphNodeId) -> list[tuple[str, Decimal | None, Decimal | None]]:
        """Each component, how much of it, and how much of the product that makes."""
        return [
            (
                str(e.target_id),
                self._quantity(e.properties["quantity"], e.target_id, product),
                self._quantity(e.properties.get("makes"), product, product)
                if "makes" in e.properties
                else Decimal(1),
            )
            for e in self.recipes.get(product, ())
        ]

    def _possible_productions(self) -> list[Production]:
        """Making more than is planned: what the recipe and the site allow."""
        sites: dict[GraphNodeId, Assertion] = {}
        for e in self.edges["MADE_AT"]:
            if self.graph.nodes[e.source_id].type_key == "PRODUCT" and e.source_id in self.recipes:
                other = sites.setdefault(e.source_id, e)
                if other is not e:
                    self.notes.gap(
                        f"{self._name(e.source_id)} can be made at more than one site; only "
                        f"{self._name(other.target_id)} is considered"
                    )
        found = []
        for product, at in sites.items():
            who, days = self._name(product), at.properties.get("days")
            most = self._quantity(at.properties.get("available_quantity"), product, product)
            parts = self._recipe(product)
            missing = [
                name
                for name, value in (
                    ("number of days", days),
                    ("quantity that can still be made", most),
                    ("usable recipe", all(q and per for _, q, per in parts) or None),
                )
                if value is None
            ]
            if missing or most is None or days is None:
                self.notes.gap(f"{who}: no {', '.join(missing)}, so making more is not considered")
                continue
            batch = _common_multiple([per for _, _, per in parts if per])
            cost = self._money(at.properties.get("cost_per_unit"), who)
            if cost is None:
                self.notes.assume(f"making {who} costs nothing besides its components")
            found.append(
                Production(
                    id=str(product),
                    label=f"new production of {who}",
                    product_id=str(product),
                    site_id=str(at.target_id),
                    quantity=most,
                    needs={p: q * batch / per for p, q, per in parts if q and per},
                    recipe_for=batch,
                    starts_at=self.now,
                    takes=days * DAY,
                    planned=False,
                    cost_per_unit=cost,
                    uses=self.machine_of.get(product),
                )
            )
        return found

    # ------------------------------------------------------------- disruption

    def _broken(self, disruption: Disruption) -> frozenset[Hold]:
        """What earlier plans promised and this disruption breaks. A production that misses one
        component breaks what it was going to deliver, and frees its other components."""
        made = {str(n.id) for n in self.graph.of_type("PRODUCTION_ORDER", "PRODUCT")}
        gone = (
            set(disruption.delay_days) | disruption.unusable_lots | disruption.unavailable_suppliers
        )
        broken: set[Hold] = set()
        while more := {
            h
            for h in self.held
            if h not in broken
            and h.order_id != h.source_id  # cancelled, not promised
            and (h.source_id in gone or (h.order_id in gone & made))
        }:
            broken |= more
            gone |= {h.order_id for h in more if h.order_id in made}
        return frozenset(broken)

    def _disruption(self, network: Network) -> Disruption:
        kind = self.case.kind
        here = {s.id for s in network.shipments}
        hit = sorted(str(i) for i in self.hit if str(i) in here)
        suppliers = frozenset(str(i) for i, n in self.named.items() if n.type_key == "SUPPLIER")
        if kind is DisruptionKind.QUALITY_ISSUE:
            named_shipments = any(n.type_key == "SHIPMENT" for n in self.named.values())
            products = {str(i) for i, n in self.named.items() if n.type_key == "PRODUCT"}
            sites = {str(i) for i, n in self.named.items() if n.type_key == "WAREHOUSE"}
            lots = frozenset(
                lot.id
                for lot in network.lots
                if not named_shipments
                and lot.product_id in products
                and (not sites or lot.site_id in sites)
            )
            if lots:
                self.notes.assume(
                    "all stock of the reported product is on hold until it is inspected"
                )
            return Disruption({s: network.horizon_days for s in hit}, unusable_lots=lots)
        delays = {s: self._delay(s) for s in hit}
        failed = suppliers if kind is DisruptionKind.SUPPLIER_FAILURE else frozenset()
        return Disruption(delays, unavailable_suppliers=failed)

    def _lasts_until(self) -> datetime:
        window = self.case.impact_window
        if window is not None:
            return window.end
        days = self.policy.assumed_delay_days.get(self.case.kind.value, 5)
        return self.case.detected_at + days * DAY

    def _delay(self, shipment: str) -> int:
        """The reporter's own estimate, else what another case or the ERP knows, else the tenant's
        assumption."""
        window, booked = self.case.impact_window, self._own_delay(shipment)
        if window is not None:
            stated = math.ceil((window.end - window.start) / DAY)
            if booked and booked != stated:
                self.notes.assume(
                    f"{self.labels[shipment]}: the report's {stated} days are used, "
                    f"not the {booked} days in the ERP"
                )
            return stated
        if elsewhere := self.known.delay_days.get(shipment, 0):
            days = max(booked, elsewhere)
            self.notes.assume(
                f"{self.labels[shipment]}: {days} days late, says {self.said_by[shipment]}"
            )
            return days
        if booked:
            return booked
        days = self.policy.assumed_delay_days.get(self.case.kind.value, 5)
        self.notes.assume(f"nobody states how long it will last: {days} days are assumed (policy)")
        return days

    def _with_known(self, network: Network, disruption: Disruption) -> Network:
        """What other cases found out, except about what this case itself is about."""
        delays = {
            s.id: extra
            for s in network.shipments
            if s.id not in disruption.delay_days
            and (extra := self.known.delay_days.get(s.id, 0) - self._own_delay(s.id)) > 0
        }
        on_hold = self.known.unusable_lots - disruption.unusable_lots
        failed = self.known.unavailable_suppliers - disruption.unavailable_suppliers
        for s in network.shipments:
            if s.id in delays:
                days = self.known.delay_days[s.id]
                self.notes.assume(f"{s.label} is {days} days late, says {self.said_by[s.id]}")
        for lot in network.lots:
            if lot.id in on_hold:
                self.notes.assume(f"{lot.label} is on hold, says {self.said_by[lot.id]}")
        for offer in network.offers:
            if offer.supplier_id in failed:
                said_by = self.said_by[offer.supplier_id]
                self.notes.assume(f"{offer.label} cannot deliver, says {said_by}")
        return replace(
            network,
            shipments=tuple(
                replace(s, arrives_at=s.arrives_at + delays.get(s.id, 0) * DAY)
                for s in network.shipments
            ),
            lots=tuple(lot for lot in network.lots if lot.id not in on_hold),
            reservations=tuple(r for r in network.reservations if r.lot_id not in on_hold),
            offers=tuple(o for o in network.offers if o.supplier_id not in failed),
        )

    def _own_delay(self, shipment: str) -> int:
        known = self.graph.nodes[GraphNodeId.parse(shipment)].properties
        planned, expected = known.get("planned_arrival"), known.get("expected_arrival")
        if not planned or not expected:
            return 0
        late = datetime.fromisoformat(expected) - datetime.fromisoformat(planned)
        return max(0, math.ceil(late / DAY))

    def _parties(self, late: Mapping[str, bool]) -> dict[str, dict[str, tuple[str, ...]]]:
        parties: dict[str, dict[str, tuple[str, ...]]] = {}
        for relation, kind in (
            ("PASSES_THROUGH", "port"),
            ("TRANSPORTED_BY", "carrier"),
            ("SENT_BY", "supplier"),
        ):
            members: dict[str, tuple[str, ...]] = defaultdict(tuple)
            for e in self.edges[relation]:
                if str(e.source_id) in late:
                    members[str(e.target_id)] += (str(e.source_id),)
            parties[kind] = dict(members)
        return parties

    def _without_holds(self, network: Network, broken: frozenset[Hold]) -> Network:
        """Supply other plans hold is gone, and so is the demand it serves. Except where this
        disruption breaks the promise: that order needs a plan again."""
        kept = [h for h in self.held if h not in broken]
        network = self._without_replanned_productions(network, kept)
        kept += self._arrived_since(kept)
        making = {p.id for p in network.productions if not p.planned}
        open_orders = {o.id: o.label for o in network.orders}
        promised = []
        bought: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for hold in sorted(broken, key=lambda h: (h.order_id, h.source)):
            if hold.order_id in open_orders:
                self.notes.assume(
                    f"{open_orders[hold.order_id]} counts on goods an earlier plan gave it; "
                    "it is planned again"
                )
            if hold.kind == SourceKind.OFFER and hold.source_id in self.labels:
                bought[hold.source_id, hold.product_id] += hold.quantity
            if hold.kind == SourceKind.PRODUCTION and hold.source_id in making:
                product = network.products.get(hold.product_id, "a product")
                self.notes.assume(
                    f"an earlier plan started making {hold.quantity.normalize():f} x {product}; "
                    "it is not counted on until the ERP shows it"
                )
            elif hold.kind != SourceKind.LOT and hold.order_id not in making:
                # The ERP's reservations say who gets stock.
                promised.append(
                    Flow(
                        hold.order_id,
                        hold.product_id,
                        SourceKind(hold.kind),
                        hold.source_id,
                        hold.quantity,
                    )
                )
        for (supplier, product), quantity in bought.items():
            self.notes.assume(
                f"earlier plans ordered {quantity.normalize():f} x "
                f"{network.products.get(product, 'a product')} from {self.labels[supplier]}; "
                "that order stands until someone cancels it"
            )
        network = replace(network, promised=tuple(promised))
        reserved: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        taken: dict[SourceKey, Decimal] = defaultdict(Decimal)
        served: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for hold in kept:
            taken[hold.source] += hold.quantity
            served[hold.order_id, hold.product_id] += hold.quantity
            if hold.kind == SourceKind.LOT:
                reserved[hold.source_id, hold.order_id] += hold.quantity
        touched = {lot.id for lot in network.lots} | {s.id for s in network.shipments}
        if any(h.source_id in touched for h in kept):
            self.notes.assume("supply already used by other recovery plans is not available here")

        def left(key: SourceKey, quantity: Decimal) -> Decimal:
            return max(ZERO, quantity - taken[key])

        orders = []
        for order in network.orders:
            needs = {p: max(ZERO, q - served[order.id, p]) for p, q in order.needs.items()}
            needs = {p: q for p, q in needs.items() if q > ZERO}
            if needs:
                orders.append(replace(order, needs=needs))
        return replace(
            network,
            lots=tuple(
                replace(lot, quantity=left(("lot", lot.id, lot.product_id), lot.quantity))
                for lot in network.lots
            ),
            shipments=tuple(
                _less(s, {p: left(("shipment", s.id, p), q) for p, q in s.carries.items()})
                for s in network.shipments
            ),
            offers=tuple(
                replace(o, available=left(("offer", o.supplier_id, o.product_id), o.available))
                for o in network.offers
            ),
            orders=tuple(orders),
            productions=tuple(
                replace(p, quantity=quantity, recipe_for=p.batch)
                for p in network.productions
                if (quantity := left(("production", p.id, p.product_id), p.quantity)) > ZERO
            ),
            # What is held was subtracted already; the ERP's reservation is the same goods.
            reservations=tuple(
                replace(r, quantity=quantity)
                for r in network.reservations
                if (quantity := r.quantity - reserved[r.lot_id, r.order_id]) > ZERO
            ),
        )

    def _without_replanned_productions(self, network: Network, kept: Sequence[Hold]) -> Network:
        """A planned production another plan gave components to starts when that plan says, and
        what it makes is given out there."""
        theirs = {h.order_id for h in kept} | {h.source_id for h in kept}
        kept_here, busy = [], list(network.bookings)
        for p in network.productions:
            if p.planned and p.id in theirs:
                self.notes.assume(f"{p.label} belongs to another recovery plan and is left alone")
                if p.uses is not None:
                    busy.append(Booking(p.uses, p.starts_at, p.starts_at + p.takes))
            else:
                kept_here.append(p)
        return replace(network, productions=tuple(kept_here), bookings=tuple(busy))

    def _arrived_since(self, kept: Sequence[Hold]) -> list[Hold]:
        """What a plan bought or started comes back from the ERP as a shipment or a production
        order long before the hold ends. It is the same goods, promised already: hold it there."""
        made_by = {str(e.source_id): str(e.target_id) for e in self.edges["SENT_BY"]}
        goods: dict[tuple[str | None, str], list[tuple[str, Assertion]]] = defaultdict(list)
        for e in self.edges["CARRIES"]:
            goods[made_by.get(str(e.source_id)), str(e.target_id)].append(("shipment", e))
        for e in self.edges["PRODUCES"]:
            goods[str(e.target_id), str(e.target_id)].append(("production", e))
        found = []
        used: dict[SourceKey, Decimal] = defaultdict(Decimal)
        for hold in kept:
            started = hold.kind == SourceKind.PRODUCTION and hold.source_id == hold.product_id
            if hold.since is None or not (hold.kind == SourceKind.OFFER or started):
                continue
            missing = hold.quantity
            for kind, edge in goods.get((hold.source_id, hold.product_id), ()):
                node = self.graph.nodes.get(edge.source_id)
                if node is None or node.created_at < hold.since:
                    continue
                there = self._quantity(edge.properties["quantity"], edge.target_id, edge.source_id)
                key = (kind, str(edge.source_id), hold.product_id)
                part = min(missing, (there or ZERO) - used[key])
                if part > ZERO:
                    used[key] += part
                    missing -= part
                    found.append(Hold(*key, order_id=str(edge.source_id), quantity=part))
        return found

    # ---------------------------------------------------------------- helpers

    def _name(self, node: GraphNodeId) -> str:
        return self.labels.get(str(node), "an entity outside this view")

    def _active(self, allocation: GraphNodeId) -> bool:
        node = self.graph.nodes.get(allocation)
        return node is not None and node.properties.get("status") != "released"

    def _money(self, value: Mapping[str, str] | None, where: str) -> Money | None:
        if value is None:
            return None
        try:
            amount = self.policy.to_base(Money.of(value["amount"], value["currency"]))
        except InvalidValueError as error:
            self.notes.gap(f"{where}: {error}")
            return None
        return amount.rounded(PRICE_DECIMALS)

    def _unit_of(self, product: GraphNode) -> None:
        """What it is counted in, and what its packages hold."""
        stated, packages = product.properties.get("unit_of_measure"), {}
        for package in ("box", "pallet"):
            if inside := product.properties.get(f"{package}_contains"):
                packages[package.upper()] = Quantity.of(inside["amount"], inside["unit"])
        self.contents[str(product.id)] = packages
        if stated is None and packages:  # the smallest thing mentioned: nothing is ever split
            inside = packages.get("BOX") or packages["PALLET"]
            stated = inside.unit.code
        if stated is not None:
            try:
                self.units[str(product.id)] = unit_of_measure(stated)
            except InvalidValueError as error:
                self.notes.gap(f"{label_of(product)}: {error}")

    def _quantity(
        self, value: Mapping[str, str] | None, product: GraphNodeId, where: GraphNodeId
    ) -> Decimal | None:
        """The amount in the unit the product is counted in, or None and a gap that says why."""
        if value is None:
            return None
        quantity = Quantity.of(value["amount"], value["unit"])
        unit = self.units.setdefault(str(product), quantity.unit)
        try:
            amount = in_unit(quantity, unit, self.contents.get(str(product), {})).amount
        except DomainError:
            self.notes.gap(
                f"{self._name(where)}: {self._name(product)} is counted in {unit}, and nothing "
                f"says how much that is for {quantity}; not used"
            )
            return None
        return amount if unit.integral else amount.quantize(QUANTITY_STEP)


def _less(shipment: InboundShipment, left: Mapping[str, Decimal]) -> InboundShipment:
    """What other plans count on, or have cancelled already, cannot be cancelled here."""
    if left == shipment.carries:
        return shipment
    rest = {p: q for p, q in left.items() if q > ZERO}
    values = {
        p: shipment.worth(p, q)
        for p, q in rest.items()
        if p in shipment.line_values
        and (q == shipment.carries[p] or not q % shipment.packs.get(p, Decimal(1)))
    }
    return replace(shipment, carries=rest, value=None, line_values=values)


def _common_multiple(quantities: Sequence[Decimal]) -> Decimal:
    """The smallest quantity all of these divide: 40 and 12 -> 120, 0.5 and 2 -> 2."""
    scale = max((-int(q.normalize().as_tuple().exponent) for q in quantities), default=0)
    scale = max(scale, 0)
    return Decimal(math.lcm(*(int(q.scaleb(scale)) for q in quantities))).scaleb(-scale)


def _share(total: Decimal, part: Decimal | None, makes: Decimal | None) -> Decimal | None:
    """What ``total`` of a product takes of one component. Never less than it takes."""
    if part is None or not makes:
        return None
    exact = (total * part / makes).quantize(Decimal("0.000001"), ROUND_CEILING)
    return whole if exact == (whole := exact.to_integral_value()) else exact.normalize()


def key_of(node: GraphNode) -> str:
    """What other systems call it. TRACER's own keys only if there is nothing else."""
    keys = sorted(node.identifiers, key=lambda i: (i.source_system == OWN_SYSTEM, str(i)))
    return keys[0].external_key if keys else node.display_name


def label_of(node: GraphNode) -> str:
    key = key_of(node)
    return node.display_name if key in node.display_name else f"{node.display_name} ({key})"
