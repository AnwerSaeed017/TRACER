"""PostgreSQL repository for GraphNode.

A node is stored as one ``graph_nodes`` row plus its link rows (identifiers, aliases, merge
records). Mapping is explicit; saving also writes pending events to the outbox in the same
session, exactly like the supply-chain repository.

Identity is decided by the database, not by a check-then-insert: identifier rows are written
with ``INSERT ... ON CONFLICT DO NOTHING RETURNING``. A key that comes back missing is already
someone else's, and a concurrent writer of the same key waits for the first to commit and then
sees the conflict. ``update`` runs its version-checked UPDATE first; that locks the node row, so
comparing the stored link rows with the aggregate afterwards cannot race another writer.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tracer.modules.knowledge.adapters.persistence.graph_models import (
    GraphNodeAliasRecord,
    GraphNodeIdentifierRecord,
    GraphNodeMergeRecord,
    GraphNodeRecord,
)
from tracer.modules.knowledge.domain.identity import (
    Alias,
    ExternalIdentifier,
    GraphNodeId,
    IdentifierTakenError,
    MergeRecord,
)
from tracer.modules.knowledge.domain.nodes import GraphNode, NodeStatus
from tracer.modules.knowledge.domain.ontology import OntologyPackageId
from tracer.platform.messaging.outbox import OutboxWriter
from tracer.shared.aggregate import AggregateRoot
from tracer.shared.errors import ConcurrencyConflictError
from tracer.shared.identifiers import EvidenceId, TenantId, UserId


class SqlAlchemyGraphNodeRepository:
    def __init__(
        self,
        session: AsyncSession,
        outbox: OutboxWriter,
        track: Callable[[AggregateRoot], None],
    ) -> None:
        self._session = session
        self._outbox = outbox
        self._track = track

    # ------------------------------------------------------------------ reads

    async def get(
        self, tenant_id: TenantId, node_id: GraphNodeId, *, lock: bool = False
    ) -> GraphNode | None:
        statement = select(GraphNodeRecord).where(
            GraphNodeRecord.id == node_id.value, GraphNodeRecord.tenant_id == tenant_id.value
        )
        if lock:
            statement = statement.with_for_update()
        record = await self._session.scalar(statement)
        return None if record is None else await self._load(record)

    async def node_for_identifier(
        self, tenant_id: TenantId, type_key: str, identifier: ExternalIdentifier
    ) -> GraphNodeId | None:
        node_id = await self._session.scalar(
            select(GraphNodeIdentifierRecord.node_id).where(
                GraphNodeIdentifierRecord.tenant_id == tenant_id.value,
                GraphNodeIdentifierRecord.source_system == identifier.source_system,
                GraphNodeIdentifierRecord.type_key == type_key,
                GraphNodeIdentifierRecord.external_key == identifier.external_key,
            )
        )
        return None if node_id is None else GraphNodeId(node_id)

    async def nodes_for_alias(self, tenant_id: TenantId, normalized: str) -> list[GraphNodeId]:
        rows = await self._session.scalars(
            select(GraphNodeAliasRecord.node_id)
            .where(
                GraphNodeAliasRecord.tenant_id == tenant_id.value,
                GraphNodeAliasRecord.normalized == normalized,
            )
            .distinct()
            .order_by(GraphNodeAliasRecord.node_id)
        )
        return [GraphNodeId(node_id) for node_id in rows]

    # ----------------------------------------------------------------- writes

    async def add(self, node: GraphNode) -> None:
        events = node.pending_events
        self._session.add(GraphNodeRecord(**_node_columns(node, node.version + len(events))))
        await self._session.flush()  # the node row must exist before rows that reference it
        await self._insert_identifiers(node, node.identifiers)
        self._session.add_all(_alias_rows(node, node.aliases))
        self._session.add_all(_merge_row(node, m) for m in node.merges)
        self._append_events(node, node.version + 1)

    async def update(self, node: GraphNode) -> None:
        expected_version = node.version
        events = node.pending_events
        if not events:
            return  # nothing happened, nothing to save
        columns = _node_columns(node, expected_version + len(events))
        del columns["id"], columns["tenant_id"], columns["created_at"]
        result = await self._session.execute(
            update(GraphNodeRecord)
            .where(
                GraphNodeRecord.id == node.id.value,
                GraphNodeRecord.tenant_id == node.tenant_id.value,
                GraphNodeRecord.version == expected_version,
            )
            .values(**columns)
            .execution_options(synchronize_session=False)
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            raise ConcurrencyConflictError(node.AGGREGATE_TYPE, str(node.id), expected_version)

        stored = await self._load_links(node.tenant_id.value, node.id.value)
        await self._insert_identifiers(node, node.identifiers - stored.identifiers)
        self._session.add_all(_alias_rows(node, node.aliases - stored.aliases))
        stored_merges = {m.sequence: m for m in stored.merges}
        for merge in node.merges:
            before = stored_merges.get(merge.sequence)
            if before is None:
                self._session.add(_merge_row(node, merge))
            elif merge.reversed and not before.reversed:
                await self._stamp_reversal(node, merge)
        self._append_events(node, expected_version + 1)

    # ---------------------------------------------------------------- helpers

    async def _insert_identifiers(
        self, node: GraphNode, identifiers: Iterable[ExternalIdentifier]
    ) -> None:
        wanted = set(identifiers)
        if not wanted:
            return
        assigned_at = node.pending_events[-1].occurred_at if node.pending_events else None
        statement = (
            insert(GraphNodeIdentifierRecord)
            .values(
                [
                    {
                        "tenant_id": node.tenant_id.value,
                        "source_system": i.source_system,
                        "type_key": node.type_key,
                        "external_key": i.external_key,
                        "node_id": node.id.value,
                        "assigned_at": assigned_at or node.created_at,
                    }
                    for i in sorted(wanted, key=str)  # stable order: no lock-order deadlocks
                ]
            )
            .on_conflict_do_nothing()
            .returning(
                GraphNodeIdentifierRecord.source_system, GraphNodeIdentifierRecord.external_key
            )
        )
        inserted = {ExternalIdentifier(s, k) for s, k in await self._session.execute(statement)}
        taken = wanted - inserted
        if taken:
            raise IdentifierTakenError(node.type_key, taken)

    async def _stamp_reversal(self, node: GraphNode, merge: MergeRecord) -> None:
        result = await self._session.execute(
            update(GraphNodeMergeRecord)
            .where(
                GraphNodeMergeRecord.node_id == node.id.value,
                GraphNodeMergeRecord.tenant_id == node.tenant_id.value,
                GraphNodeMergeRecord.sequence == merge.sequence,
                GraphNodeMergeRecord.reversed_at.is_(None),
            )
            .values(
                reversed_by=merge.reversed_by.value if merge.reversed_by else None,
                reversal_reason=merge.reversal_reason,
                reversed_at=merge.reversed_at,
            )
            .execution_options(synchronize_session=False)
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            raise ConcurrencyConflictError(node.AGGREGATE_TYPE, str(node.id), node.version)

    def _append_events(self, node: GraphNode, first_version: int) -> None:
        self._outbox.append(
            aggregate_type=node.AGGREGATE_TYPE,
            aggregate_id=node.id.value,
            first_version=first_version,
            events=node.pending_events,
        )
        self._track(node)

    async def _load(self, record: GraphNodeRecord) -> GraphNode:
        links = await self._load_links(record.tenant_id, record.id)
        return GraphNode(
            node_id=GraphNodeId(record.id),
            tenant_id=TenantId(record.tenant_id),
            type_key=record.type_key,
            display_name=record.display_name,
            properties=record.properties,
            validated_under=OntologyPackageId(record.validated_under),
            status=NodeStatus(record.status),
            merged_into=None if record.merged_into is None else GraphNodeId(record.merged_into),
            identifiers=links.identifiers,
            aliases=links.aliases,
            merges=links.merges,
            created_at=record.created_at,
            version=record.version,
        )

    async def _load_links(self, tenant_id: UUID, node_id: UUID) -> "_Links":
        identifiers = await self._session.execute(
            select(
                GraphNodeIdentifierRecord.source_system, GraphNodeIdentifierRecord.external_key
            ).where(
                GraphNodeIdentifierRecord.tenant_id == tenant_id,
                GraphNodeIdentifierRecord.node_id == node_id,
            )
        )
        aliases = await self._session.scalars(
            select(GraphNodeAliasRecord.alias).where(
                GraphNodeAliasRecord.tenant_id == tenant_id, GraphNodeAliasRecord.node_id == node_id
            )
        )
        merges = await self._session.scalars(
            select(GraphNodeMergeRecord)
            .where(
                GraphNodeMergeRecord.tenant_id == tenant_id,
                GraphNodeMergeRecord.node_id == node_id,
            )
            .order_by(GraphNodeMergeRecord.sequence)
        )
        return _Links(
            identifiers=frozenset(ExternalIdentifier(s, k) for s, k in identifiers),
            aliases=frozenset(Alias(text) for text in aliases),
            merges=tuple(_merge_from_row(row) for row in merges),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Links:
    identifiers: frozenset[ExternalIdentifier]
    aliases: frozenset[Alias]
    merges: tuple[MergeRecord, ...]


# ---------------------------------------------------------------------- mapping


def _node_columns(node: GraphNode, version: int) -> dict[str, Any]:
    """Row values for ``node`` as it will be once its pending events are committed."""
    return {
        "id": node.id.value,
        "tenant_id": node.tenant_id.value,
        "type_key": node.type_key,
        "display_name": node.display_name,
        "properties": dict(node.properties),
        "validated_under": node.validated_under.value,
        "status": node.status.value,
        "merged_into": None if node.merged_into is None else node.merged_into.value,
        "created_at": node.created_at,
        "version": version,
    }


def _alias_rows(node: GraphNode, aliases: Iterable[Alias]) -> list[GraphNodeAliasRecord]:
    added_at = node.pending_events[-1].occurred_at if node.pending_events else node.created_at
    return [
        GraphNodeAliasRecord(
            node_id=node.id.value,
            alias=alias.text,
            tenant_id=node.tenant_id.value,
            normalized=alias.normalized,
            added_at=added_at,
        )
        for alias in aliases
    ]


def _merge_row(node: GraphNode, merge: MergeRecord) -> GraphNodeMergeRecord:
    return GraphNodeMergeRecord(
        node_id=node.id.value,
        sequence=merge.sequence,
        tenant_id=node.tenant_id.value,
        survivor_id=merge.survivor_id.value,
        merged_by=merge.merged_by.value,
        reason=merge.reason,
        evidence_ids=sorted(e.value for e in merge.evidence_ids),
        merged_at=merge.merged_at,
        reversed_by=merge.reversed_by.value if merge.reversed_by else None,
        reversal_reason=merge.reversal_reason,
        reversed_at=merge.reversed_at,
    )


def _merge_from_row(row: GraphNodeMergeRecord) -> MergeRecord:
    return MergeRecord(
        sequence=row.sequence,
        survivor_id=GraphNodeId(row.survivor_id),
        merged_by=UserId(row.merged_by),
        reason=row.reason,
        evidence_ids=frozenset(EvidenceId(UUID(str(e))) for e in row.evidence_ids),
        merged_at=row.merged_at,
        reversed_by=None if row.reversed_by is None else UserId(row.reversed_by),
        reversal_reason=row.reversal_reason,
        reversed_at=row.reversed_at,
    )
