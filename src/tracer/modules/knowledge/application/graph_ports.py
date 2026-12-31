"""What the graph use cases need from storage. Adapters implement these.

Three kinds of read, kept apart so a lookup never loads more than it needs:
- *matching*: which node ids carry an identifier or alias (ids only);
- *identity*: where those ids point (``merged_into`` only), asked for many ids at once;
- *aggregates*: whole nodes, loaded in one batch once the ids are known.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Final, Protocol, Self

from tracer.modules.knowledge.domain.assertions import (
    Assertion,
    AssertionId,
    AssertionStatus,
    Evidence,
)
from tracer.modules.knowledge.domain.identity import ExternalIdentifier, GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.identifiers import TenantId

BATCH_SIZE: Final = 500  # things or facts per transaction of an import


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

    async def nodes_for_key(
        self, tenant_id: TenantId, external_key: str, type_keys: Collection[str]
    ) -> list[tuple[str, GraphNodeId]]:
        """Nodes any source system calls by this key, as (source system, node) pairs."""
        ...

    async def count_by_type(self, tenant_id: TenantId) -> dict[str, int]:
        """How many entities there are of each type (duplicates that were merged not counted)."""
        ...

    async def nodes_called(
        self, tenant_id: TenantId, keys: Collection[str], names: Collection[str]
    ) -> list[tuple[str, str, GraphNodeId, str]]:
        """Everything with one of these keys (in any system) or normalised names, as
        (the key or name that matched, type, node, one of the node's keys)."""
        ...

    async def nodes_for_alias(
        self, tenant_id: TenantId, normalized: str, *, after: GraphNodeId | None, limit: int
    ) -> list[GraphNodeId]:
        """Nodes carrying this alias, ordered by id, starting after ``after`` (keyset)."""
        ...

    async def similar_names(
        self, tenant_id: TenantId, normalized: str, type_keys: Collection[str], *, limit: int
    ) -> list[tuple[GraphNodeId, float]]:
        """Nodes whose alias resembles this text, most similar first, with the similarity."""
        ...

    async def merged_into(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNodeId]:
        """Every node these canonical nodes stand for (themselves included), mapped to the
        canonical one. One query per merge level."""
        ...

    async def search(
        self, tenant_id: TenantId, type_key: str | None, *, after: GraphNodeId | None, limit: int
    ) -> list[GraphNodeId]:
        """Canonical nodes, optionally of one type, ordered by id (keyset pages)."""
        ...

    async def add(self, node: GraphNode) -> None:
        """Raises IdentifierTakenError if one of its identifiers already names another node."""
        ...

    async def save_many(self, created: Sequence[GraphNode], changed: Sequence[GraphNode]) -> None:
        """Like ``add`` and ``update`` in a fixed number of statements. The changed ones may have
        a new description and new aliases, nothing else."""
        ...

    async def known_to(
        self, tenant_id: TenantId, source_system: str, type_key: str
    ) -> dict[str, GraphNodeId]:
        """Every thing of this type the system has a key for."""
        ...

    async def update(self, node: GraphNode) -> None:
        """Raises ConcurrencyConflictError on a stale version, IdentifierTakenError as above."""
        ...


@dataclass(frozen=True, slots=True, kw_only=True)
class EdgeFilter:
    """Which assertions a read sees: true in the world at ``valid_at``, as believed at
    ``known_at`` (None: as believed now), with one of these statuses."""

    valid_at: datetime
    known_at: datetime | None
    statuses: frozenset[AssertionStatus]


class AssertionRepository(Protocol):
    async def get(self, tenant_id: TenantId, assertion_id: AssertionId) -> Assertion | None:
        """Locks the row: every caller goes on to close it."""
        ...

    async def current(
        self,
        tenant_id: TenantId,
        relation_keys: Collection[str],
        sources: Collection[GraphNodeId],
        targets: Collection[GraphNodeId],
    ) -> list[Assertion]:
        """The current, not retracted assertions from these to these nodes. Locked until commit:
        the caller may close them."""
        ...

    async def get_many(
        self, tenant_id: TenantId, assertion_ids: Collection[AssertionId]
    ) -> list[Assertion]:
        """These assertions, locked until commit. Unknown ids are absent."""
        ...

    async def stated_by(
        self, tenant_id: TenantId, source_system: str, source_type: str, relations: Collection[str]
    ) -> list[tuple[AssertionId, str, str, str]]:
        """What is believed between things this system knows, starting at this type of thing, as
        (assertion, relation, key it starts at, key it leads to)."""
        ...

    async def replace(
        self,
        close: Sequence[Assertion],
        add: Sequence[tuple[Assertion, Sequence[Evidence]]],
        *,
        at: datetime,
    ) -> None:
        """End belief in ``close`` and store ``add``; each added version also inherits the
        evidence of the one it supersedes. Raises ConcurrencyConflictError when another writer
        changed the same fact first (the database's exclusion constraint decides)."""
        ...

    async def add_evidence(
        self, evidence: Sequence[tuple[Assertion, Sequence[Evidence]]], *, at: datetime
    ) -> None: ...

    async def evidence_for(
        self, tenant_id: TenantId, assertion_ids: Collection[AssertionId]
    ) -> dict[AssertionId, tuple[Evidence, ...]]: ...

    async def touching(
        self,
        tenant_id: TenantId,
        node_ids: Collection[GraphNodeId],
        outgoing: Collection[str] | None,
        incoming: Collection[str] | None,
        seen: EdgeFilter,
        *,
        limit: int,
    ) -> list[Assertion]:
        """Edges leaving (relation in ``outgoing``) or entering (in ``incoming``) these nodes;
        None means every relation. Runs under a statement timeout."""
        ...

    async def count_by_relation(self, tenant_id: TenantId) -> dict[tuple[str, str], int]:
        """How many things of a type have this relation now: (type, relation) -> things."""
        ...

    async def history(self, assertion: Assertion, *, limit: int) -> list[Assertion]:
        """Every recorded version of the same fact, newest belief first."""
        ...


class GraphUnitOfWork(Protocol):
    @property
    def nodes(self) -> GraphNodeRepository: ...

    @property
    def assertions(self) -> AssertionRepository: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...
