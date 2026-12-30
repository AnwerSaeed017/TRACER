"""Use cases for canonical graph entities: register, look up, describe, merge, unmerge.

Registering is get-or-create by external identity (N8):
    1. resolve the tenant's current ontology (before the transaction: no lock held meanwhile)
    2. look up the given identifiers (one query); the known ones must all lead to one canonical
       node -> return it, attaching the identifiers nobody carries yet. Its description (display
       name, properties, aliases) is *not* changed: that is an explicit change_properties.
    3. none known -> create the node; the identifier primary key decides a race, and the loser
       retries once, which finds the winner's node instead of creating a duplicate
A node without identifiers has no idempotency key, so registering it always creates.

Lookups answer with *canonical* nodes. Canonical ids are resolved for many nodes at once, one
query per merge level (pointer only), and whole nodes are loaded once, in one batch, after
de-duplication. An alias lookup is bounded and paged, says whether it is complete, and keeps
the matching node ids for provenance; choosing between candidates is M3.5, never here.

Merge depth (no node more than MAX_MERGE_DEPTH merges from its canonical node). Why locking
the two merged nodes is enough, without a tenant-wide merge lock:
- only a merge lengthens chains, and merging S into survivor T lengthens exactly the chains in
  S's tree (S and the nodes merged into it), by one; T is active, so canonical, depth 0;
- a tree grows only by merges *into its root* (a survivor must be active, and the root is the
  only active node of its tree), and every such merge locks that root;
- unmerging only shortens chains.
So "merge S" holds S's lock while it measures S's tree (after taking the lock, so it sees every
committed change) and no concurrent operation can deepen that tree until it commits.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from tracer.modules.knowledge.application.graph_ports import GraphUnitOfWork, TenantOntologies
from tracer.modules.knowledge.domain.identity import (
    Alias,
    ExternalIdentifier,
    GraphNodeId,
    IdentifierTakenError,
    normalize_alias,
)
from tracer.modules.knowledge.domain.nodes import MAX_MERGE_DEPTH, GraphNode
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.clock import Clock
from tracer.shared.errors import (
    BusinessRuleError,
    ConcurrencyConflictError,
    InvalidValueError,
    NotFoundError,
)
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

DEFAULT_ALIAS_CANDIDATES: Final = 20
MAX_ALIAS_CANDIDATES: Final = 100


@dataclass(frozen=True, slots=True)
class RegisterResult:
    node: GraphNode
    created: bool
    # Identifiers attached to an existing node by this call (empty when created or unchanged).
    assigned_identifiers: frozenset[ExternalIdentifier] = frozenset()

    @property
    def description_applied(self) -> bool:
        """Whether the given display name, properties and aliases were stored. Only on creation:
        an existing node keeps its description (use change_properties / add_alias)."""
        return self.created


@dataclass(frozen=True, slots=True)
class AliasCandidate:
    node: GraphNode  # canonical
    matched_node_ids: frozenset[GraphNodeId]  # the nodes that actually carry the alias


@dataclass(frozen=True, slots=True)
class AliasLookup:
    """One page of candidates. Pages are cut on matching node ids, so a canonical node can
    appear on two pages (with different matched ids); group by ``node.id`` when combining."""

    candidates: tuple[AliasCandidate, ...]
    has_more: bool
    next_after: GraphNodeId | None  # pass as ``after`` for the next page
    first_page: bool

    @property
    def complete(self) -> bool:
        """True only if this page is every candidate there is."""
        return self.first_page and not self.has_more

    @property
    def unique(self) -> GraphNode | None:
        """The one canonical node this alias names, or None. Never claimed from a partial
        result: one candidate on a truncated page proves nothing."""
        if self.complete and len(self.candidates) == 1:
            return self.candidates[0].node
        return None


class EntityRegistry:
    def __init__(
        self,
        unit_of_work: Callable[[], GraphUnitOfWork],
        ontologies: TenantOntologies,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._ontologies = ontologies
        self._clock = clock

    # --------------------------------------------------------------- commands

    async def register(
        self,
        tenant_id: TenantId,
        *,
        type_key: str,
        display_name: str,
        properties: Mapping[str, object],
        identifiers: Iterable[ExternalIdentifier] = (),
        aliases: Iterable[Alias] = (),
    ) -> RegisterResult:
        ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        wanted_identifiers = frozenset(identifiers)
        wanted_aliases = frozenset(aliases)
        try:
            return await self._register_once(
                tenant_id, type_key, display_name, properties, wanted_identifiers,
                wanted_aliases, ontology,
            )  # fmt: skip
        except (IdentifierTakenError, ConcurrencyConflictError):
            if not wanted_identifiers:
                raise
            # Lost a race for one of the identifiers: the winner's node is now visible.
            return await self._register_once(
                tenant_id, type_key, display_name, properties, wanted_identifiers,
                wanted_aliases, ontology,
            )  # fmt: skip

    async def change_properties(
        self,
        tenant_id: TenantId,
        node_id: GraphNodeId,
        properties: Mapping[str, object],
        *,
        display_name: str | None = None,
    ) -> GraphNode:
        ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        async with self._unit_of_work() as uow:
            node = await self._require(uow, tenant_id, node_id)
            node.change_properties(
                properties, ontology=ontology, clock=self._clock, display_name=display_name
            )
            await uow.nodes.update(node)
            await uow.commit()
        return node

    async def assign_identifier(
        self, tenant_id: TenantId, node_id: GraphNodeId, identifier: ExternalIdentifier
    ) -> GraphNode:
        async with self._unit_of_work() as uow:
            node = await self._require(uow, tenant_id, node_id)
            node.assign_identifier(identifier, self._clock)
            await uow.nodes.update(node)
            await uow.commit()
        return node

    async def add_alias(self, tenant_id: TenantId, node_id: GraphNodeId, alias: Alias) -> GraphNode:
        async with self._unit_of_work() as uow:
            node = await self._require(uow, tenant_id, node_id)
            node.add_alias(alias, self._clock)
            await uow.nodes.update(node)
            await uow.commit()
        return node

    async def merge(
        self,
        tenant_id: TenantId,
        node_id: GraphNodeId,
        *,
        into: GraphNodeId,
        by: UserId,
        reason: str,
        evidence_ids: Iterable[EvidenceId],
    ) -> GraphNode:
        """Merge ``node_id`` into ``into``. Both rows are locked, in id order (no deadlock), for
        this short transaction; the depth of ``node_id``'s tree is measured after the locks are
        held (see the module docstring for why that is sufficient)."""
        if node_id == into:
            raise BusinessRuleError("a node cannot be merged into itself")
        async with self._unit_of_work() as uow:
            locked = {}
            for current in sorted((node_id, into), key=lambda i: i.value):
                locked[current] = await self._require(uow, tenant_id, current, lock=True)
            node, survivor = locked[node_id], locked[into]
            depth = await uow.nodes.descendant_depth(tenant_id, node_id, MAX_MERGE_DEPTH)
            node.merge_into(
                survivor,
                by=by,
                reason=reason,
                evidence_ids=evidence_ids,
                descendant_depth=depth,
                clock=self._clock,
            )
            await uow.nodes.update(node)
            await uow.commit()
        return node

    async def unmerge(
        self, tenant_id: TenantId, node_id: GraphNodeId, *, by: UserId, reason: str
    ) -> GraphNode:
        async with self._unit_of_work() as uow:
            node = await self._require(uow, tenant_id, node_id)
            node.unmerge(by=by, reason=reason, clock=self._clock)
            await uow.nodes.update(node)
            await uow.commit()
        return node

    # ---------------------------------------------------------------- queries

    async def get(self, tenant_id: TenantId, node_id: GraphNodeId) -> GraphNode:
        """The node exactly as stored, merged or not."""
        async with self._unit_of_work() as uow:
            return await self._require(uow, tenant_id, node_id)

    async def canonical(self, tenant_id: TenantId, node_id: GraphNodeId) -> GraphNode:
        """The node that currently stands for ``node_id``: itself, or the end of its merges."""
        async with self._unit_of_work() as uow:
            canonical_id = (await self._canonical_ids(uow, tenant_id, {node_id}))[node_id]
            return await self._require(uow, tenant_id, canonical_id)

    async def find_by_identifier(
        self, tenant_id: TenantId, type_key: str, identifier: ExternalIdentifier
    ) -> GraphNode | None:
        async with self._unit_of_work() as uow:
            found = await uow.nodes.nodes_for_identifiers(tenant_id, type_key, [identifier])
            node_id = found.get(identifier)
            if node_id is None:
                return None
            canonical_id = (await self._canonical_ids(uow, tenant_id, {node_id}))[node_id]
            return await self._require(uow, tenant_id, canonical_id)

    async def find_by_alias(
        self,
        tenant_id: TenantId,
        text: str,
        *,
        limit: int = DEFAULT_ALIAS_CANDIDATES,
        after: GraphNodeId | None = None,
    ) -> AliasLookup:
        """Canonical nodes known by this name (compared normalised), at most ``limit`` matching
        nodes per page. Several candidates is a normal answer; check ``complete`` before
        concluding anything from how many there are."""
        if isinstance(limit, bool) or not 1 <= limit <= MAX_ALIAS_CANDIDATES:
            raise InvalidValueError(f"limit must be 1 to {MAX_ALIAS_CANDIDATES}")
        normalized = normalize_alias(text)
        if not normalized:
            return AliasLookup((), has_more=False, next_after=None, first_page=after is None)
        async with self._unit_of_work() as uow:
            matched = await uow.nodes.nodes_for_alias(
                tenant_id, normalized, after=after, limit=limit + 1
            )
            has_more = len(matched) > limit
            matched = matched[:limit]
            canonical_ids = await self._canonical_ids(uow, tenant_id, set(matched))
            nodes = await uow.nodes.get_many(tenant_id, set(canonical_ids.values()))
        grouped: dict[GraphNodeId, set[GraphNodeId]] = {}
        for node_id in matched:  # keeps the deterministic (id) order of first appearance
            grouped.setdefault(canonical_ids[node_id], set()).add(node_id)
        return AliasLookup(
            tuple(AliasCandidate(nodes[c], frozenset(ids)) for c, ids in grouped.items()),
            has_more=has_more,
            next_after=matched[-1] if has_more else None,
            first_page=after is None,
        )

    # ---------------------------------------------------------------- helpers

    async def _register_once(
        self,
        tenant_id: TenantId,
        type_key: str,
        display_name: str,
        properties: Mapping[str, object],
        identifiers: frozenset[ExternalIdentifier],
        aliases: frozenset[Alias],
        ontology: ResolvedOntology,
    ) -> RegisterResult:
        async with self._unit_of_work() as uow:
            known = await uow.nodes.nodes_for_identifiers(tenant_id, type_key, identifiers)
            if not known:
                node = GraphNode.create(
                    tenant_id=tenant_id,
                    type_key=type_key,
                    display_name=display_name,
                    properties=properties,
                    ontology=ontology,
                    clock=self._clock,
                    identifiers=identifiers,
                    aliases=aliases,
                )
                await uow.nodes.add(node)
                await uow.commit()
                return RegisterResult(node, created=True)
            canonical_ids = await self._canonical_ids(uow, tenant_id, set(known.values()))
            if len(set(canonical_ids.values())) > 1:
                raise IdentifierTakenError(type_key, known)
            existing = await self._require(uow, tenant_id, next(iter(canonical_ids.values())))
            # Keys known through a node merged into this one stay where they are.
            missing = identifiers - known.keys()
            for identifier in sorted(missing, key=str):
                existing.assign_identifier(identifier, self._clock)
            await uow.nodes.update(existing)  # a no-op when nothing was missing
            await uow.commit()
            return RegisterResult(existing, created=False, assigned_identifiers=missing)

    async def _canonical_ids(
        self, uow: GraphUnitOfWork, tenant_id: TenantId, node_ids: set[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNodeId]:
        """Each id's canonical id. One pointer query per merge level for all ids together, so
        the cost depends on chain depth, not on how many ids are resolved."""
        position = {node_id: node_id for node_id in node_ids}
        visited = {node_id: {node_id} for node_id in node_ids}
        pending = set(node_ids)
        for _ in range(MAX_MERGE_DEPTH + 1):
            if not pending:
                return position
            pointers = await uow.nodes.merge_targets(tenant_id, {position[i] for i in pending})
            moved = set()
            for start in pending:
                current = position[start]
                if current not in pointers:
                    raise NotFoundError(f"graph node {current} does not exist")
                target = pointers[current]
                if target is None:
                    continue
                if target in visited[start]:
                    raise BusinessRuleError(
                        f"the merge chain from node {start} is cyclic; it needs repair by hand"
                    )
                visited[start].add(target)
                position[start] = target
                moved.add(start)
            pending = moved
        if not pending:  # the last hop allowed reached a canonical node
            return position
        raise BusinessRuleError(
            f"the merge chain from node {next(iter(pending))} is longer than {MAX_MERGE_DEPTH}; "
            "it needs repair by hand"
        )

    @staticmethod
    async def _require(
        uow: GraphUnitOfWork, tenant_id: TenantId, node_id: GraphNodeId, *, lock: bool = False
    ) -> GraphNode:
        node = await uow.nodes.get(tenant_id, node_id, lock=lock)
        if node is None:
            raise NotFoundError(f"graph node {node_id} does not exist")
        return node
