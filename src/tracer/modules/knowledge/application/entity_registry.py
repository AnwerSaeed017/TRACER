"""Use cases for canonical graph entities: register, look up, describe, merge, unmerge.

Registering is get-or-create by external identity (N8):
    1. resolve the tenant's current ontology (before the transaction: no lock held meanwhile)
    2. look up every given identifier; the ones already known must all lead to one canonical
       node -> return it, assigning it the identifiers it does not carry yet
    3. none known -> create the node; the identifier primary key decides a race, and the loser
       retries once, which finds the winner's node instead of creating a duplicate
A node without identifiers has no idempotency key, so registering it always creates.

Lookups by identifier or alias answer with *canonical* nodes (merge chains followed). An alias
lookup returns every candidate: choosing between them is entity resolution (M3.5), never here.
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
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.clock import Clock
from tracer.shared.errors import BusinessRuleError, ConcurrencyConflictError, NotFoundError
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

MAX_MERGE_CHAIN: Final = 32


@dataclass(frozen=True, slots=True)
class RegisterResult:
    node: GraphNode
    created: bool  # False: an existing node already carried one of the identifiers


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
        """Merge ``node_id`` into ``into``. Both rows are locked, in id order, for the length of
        this short transaction: two opposite merges (A into B, B into A) cannot both succeed and
        form a cycle, and the second waits instead of deadlocking."""
        if node_id == into:
            raise BusinessRuleError("a node cannot be merged into itself")
        async with self._unit_of_work() as uow:
            locked = {}
            for current in sorted((node_id, into), key=lambda i: i.value):
                locked[current] = await self._require(uow, tenant_id, current, lock=True)
            node, survivor = locked[node_id], locked[into]
            node.merge_into(
                survivor, by=by, reason=reason, evidence_ids=evidence_ids, clock=self._clock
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
            return await self._canonical(uow, tenant_id, node_id)

    async def find_by_identifier(
        self, tenant_id: TenantId, type_key: str, identifier: ExternalIdentifier
    ) -> GraphNode | None:
        async with self._unit_of_work() as uow:
            node_id = await uow.nodes.node_for_identifier(tenant_id, type_key, identifier)
            return None if node_id is None else await self._canonical(uow, tenant_id, node_id)

    async def find_by_alias(self, tenant_id: TenantId, text: str) -> list[GraphNode]:
        """Every canonical node known by this name (compared normalised). Several candidates
        is a normal answer; an empty list means nothing carries it."""
        normalized = normalize_alias(text)
        if not normalized:
            return []
        async with self._unit_of_work() as uow:
            candidates: dict[GraphNodeId, GraphNode] = {}
            for node_id in await uow.nodes.nodes_for_alias(tenant_id, normalized):
                node = await self._canonical(uow, tenant_id, node_id)
                candidates.setdefault(node.id, node)
            return list(candidates.values())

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
            found = await self._existing_for(uow, tenant_id, type_key, identifiers)
            if found is None:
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
            existing, known = found
            # ``known`` may name merged nodes in the chain: those keys stay where they are.
            for identifier in sorted(identifiers - known, key=str):
                existing.assign_identifier(identifier, self._clock)
            await uow.nodes.update(existing)  # a no-op when nothing was missing
            await uow.commit()
            return RegisterResult(existing, created=False)

    async def _existing_for(
        self,
        uow: GraphUnitOfWork,
        tenant_id: TenantId,
        type_key: str,
        identifiers: frozenset[ExternalIdentifier],
    ) -> tuple[GraphNode, frozenset[ExternalIdentifier]] | None:
        """The one canonical node the known identifiers lead to, with the identifiers that are
        known (to it or to nodes merged into it); None if none is known."""
        found: dict[GraphNodeId, GraphNode] = {}
        known: set[ExternalIdentifier] = set()
        for identifier in sorted(identifiers, key=str):
            node_id = await uow.nodes.node_for_identifier(tenant_id, type_key, identifier)
            if node_id is not None:
                known.add(identifier)
                node = await self._canonical(uow, tenant_id, node_id)
                found.setdefault(node.id, node)
        if len(found) > 1:
            raise IdentifierTakenError(type_key, known)
        if not found:
            return None
        return next(iter(found.values())), frozenset(known)

    async def _canonical(
        self, uow: GraphUnitOfWork, tenant_id: TenantId, node_id: GraphNodeId
    ) -> GraphNode:
        node = await self._require(uow, tenant_id, node_id)
        seen = {node.id}
        while node.merged_into is not None:
            if len(seen) > MAX_MERGE_CHAIN or node.merged_into in seen:
                raise BusinessRuleError(
                    f"the merge chain from node {node_id} is cyclic or longer than "
                    f"{MAX_MERGE_CHAIN}; it needs to be repaired by hand"
                )
            node = await self._require(uow, tenant_id, node.merged_into)
            seen.add(node.id)
        return node

    @staticmethod
    async def _require(
        uow: GraphUnitOfWork, tenant_id: TenantId, node_id: GraphNodeId, *, lock: bool = False
    ) -> GraphNode:
        node = await uow.nodes.get(tenant_id, node_id, lock=lock)
        if node is None:
            raise NotFoundError(f"graph node {node_id} does not exist")
        return node
