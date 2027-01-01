"""From a disruption case to the slice of the supply network it can touch.

    1. resolve what the report names to entities ("PORT-KHI" -> the port)
    2. find the shipments, suppliers and stock the disruption hits directly
    3. walk to whatever is made from those products, to every order that needs one of them, to what
       these orders and productions need besides, and to everything that could serve them
    4. turn that subgraph into a ``Network`` and a ``Disruption``: plain data for the reasoning
       core (``assembly``)

What other open plans already hold is subtracted: two cases never plan with the same goods.
What other cases know and the ERP does not show yet (a late shipment, a failed supplier, stock on
hold) is a fact here: two disruptions at once are planned as what they are together.
How old the data is, is part of the answer: old stock figures make a confident, wrong plan.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from typing import Final, Protocol

from tracer.modules.decisioning.application.supply_holds import HOLD_LIFETIME, NEVER, SupplyHolds
from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.knowledge.application.entity_resolver import (
    EntityResolver,
    Resolution,
)
from tracer.modules.knowledge.application.entity_resolver import Mention as Wanted
from tracer.modules.knowledge.application.graph_explorer import (
    Direction,
    GraphExplorer,
    Subgraph,
    Walk,
)
from tracer.modules.knowledge.application.master_data import ImportLog
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.orchestration.application.assembly import (
    OVER,
    Assembly,
    Finding,
    Notes,
    Situation,
    label_of,
)
from tracer.modules.reasoning.domain.network import SourceKind
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import DisruptionKind, Mention
from tracer.shared.clock import Clock
from tracer.shared.errors import BusinessRuleError
from tracer.shared.identifiers import DisruptionCaseId, EvidenceId, TenantId

IN, OUT, BOTH = Direction.IN, Direction.OUT, Direction.BOTH
_TO_SHIPMENTS: Final = {
    "SENT_BY": IN,
    "PASSES_THROUGH": IN,
    "TRANSPORTED_BY": IN,
    "DESTINED_FOR": IN,
    "CARRIES": BOTH,
}
_TO_DEMAND: Final = {"REQUIRES": BOTH}  # product <- order -> the order's other products
_TO_PRODUCTS: Final = {"REQUIRES": IN, "PRODUCES": OUT, "MADE_FROM": IN}  # what is made from it
_TO_COMPONENTS: Final = {"PRODUCES": IN, "REQUIRES": OUT, "MADE_FROM": OUT}  # what it is made from
PRODUCTION_STEPS: Final = 3  # assemblies of assemblies of parts
_TO_SUPPLY: Final = {
    "REQUIRES": IN,
    "CARRIES": IN,
    "LOT_OF": IN,
    "SUPPLIES": IN,
    "STORED_AT": OUT,
    "PRODUCES": IN,
    "MADE_FROM": OUT,
    "MADE_AT": OUT,
    "OCCUPIES": OUT,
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


class Findings(Protocol):
    async def of_other_cases(
        self, tenant_id: TenantId, *, excluding: DisruptionCaseId, now: datetime, since: datetime
    ) -> list[Finding]:
        """Of every case that was not dismissed and is expected to last beyond ``now``, or was
        worked on after ``since``."""
        ...


class SituationBuilder:
    def __init__(
        self,
        resolver: EntityResolver,
        explorer: GraphExplorer,
        imports: ImportLog,
        holds: SupplyHolds,
        findings: Findings,
        access: AccessControl,
        clock: Clock,
    ) -> None:
        self._resolver = resolver
        self._explorer = explorer
        self._imports = imports
        self._holds = holds
        self._findings = findings
        self._access = access
        self._clock = clock

    async def build(self, case: DisruptionCase) -> Situation:
        tenant = case.tenant_id
        policy = await self._access.policy(tenant)
        imported = await self._imports.data_as_of(tenant)  # before the data itself is read
        notes = Notes()
        found = await self.resolve(tenant, case.mentions)
        named = {r.node.id: r.node for r in found.values() if r.node is not None}
        for mention, resolution in found.items():
            if resolution.node is None:
                notes.gap(not_found(mention, resolution))
        if not named:
            notes.gap("the report names nothing that is in the master data, so impact is unknown")

        reach = await self._walk(case, named.keys(), _TO_SHIPMENTS, 2)
        hit, products = _direct_hits(case, named, reach, notes)
        if case.kind is DisruptionKind.SUPPLIER_FAILURE:
            # What an earlier plan bought there has no shipment yet, but an order counts on it.
            suppliers = {str(i) for i, n in named.items() if n.type_key == "SUPPLIER"}
            products |= {
                GraphNodeId.parse(h.product_id)
                for h in await self._holds.of_other_cases(tenant, case.id, data_as_of=None)
                if h.kind == SourceKind.OFFER and h.source_id in suppliers
            }
        in_scope = await self._scope(case, products)
        supply = await self._walk(case, in_scope, _TO_SUPPLY, 3)
        # What else is made on the same machines: only its times count, not what it needs.
        machines = {n.id for n in supply.of_type("WORK_CENTER")}
        queue = await self._walk(case, machines, {"OCCUPIES": IN}, 1) if machines else None
        now = self._clock.now()
        as_of = _oldest(
            supply, imported, now, timedelta(hours=policy.policy.plan_valid_hours), notes
        )
        held = await self._holds.of_other_cases(tenant, case.id, data_as_of=as_of)
        # As with holds: the ERP gets that long to show what a case found out.
        since = NEVER if as_of is None else as_of - HOLD_LIFETIME
        findings = await self._findings.of_other_cases(
            tenant, excluding=case.id, now=now, since=since
        )
        return Assembly(
            case, policy.policy, policy.version, named, hit, supply, held, findings, notes,
            now, as_of, all_found=all(r.node is not None for r in found.values()),
            queue=queue,
        ).build()  # fmt: skip

    async def resolve(
        self, tenant: TenantId, mentions: Collection[Mention]
    ) -> dict[Mention, Resolution]:
        return {
            m: await self._resolver.resolve(tenant, Wanted(m.key, m.entity_type))
            for m in sorted(mentions)
        }

    async def _scope(
        self, case: DisruptionCase, products: Collection[GraphNodeId]
    ) -> set[GraphNodeId]:
        """Every product a plan has to look at. A company that makes nothing pays two short
        queries for the question."""

        async def also(
            found: Collection[GraphNodeId], follow: Mapping[str, Direction], depth: int
        ) -> set[GraphNodeId]:
            graph = await self._walk(case, found, follow, depth)
            return {n.id for n in graph.of_type("PRODUCT")} | set(found)

        made = await also(products, _TO_PRODUCTS, 2 * PRODUCTION_STEPS)
        needed = await also(made, _TO_DEMAND, 2)
        parts = await also(needed, _TO_COMPONENTS, 2 * PRODUCTION_STEPS)
        if parts == needed == set(products):
            return parts
        return await also(parts, _TO_PRODUCTS, 2 * PRODUCTION_STEPS)

    async def _walk(
        self,
        case: DisruptionCase,
        seeds: Collection[GraphNodeId],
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


def not_found(mention: Mention, resolution: Resolution) -> str:
    options = ", ".join(n.display_name for n in resolution.candidates)
    return f"'{mention.key}' ({mention.entity_type.lower().replace('_', ' ')}) is " + (
        f"ambiguous: {options}" if options else "not in the master data"
    )


def _oldest(
    graph: Subgraph,
    imported: Mapping[str, datetime],
    now: datetime,
    fresh_for: timedelta,
    notes: Notes,
) -> datetime | None:
    """How old the figures of this network are: as old as the oldest system that supplies them."""
    systems = {
        i.source_system
        for n in graph.of_type("INVENTORY_LOT", "SHIPMENT", "CUSTOMER_ORDER")
        for i in n.identifiers
    }
    # One export of a system can be younger than another: "sap/stock" and "sap/sales_orders".
    known = {s: at for s, at in sorted(imported.items()) if s.partition("/")[0] in systems}
    for system, as_of in known.items():
        if now - as_of > fresh_for:
            hours = (now - as_of) // timedelta(hours=1)
            age = f"{hours // 24} days" if hours >= 48 else f"{hours} hours"
            notes.assume(f"the figures from '{system}' are {age} old and still hold")
    return min(known.values(), default=None)


def _direct_hits(
    case: DisruptionCase, named: Mapping[GraphNodeId, GraphNode], reach: Subgraph, notes: Notes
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
            and n.properties.get("status") not in OVER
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
                    notes.assume(f"{label_of(node)} is under way, so the failure does not delay it")
    products |= {
        e.target_id for e in reach.edges if e.relation_key == "CARRIES" and e.source_id in shipments
    }
    return shipments, products
