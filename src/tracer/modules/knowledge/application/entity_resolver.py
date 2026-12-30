"""Which entity does this mention mean? ("SUP-001", "PO-1001", "Acme Componnents")

From certain to uncertain, stopping at the first answer that is unambiguous:

    1. the key is an identifier in the system that sent it          -> RESOLVED
    2. the key is an identifier in exactly one other system's data  -> RESOLVED
    3. exactly one entity carries this exact name (normalised)      -> RESOLVED
    4. names that resemble it                                       -> AMBIGUOUS, for a person
    5. nothing                                                      -> UNKNOWN

Similarity alone never resolves anything: it only proposes. Resolution never merges nodes.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from tracer.modules.knowledge.application.canonical import canonical_ids
from tracer.modules.knowledge.application.graph_ports import GraphUnitOfWork, TenantOntologies
from tracer.modules.knowledge.domain.identity import GraphNodeId, normalize_alias
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.shared.identifiers import TenantId

MAX_CANDIDATES: Final = 5
MAX_NAMESAKES: Final = 100


class Certainty(StrEnum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Mention:
    text: str
    type_key: str | None  # subtypes match too: "FACILITY" finds a warehouse; None: any type
    source_system: str | None = None


@dataclass(frozen=True, slots=True)
class Resolution:
    mention: Mention
    certainty: Certainty
    how: str
    candidates: tuple[GraphNode, ...]  # one when resolved, most similar first otherwise

    @property
    def node(self) -> GraphNode | None:
        return self.candidates[0] if self.certainty is Certainty.RESOLVED else None


class EntityResolver:
    def __init__(
        self, unit_of_work: Callable[[], GraphUnitOfWork], ontologies: TenantOntologies
    ) -> None:
        self._unit_of_work = unit_of_work
        self._ontologies = ontologies

    async def resolve(self, tenant_id: TenantId, mention: Mention) -> Resolution:
        ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        wanted = mention.type_key
        types = {k for k in ontology.entity_type_keys if wanted is None or ontology.is_a(k, wanted)}
        async with self._unit_of_work() as uow:
            keyed = await uow.nodes.nodes_for_key(tenant_id, mention.text, types)
            own = [i for system, i in keyed if system == mention.source_system]
            found = await self._load(uow, tenant_id, own or [i for _, i in keyed], types)
            if found:
                return _exact(mention, "identifier", found)

            normalized = normalize_alias(mention.text)
            if not normalized:
                return Resolution(mention, Certainty.UNKNOWN, "no match", ())
            named = await uow.nodes.nodes_for_alias(
                tenant_id, normalized, after=None, limit=MAX_NAMESAKES
            )
            found = await self._load(uow, tenant_id, named, types)
            if len(named) < MAX_NAMESAKES and found:  # a truncated list proves nothing
                return _exact(mention, "name", found)

            similar = await uow.nodes.similar_names(
                tenant_id, normalized, types, limit=MAX_CANDIDATES
            )
            found = await self._load(uow, tenant_id, [i for i, _ in similar], types)
        if found:
            return Resolution(mention, Certainty.AMBIGUOUS, "similar name", found)
        return Resolution(mention, Certainty.UNKNOWN, "no match", ())

    async def _load(
        self,
        uow: GraphUnitOfWork,
        tenant_id: TenantId,
        node_ids: list[GraphNodeId],
        types: Collection[str],
    ) -> tuple[GraphNode, ...]:
        """The canonical nodes, once each, in the given order."""
        canonical = await canonical_ids(uow.nodes, tenant_id, node_ids)
        nodes = await uow.nodes.get_many(tenant_id, set(canonical.values()))
        ordered = dict.fromkeys(canonical[i] for i in node_ids)
        return tuple(nodes[i] for i in ordered if nodes[i].type_key in types)


def _exact(mention: Mention, how: str, found: tuple[GraphNode, ...]) -> Resolution:
    if len(found) == 1:
        return Resolution(mention, Certainty.RESOLVED, how, found)
    return Resolution(mention, Certainty.AMBIGUOUS, f"shared {how}", found[:MAX_CANDIDATES])
