"""From a disruption case to the slice of the supply network it can touch.

    1. resolve what the report names to entities ("PORT-KHI" -> the port)
    2. find the shipments, suppliers and stock the disruption hits directly
    3. walk to every order that needs one of those products, and everything that could serve it
    4. turn that subgraph into a ``Network`` and a ``Disruption``: plain data for the reasoning core

Nothing is guessed silently. A fact that is missing becomes a *gap* (the item is left out and
named), a value that was filled in becomes an *assumption*. Both are shown to whoever decides.

What other open plans already hold is subtracted: two cases never plan with the same goods.
"""

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from tracer.modules.decisioning.application.supply_holds import Hold, SourceKey, SupplyHolds
from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.governance.domain.policy import Policy
from tracer.modules.knowledge.application.entity_resolver import EntityResolver, Mention
from tracer.modules.knowledge.application.graph_explorer import (
    Direction,
    GraphExplorer,
    Subgraph,
    Walk,
)
from tracer.modules.knowledge.domain.assertions import Assertion
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.reasoning.domain.deduction import capacities
from tracer.modules.reasoning.domain.network import (
    Disruption,
    Flow,
    InboundShipment,
    Lot,
    Network,
    Offer,
    Order,
    Reservation,
    Site,
    SourceKind,
)
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import DisruptionKind
from tracer.shared.clock import Clock
from tracer.shared.errors import BusinessRuleError, InvalidValueError
from tracer.shared.identifiers import EvidenceId
from tracer.shared.money import Money

IN, OUT, BOTH = Direction.IN, Direction.OUT, Direction.BOTH
ZERO: Final = Decimal(0)
DAY: Final = timedelta(days=1)
OWN_SYSTEM: Final = "tracer"

_TO_SHIPMENTS: Final = {
    "SENT_BY": IN,
    "PASSES_THROUGH": IN,
    "TRANSPORTED_BY": IN,
    "DESTINED_FOR": IN,
    "CARRIES": BOTH,
}
_TO_DEMAND: Final = {"REQUIRES": BOTH}  # product <- order -> the order's other products
_TO_SUPPLY: Final = {
    "REQUIRES": IN,
    "CARRIES": IN,
    "LOT_OF": IN,
    "SUPPLIES": IN,
    "STORED_AT": OUT,
    "ALLOCATES": IN,
    "FOR_ORDER": OUT,
    "PLACED_BY": OUT,
    "FULFILLED_FROM": OUT,
    "SENT_BY": OUT,
    "PASSES_THROUGH": OUT,
    "TRANSPORTED_BY": OUT,
    "DESTINED_FOR": OUT,
}
# A problem *of* these reaches every shipment that depends on them, named in the report or not.
_SPREADS: Final = {
    DisruptionKind.PORT_CONGESTION: "PORT",
    DisruptionKind.SUPPLIER_FAILURE: "SUPPLIER",
    DisruptionKind.CAPACITY_SHORTAGE: "SUPPLIER",
}
_OVER: Final = {"delivered", "cancelled", "shipped"}


@dataclass(frozen=True, slots=True, kw_only=True)
class Situation:
    case: DisruptionCase
    policy: Policy
    policy_version: int
    network: Network
    disruption: Disruption
    capacity: Mapping[SourceKey, Decimal]  # before subtracting other cases' holds
    broken: frozenset[Hold]  # what earlier plans promised and this disruption breaks
    keys: Mapping[str, str]  # node id -> the business key other systems know it by
    named: tuple[GraphNode, ...]  # what the report is about, resolved
    parties: Mapping[str, Mapping[str, tuple[str, ...]]]  # type -> party -> its shipments here
    late: Mapping[str, bool]  # shipment -> late, for every shipment in the network
    assumptions: tuple[str, ...]
    gaps: tuple[str, ...]
    data_as_of: datetime | None

    @property
    def entity_ids(self) -> frozenset[str]:
        return frozenset(str(n.id) for n in self.named) | frozenset(self.network.products)


