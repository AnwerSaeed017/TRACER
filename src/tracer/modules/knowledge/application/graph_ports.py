"""What the graph use cases need from storage. Adapters implement these.

Three kinds of read, kept apart so a lookup never loads more than it needs:
- *matching*: which node ids carry an identifier or alias (ids only);
- *identity*: where those ids point (``merged_into`` only), asked for many ids at once;
- *aggregates*: whole nodes, loaded in one batch once the ids are known.
"""

from collections.abc import Collection
from types import TracebackType
from typing import Protocol, Self

from tracer.modules.knowledge.domain.identity import ExternalIdentifier, GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.identifiers import TenantId


class TenantOntologies(Protocol):
    """The ontology a tenant's graph writes are validated against (its current one)."""

    async def resolve_for_tenant(self, tenant_id: TenantId) -> ResolvedOntology: ...


class GraphNodeRepository(Protocol):
    async def get(
        self, tenant_id: TenantId, node_id: GraphNodeId, *, lock: bool = False
    ) -> GraphNode | None:
        """The node exactly as stored (merged or not), or None if it is not this tenant's.
        ``lock`` holds its row until the transaction ends (used by merges)."""
        ...

    async def get_many(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNode]:
        """Whole nodes for these ids, in a fixed number of queries. Unknown ids are absent."""
        ...

    async def merge_targets(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNodeId | None]:
        """Each node's ``merged_into`` (None when canonical), in one query. Unknown ids are
        absent."""
        ...

    async def descendant_depth(self, tenant_id: TenantId, node_id: GraphNodeId, limit: int) -> int:
        """The longest chain of nodes merged into ``node_id`` (0 if none). Stops counting once
        it passes ``limit``, so corrupt data (a cycle) cannot make it run forever."""
        ...

    async def nodes_for_identifiers(
        self, tenant_id: TenantId, type_key: str, identifiers: Collection[ExternalIdentifier]
    ) -> dict[ExternalIdentifier, GraphNodeId]:
        """The node each known identifier names. Unknown identifiers are absent."""
        ...

    async def nodes_for_alias(
        self, tenant_id: TenantId, normalized: str, *, after: GraphNodeId | None, limit: int
    ) -> list[GraphNodeId]:
        """Nodes carrying this alias, ordered by id, starting after ``after`` (keyset)."""
        ...

    async def add(self, node: GraphNode) -> None:
        """Raises IdentifierTakenError if one of its identifiers already names another node."""
        ...

    async def update(self, node: GraphNode) -> None:
        """Raises ConcurrencyConflictError on a stale version, IdentifierTakenError as above."""
        ...


class GraphUnitOfWork(Protocol):
    @property
    def nodes(self) -> GraphNodeRepository: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...
