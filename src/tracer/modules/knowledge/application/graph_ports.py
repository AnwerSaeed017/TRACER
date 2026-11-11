"""What the graph use cases need from storage. Adapters implement these."""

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

    async def node_for_identifier(
        self, tenant_id: TenantId, type_key: str, identifier: ExternalIdentifier
    ) -> GraphNodeId | None: ...

    async def nodes_for_alias(self, tenant_id: TenantId, normalized: str) -> list[GraphNodeId]:
        """Every node carrying this alias: several is a normal, ambiguous answer."""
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