class SituationBuilder:
    def __init__(
        self,
        resolver: EntityResolver,
        explorer: GraphExplorer,
        holds: SupplyHolds,
        access: AccessControl,
        clock: Clock,
    ) -> None:
        self._resolver = resolver
        self._explorer = explorer
        self._holds = holds
        self._access = access
        self._clock = clock

    async def build(self, case: DisruptionCase) -> Situation:
        tenant = case.tenant_id
        policy = await self._access.policy(tenant)
        notes = _Notes()
        named: dict[GraphNodeId, GraphNode] = {}
        for mention in sorted(case.mentions):
            found = await self._resolver.resolve(tenant, Mention(mention.key, mention.entity_type))
            if found.node is not None:
                named[found.node.id] = found.node
            else:
                options = ", ".join(n.display_name for n in found.candidates)
                notes.gap(
                    f"'{mention.key}' ({mention.entity_type.lower().replace('_', ' ')}) is "
                    + (f"ambiguous: {options}" if options else "not in the master data")
                )
        if not named:
            notes.gap("the report names nothing that is in the master data, so impact is unknown")

        reach = await self._walk(case, named.keys(), _TO_SHIPMENTS, 2)
        hit, products = _direct_hits(case, named, reach, notes)
        demand = await self._walk(case, products, _TO_DEMAND, 2)
        in_scope = {n.id for n in demand.of_type("PRODUCT")} | products
        supply = await self._walk(case, in_scope, _TO_SUPPLY, 3)
        held = await self._holds.of_other_cases(tenant, case.id)
        return _Assembly(
            case, policy.policy, policy.version, named, hit, supply, held, notes, self._clock.now()
        ).build()

    async def _walk(
        self,
        case: DisruptionCase,
        seeds: Any,
        follow: Mapping[str, Direction],
        depth: int,
    ) -> Subgraph:
        graph = await self._explorer.walk(
            case.tenant_id, Walk(seeds=frozenset(seeds), follow=follow, max_depth=depth)
        )
        if graph.truncated:  # half a network would produce a confident, wrong plan
            raise BusinessRuleError("this disruption touches more of the network than one plan can")
        return graph

    async def related_reports(self, situation: Situation) -> frozenset[EvidenceId]:
        """Reports of other disruptions about the same parties: they may explain this one."""
        tenant = situation.case.tenant_id
        named = [n.id for n in situation.named]
        graph = await self._walk(situation.case, named, {"AFFECTS": IN}, 1)
        evidence = await self._explorer.evidence(tenant, [e.id for e in graph.edges])
        return frozenset(e.source_id for items in evidence.values() for e in items)


class _Notes:
    def __init__(self) -> None:
        self.gaps: dict[str, None] = {}
        self.assumptions: dict[str, None] = {}

    def gap(self, text: str) -> None:
        self.gaps[text] = None

    def assume(self, text: str) -> None:
        self.assumptions[text] = None


def _direct_hits(
    case: DisruptionCase, named: Mapping[GraphNodeId, GraphNode], reach: Subgraph, notes: _Notes
) -> tuple[set[GraphNodeId], set[GraphNodeId]]:
    """Shipments hit by the disruption, and the products that makes scarce.

    Shipments the report names are hit. So is everything that depends on the port or supplier
    that *is* the problem. Otherwise the parties and products named narrow it down together
    ("goods from S through port P": both must match).
    """
    shipments = {i for i, n in named.items() if n.type_key == "SHIPMENT"}
    products = {i for i, n in named.items() if n.type_key == "PRODUCT"}
    parties = {i for i, n in named.items() if n.type_key not in ("SHIPMENT", "PRODUCT")}
    source = {i for i in parties if named[i].type_key == _SPREADS.get(case.kind)}
    if source or not shipments:
        groups = [{i} for i in (source or parties)]
        if not source and products:
            groups.append(products)
        if case.kind is DisruptionKind.QUALITY_ISSUE and not parties:
            groups = []  # the stock is the problem; see _disruption
        linked: dict[GraphNodeId, set[GraphNodeId]] = defaultdict(set)
        for e in reach.edges:
            linked[e.source_id].add(e.target_id)
        exposed = {
            n.id
            for n in reach.of_type("SHIPMENT")
            if groups
            and n.properties.get("status") not in _OVER
            and all(linked[n.id] & group for group in groups)
        }
        if groups and not exposed and not shipments:
            notes.gap("no open shipment matches what the report describes")
        shipments |= exposed
    if case.kind is DisruptionKind.SUPPLIER_FAILURE and source:
        # What is already under way has left the supplier; its failure cannot stop it.
        for i in sorted(shipments, key=str):
            node = named.get(i) or reach.nodes[i]
            if node.properties.get("status") == "in_transit":
                shipments.discard(i)
                if i in named:
                    notes.assume(f"{_label(node)} is under way, so the failure does not delay it")
    products |= {
        e.target_id for e in reach.edges if e.relation_key == "CARRIES" and e.source_id in shipments
    }
    return shipments, products


