"""Bounded, temporal traversal of the graph.

Breadth-first by level: one set-based query fetches every edge touching the whole frontier, so
the cost is O(nodes + edges) of the subgraph reached and one round trip per level. (A recursive
CTE that carries its path enumerates *paths* instead, which grows exponentially in a graph where
products share suppliers and orders.) Visited nodes are never expanded twice: cycles end.

Merged nodes are transparent: edges stated about a merged node are followed and reported as edges
of the node that stands for it.
"""

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Final

from tracer.modules.knowledge.application.canonical import canonical_ids
from tracer.modules.knowledge.application.graph_ports import EdgeFilter, GraphUnitOfWork
from tracer.modules.knowledge.domain.assertions import (
    BELIEVED,
    Assertion,
    AssertionId,
    AssertionStatus,
    Evidence,
)
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.shared.clock import Clock
from tracer.shared.errors import InvalidValueError
from tracer.shared.identifiers import TenantId

MAX_DEPTH: Final = 8
MAX_EDGES_PER_LEVEL: Final = 2000


class Direction(StrEnum):
    OUT = "out"  # follow the edge from its source to its target
    IN = "in"  # follow it backwards
    BOTH = "both"


@dataclass(frozen=True, slots=True, kw_only=True)
class Walk:
    """Where to start, which relations to follow which way, and as of when."""

    seeds: frozenset[GraphNodeId]
    follow: Mapping[str, Direction] | None = None  # None: every relation, both ways
    max_depth: int = 3
    valid_at: datetime | None = None  # None: now
    known_at: datetime | None = None  # None: as believed now
    statuses: frozenset[AssertionStatus] = BELIEVED

    def __post_init__(self) -> None:
        if not 0 <= self.max_depth <= MAX_DEPTH:
            raise InvalidValueError(f"max_depth must be 0 to {MAX_DEPTH}")


@dataclass(frozen=True, slots=True)
class Subgraph:
    nodes: Mapping[GraphNodeId, GraphNode]
    edges: tuple[Assertion, ...]  # endpoints are canonical nodes
    reached_by: Mapping[GraphNodeId, Assertion | None]  # the first edge that led to each node
    depth: Mapping[GraphNodeId, int]
    truncated: bool  # a level had more edges than may be read: absence proves nothing

    def path_to(self, node_id: GraphNodeId) -> tuple[Assertion, ...]:
        """The edges from a seed to this node, in walking order (a shortest path)."""
        path: list[Assertion] = []
        current = node_id
        while (edge := self.reached_by[current]) is not None:
            path.append(edge)
            current = edge.source_id if edge.target_id == current else edge.target_id
        return tuple(reversed(path))

    def of_type(self, *type_keys: str) -> tuple[GraphNode, ...]:
        return tuple(n for n in self.nodes.values() if n.type_key in type_keys)


class GraphExplorer:
    def __init__(self, unit_of_work: Callable[[], GraphUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def walk(self, tenant_id: TenantId, walk: Walk) -> Subgraph:
        outgoing, incoming = _sides(walk.follow)
        seen = EdgeFilter(
            valid_at=walk.valid_at or self._clock.now(),
            known_at=walk.known_at,
            statuses=walk.statuses,
        )
        edges: dict[AssertionId, Assertion] = {}
        truncated = False
        async with self._unit_of_work() as uow:
            canonical = await canonical_ids(uow.nodes, tenant_id, walk.seeds)
            frontier = set(canonical.values())
            depth = dict.fromkeys(frontier, 0)
            reached_by: dict[GraphNodeId, Assertion | None] = dict.fromkeys(frontier)
            for level in range(1, walk.max_depth + 1):
                if not frontier:
                    break
                members = await uow.nodes.merged_into(tenant_id, frontier)
                found = await uow.assertions.touching(
                    tenant_id, members, outgoing, incoming, seen, limit=MAX_EDGES_PER_LEVEL + 1
                )
                truncated = truncated or len(found) > MAX_EDGES_PER_LEVEL
                found = found[:MAX_EDGES_PER_LEVEL]
                others = {i for e in found for i in (e.source_id, e.target_id)} - members.keys()
                root = members | await canonical_ids(uow.nodes, tenant_id, others)
                reached: set[GraphNodeId] = set()
                for stored in found:
                    source, target = root[stored.source_id], root[stored.target_id]
                    if source == target:  # a relation between two records of one entity
                        continue
                    edge = replace(stored, source_id=source, target_id=target)
                    edges[edge.id] = edge
                    for here, there, allowed in (
                        (edge.source_id, edge.target_id, outgoing),
                        (edge.target_id, edge.source_id, incoming),
                    ):
                        followed = allowed is None or edge.relation_key in allowed
                        if followed and here in frontier and there not in depth:
                            depth[there] = level
                            reached_by[there] = edge
                            reached.add(there)
                frontier = reached
            nodes = await uow.nodes.get_many(tenant_id, depth.keys())
        return Subgraph(nodes, tuple(edges.values()), reached_by, depth, truncated)

    async def browse(
        self, tenant_id: TenantId, type_key: str | None, *, after: GraphNodeId | None, limit: int
    ) -> list[GraphNode]:
        """Entities of one type (or all), in a stable order, one page at a time."""
        async with self._unit_of_work() as uow:
            ids = await uow.nodes.search(tenant_id, type_key, after=after, limit=limit)
            nodes = await uow.nodes.get_many(tenant_id, ids)
        return [nodes[i] for i in ids]

    async def nodes(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNode]:
        async with self._unit_of_work() as uow:
            return await uow.nodes.get_many(tenant_id, node_ids)

    async def count_by_relation(self, tenant_id: TenantId) -> dict[tuple[str, str], int]:
        """How many things of a type have this relation now, finished ones not counted."""
        async with self._unit_of_work() as uow:
            return await uow.assertions.count_by_relation(tenant_id)

    async def count_by_type(self, tenant_id: TenantId) -> dict[str, int]:
        async with self._unit_of_work() as uow:
            return await uow.nodes.count_by_type(tenant_id)

    async def evidence(
        self, tenant_id: TenantId, assertion_ids: Collection[AssertionId]
    ) -> dict[AssertionId, tuple[Evidence, ...]]:
        """Why these edges are believed."""
        async with self._unit_of_work() as uow:
            return await uow.assertions.evidence_for(tenant_id, assertion_ids)


def _sides(
    follow: Mapping[str, Direction] | None,
) -> tuple[Collection[str] | None, Collection[str] | None]:
    if follow is None:
        return None, None
    return (
        {r for r, d in follow.items() if d in (Direction.OUT, Direction.BOTH)},
        {r for r, d in follow.items() if d in (Direction.IN, Direction.BOTH)},
    )