class _Assembly:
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
        notes: _Notes,
        now: datetime,
    ) -> None:
        self.case, self.policy, self.policy_version = case, policy, policy_version
        self.named, self.hit, self.graph, self.held = named, hit, graph, held
        self.notes, self.now = notes, now
        self.labels = {str(i): _label(n) for i, n in graph.nodes.items()}
        self.units: dict[str, str] = {}
        self.edges: dict[str, list[Assertion]] = defaultdict(list)
        for edge in sorted(graph.edges, key=lambda e: str(e.id)):
            self.edges[edge.relation_key].append(edge)

    def build(self) -> Situation:
        products = {str(n.id): _label(n) for n in self.graph.of_type("PRODUCT")}
        for node in self.graph.of_type("PRODUCT"):
            if unit := node.properties.get("unit_of_measure"):
                self.units[str(node.id)] = unit
        lots = self._lots()
        network = Network(
            now=self.now,
            currency=self.policy.currency,
            products=products,
            units=self.units,
            sites=self._sites(),
            lots=lots,
            reservations=self._reservations({lot.id for lot in lots}),
            shipments=self._shipments(),
            orders=self._orders(),
            offers=self._offers(),
            horizon_days=self.policy.horizon_days,
        )
        capacity = {(k.value, s, p): q for (k, s, p), q in capacities(network).items()}
        disruption = self._disruption(network)
        late = {
            s.id: disruption.delay_days.get(s.id, 0) > 0 or self._own_delay(s.id) > 0
            for s in network.shipments
        }
        broken = frozenset(
            h
            for h in self.held
            if h.source_id in disruption.delay_days
            or h.source_id in disruption.unusable_lots
            or h.source_id in disruption.unavailable_suppliers
        )
        recorded = [e.recorded_from for e in self.graph.edges]
        return Situation(
            case=self.case,
            policy=self.policy,
            policy_version=self.policy_version,
            network=self._without_holds(network, broken),
            disruption=disruption,
            capacity=capacity,
            broken=broken,
            keys={str(n.id): _key(n) for n in self.graph.nodes.values()},
            named=tuple(self.named.values()),
            parties=self._parties(late),
            late=late,
            assumptions=tuple(self.notes.assumptions),
            gaps=tuple(self.notes.gaps),
            data_as_of=max(recorded, default=None),
        )

    # ------------------------------------------------------------------ parts

    def _sites(self) -> tuple[Site, ...]:
        sites = []
        for node in self.graph.of_type("WAREHOUSE"):
            cost = self._money(node.properties.get("transfer_cost_per_unit"), _label(node))
            sites.append(
                Site(
                    id=str(node.id),
                    label=_label(node),
                    transfer_cost_per_unit=cost,
                    transfer_days=node.properties.get("transfer_days", 1),
                )
            )
            if cost is not None and "transfer_days" not in node.properties:
                self.notes.assume(f"a transfer from {_label(node)} takes 1 day (not in the data)")
        return tuple(sites)

    def _lots(self) -> tuple[Lot, ...]:
        site_of = {e.source_id: e.target_id for e in self.edges["STORED_AT"]}
        promised: dict[GraphNodeId, Decimal] = defaultdict(Decimal)
        for e in self.edges["ALLOCATES"]:
            if self._active(e.source_id):
                promised[e.target_id] += Decimal(e.properties["quantity"]["amount"])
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
            if order is not None and self._active(e.source_id) and str(e.target_id) in lots:
                quantity = Decimal(e.properties["quantity"]["amount"])
                total[str(e.target_id), str(order)] += quantity
        return tuple(
            Reservation(lot_id=lot, order_id=o, quantity=q) for (lot, o), q in total.items()
        )

    def _shipments(self) -> tuple[InboundShipment, ...]:
        carries: dict[GraphNodeId, dict[str, Decimal]] = defaultdict(dict)
        for e in self.edges["CARRIES"]:
            quantity = self._quantity(e.properties["quantity"], e.target_id, e.source_id)
            if quantity is not None:
                carries[e.source_id][str(e.target_id)] = quantity
        site_of = {e.source_id: e.target_id for e in self.edges["DESTINED_FOR"]}
        shipments = []
        for node in self.graph.of_type("SHIPMENT"):
            known = node.properties
            if known.get("status") in _OVER or not carries[node.id]:
                continue
            planned = known.get("planned_arrival") or known.get("expected_arrival")
            if planned is None:
                self.notes.gap(f"{_label(node)}: no arrival date, not counted on")
                continue
            # The disruption's own delay is added later; a delay from before it is a fact.
            arrives = planned if node.id in self.hit else known.get("expected_arrival") or planned
            site = site_of.get(node.id)
            shipments.append(
                InboundShipment(
                    id=str(node.id),
                    label=_label(node),
                    site_id=None if site is None else str(site),
                    arrives_at=datetime.fromisoformat(arrives),
                    carries=carries[node.id],
                    expedite_cost=self._money(known.get("expedite_cost"), _label(node)),
                    expedite_days_saved=known.get("expedite_days_saved", 0),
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
            if node.properties.get("status") in _OVER or not needs[node.id]:
                continue
            due = node.properties.get("promised_date") or min(need_by[node.id], default=None)
            if due is None:
                self.notes.gap(f"{_label(node)}: no promised date, so lateness is unknown")
                continue
            penalty = self._money(node.properties.get("late_penalty_per_day"), _label(node))
            if penalty is None:
                penalty = Money(self.policy.default_penalty_per_day, self.policy.currency)
                self.notes.assume(
                    f"a late day costs {penalty} where the order does not say (policy default)"
                )
            orders.append(
                Order(
                    id=str(node.id),
                    label=_label(node),
                    customer=customer.get(node.id, "unknown customer"),
                    site_id=site_of.get(node.id),
                    due_at=datetime.fromisoformat(due),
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
            offers.append(
                Offer(
                    supplier_id=str(e.source_id),
                    label=self._name(e.source_id),
                    product_id=str(e.target_id),
                    unit_price=price,
                    lead_time_days=lead_time,
                    available=available,
                    minimum_order=least or ZERO,
                )
            )
        return tuple(offers)

    # ------------------------------------------------------------- disruption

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

    def _delay(self, shipment: str) -> int:
        """The reporter's own estimate, else the ERP's new date, else the tenant's assumption."""
        window, booked = self.case.impact_window, self._own_delay(shipment)
        if window is not None:
            stated = math.ceil((window.end - window.start) / DAY)
            if booked and booked != stated:
                self.notes.assume(
                    f"{self.labels[shipment]}: the report's {stated} days are used, "
                    f"not the {booked} days in the ERP"
                )
            return stated
        if booked:
            return booked
        days = self.policy.assumed_delay_days.get(self.case.kind.value, 5)
        self.notes.assume(f"nobody states how long it will last: {days} days are assumed (policy)")
        return days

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
        open_orders = {o.id: o.label for o in network.orders}
        promised = []
        for hold in sorted(broken, key=lambda h: (h.order_id, h.source)):
            if hold.order_id in open_orders:
                self.notes.assume(
                    f"{open_orders[hold.order_id]} is planned again: this breaks an earlier plan"
                )
            if hold.kind == SourceKind.SHIPMENT:
                promised.append(
                    Flow(
                        hold.order_id,
                        hold.product_id,
                        SourceKind.SHIPMENT,
                        hold.source_id,
                        hold.quantity,
                    )
                )
        network = replace(network, promised=tuple(promised))
        taken: dict[SourceKey, Decimal] = defaultdict(Decimal)
        served: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for hold in kept:
            taken[hold.source] += hold.quantity
            served[hold.order_id, hold.product_id] += hold.quantity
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
                replace(
                    s, carries={p: left(("shipment", s.id, p), q) for p, q in s.carries.items()}
                )
                for s in network.shipments
            ),
            offers=tuple(
                replace(o, available=left(("offer", o.supplier_id, o.product_id), o.available))
                for o in network.offers
            ),
            orders=tuple(orders),
        )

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
            return self.policy.to_base(Money.of(value["amount"], value["currency"]))
        except InvalidValueError as error:
            self.notes.gap(f"{where}: {error}")
            return None

    def _quantity(
        self, value: Mapping[str, str] | None, product: GraphNodeId, where: GraphNodeId
    ) -> Decimal | None:
        """The amount, if it is in the product's unit. Two units are never added up."""
        if value is None:
            return None
        unit = self.units.setdefault(str(product), value["unit"])
        if value["unit"] != unit:
            self.notes.gap(
                f"{self._name(where)}: {self._name(product)} is counted in {unit}, "
                f"but this is in {value['unit']}; not used"
            )
            return None
        return Decimal(value["amount"])


def _key(node: GraphNode) -> str:
    """What other systems call it. TRACER's own keys only if there is nothing else."""
    keys = sorted(node.identifiers, key=lambda i: (i.source_system == OWN_SYSTEM, str(i)))
    return keys[0].external_key if keys else node.display_name


def _label(node: GraphNode) -> str:
    key = _key(node)
    return node.display_name if key in node.display_name else f"{node.display_name} ({key})"
