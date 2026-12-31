"""PostgreSQL repository for GraphNode.

A node is stored as one ``graph_nodes`` row plus its link rows (identifiers, aliases, merge
records). Mapping is explicit; saving also writes pending events to the outbox in the same
session, exactly like the supply-chain repository.

Identity is decided by the database, not by a check-then-insert: identifier rows are written
with ``INSERT ... ON CONFLICT DO NOTHING RETURNING``. A key that comes back missing is already
someone else's, and a concurrent writer of the same key waits for the first to commit and then
sees the conflict. ``update`` runs its version-checked UPDATE first; that locks the node row, so
comparing the stored link rows with the aggregate afterwards cannot race another writer.

Reads come in three sizes (see graph_ports): ids only, merge pointers for many ids in one query,
and whole nodes in one batch (one node query + three link queries, however many nodes).
"""

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    column,
    func,
    literal,
    or_,
    select,
    update,
    values,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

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
from tracer.modules.knowledge.domain.nodes import MAX_MERGE_DEPTH, GraphNode, NodeStatus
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
        if record is None:
            return None
        links = await self._links_for(record.tenant_id, [record.id])
        return _to_domain(record, links[record.id])

    async def get_many(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNode]:
        if not node_ids:
            return {}
        records = (
            await self._session.scalars(
                select(GraphNodeRecord).where(
                    GraphNodeRecord.tenant_id == tenant_id.value,
                    GraphNodeRecord.id.in_([i.value for i in node_ids]),
                )
            )
        ).all()
        links = await self._links_for(tenant_id.value, [r.id for r in records])
        return {GraphNodeId(r.id): _to_domain(r, links[r.id]) for r in records}

    async def merge_targets(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNodeId | None]:
        if not node_ids:
            return {}
        rows = await self._session.execute(
            select(GraphNodeRecord.id, GraphNodeRecord.merged_into).where(
                GraphNodeRecord.tenant_id == tenant_id.value,
                GraphNodeRecord.id.in_([i.value for i in node_ids]),
            )
        )
        return {
            GraphNodeId(node_id): None if target is None else GraphNodeId(target)
            for node_id, target in rows
        }

    async def descendant_depth(self, tenant_id: TenantId, node_id: GraphNodeId, limit: int) -> int:
        # A recursive walk down merged_into inside the database: only max(depth) comes back, so a
        # wide tree costs no extra round trips. The depth bound in the recursive term ends the
        # walk even on corrupt (cyclic) data; every step is tenant-filtered.
        root = (
            select(GraphNodeRecord.id, literal(0).label("depth"))
            .where(
                GraphNodeRecord.tenant_id == tenant_id.value,
                GraphNodeRecord.id == node_id.value,
            )
            .cte("merge_tree", recursive=True)
        )
        child = aliased(GraphNodeRecord)
        tree = root.union_all(
            select(child.id, (root.c.depth + 1).label("depth")).where(
                child.tenant_id == tenant_id.value,
                child.merged_into == root.c.id,
                root.c.depth <= limit,
            )
        )
        depth = await self._session.scalar(select(func.max(tree.c.depth)))
        return int(depth or 0)

    async def nodes_for_identifiers(
        self, tenant_id: TenantId, type_key: str, identifiers: Collection[ExternalIdentifier]
    ) -> dict[ExternalIdentifier, GraphNodeId]:
        keys: dict[str, list[str]] = {}
        for i in identifiers:
            keys.setdefault(i.source_system, []).append(i.external_key)
        found: dict[ExternalIdentifier, GraphNodeId] = {}
        record = GraphNodeIdentifierRecord
        for system, wanted in keys.items():
            rows = await self._session.execute(
                select(record.external_key, record.node_id).where(
                    record.tenant_id == tenant_id.value,
                    record.source_system == system,
                    record.type_key == type_key,
                    record.external_key.in_(wanted),
                )
            )
            found |= {ExternalIdentifier(system, key): GraphNodeId(node) for key, node in rows}
        return found

    async def nodes_for_key(
        self, tenant_id: TenantId, external_key: str, type_keys: Collection[str]
    ) -> list[tuple[str, GraphNodeId]]:
        record = GraphNodeIdentifierRecord
        rows = await self._session.execute(
            select(record.source_system, record.node_id)
            .where(
                record.tenant_id == tenant_id.value,
                record.external_key == external_key,
                record.type_key.in_(type_keys),
            )
            .order_by(record.source_system, record.node_id)
        )
        return [(system, GraphNodeId(node_id)) for system, node_id in rows]

    async def known_to(
        self, tenant_id: TenantId, source_system: str, type_key: str
    ) -> dict[str, GraphNodeId]:
        record = GraphNodeIdentifierRecord
        rows = await self._session.execute(
            select(record.external_key, record.node_id).where(
                record.tenant_id == tenant_id.value,
                record.source_system == source_system,
                record.type_key == type_key,
            )
        )
        return {key: GraphNodeId(node) for key, node in rows}

    async def count_by_type(self, tenant_id: TenantId) -> dict[str, int]:
        rows = await self._session.execute(
            select(GraphNodeRecord.type_key, func.count())
            .where(
                GraphNodeRecord.tenant_id == tenant_id.value, GraphNodeRecord.merged_into.is_(None)
            )
            .group_by(GraphNodeRecord.type_key)
        )
        return {type_key: count for type_key, count in rows}

    async def nodes_called(
        self, tenant_id: TenantId, keys: Collection[str], names: Collection[str]
    ) -> list[tuple[str, str, GraphNodeId, str]]:
        key, alias = GraphNodeIdentifierRecord, GraphNodeAliasRecord
        by_key = select(key.external_key, key.type_key, key.node_id, key.external_key).where(
            key.tenant_id == tenant_id.value, key.external_key.in_(keys)
        )
        by_name = (
            select(alias.normalized, key.type_key, key.node_id, func.min(key.external_key))
            .join(key, (key.tenant_id == alias.tenant_id) & (key.node_id == alias.node_id))
            .where(alias.tenant_id == tenant_id.value, alias.normalized.in_(names))
            .group_by(alias.normalized, key.type_key, key.node_id)
        )
        rows = [*await self._session.execute(by_key), *await self._session.execute(by_name)]
        return [
            (called, type_key, GraphNodeId(node), code) for called, type_key, node, code in rows
        ]

    async def nodes_for_alias(
        self, tenant_id: TenantId, normalized: str, *, after: GraphNodeId | None, limit: int
    ) -> list[GraphNodeId]:
        statement = select(GraphNodeAliasRecord.node_id).where(
            GraphNodeAliasRecord.tenant_id == tenant_id.value,
            GraphNodeAliasRecord.normalized == normalized,
        )
        if after is not None:
            statement = statement.where(GraphNodeAliasRecord.node_id > after.value)
        rows = await self._session.scalars(
            statement.group_by(GraphNodeAliasRecord.node_id)  # two spellings, one node
            .order_by(GraphNodeAliasRecord.node_id)
            .limit(limit)
        )
        return [GraphNodeId(node_id) for node_id in rows]

    async def similar_names(
        self, tenant_id: TenantId, normalized: str, type_keys: Collection[str], *, limit: int
    ) -> list[tuple[GraphNodeId, float]]:
        """Misspelled, or only a part of the name: "pump" finds "centrifugal pump p9"."""
        alias = GraphNodeAliasRecord.normalized
        score = func.greatest(
            func.similarity(alias, normalized), func.word_similarity(normalized, alias)
        )
        rows = await self._session.execute(
            select(GraphNodeAliasRecord.node_id, func.max(score).label("score"))
            .join(GraphNodeRecord, GraphNodeRecord.id == GraphNodeAliasRecord.node_id)
            .where(
                GraphNodeAliasRecord.tenant_id == tenant_id.value,
                # The trigram index serves both.
                or_(alias.op("%")(normalized), alias.contains(normalized, autoescape=True)),
                GraphNodeRecord.type_key.in_(type_keys),
            )
            .group_by(GraphNodeAliasRecord.node_id)
            .order_by(func.max(score).desc(), func.min(alias), GraphNodeAliasRecord.node_id)
            .limit(limit)
        )
        return [(GraphNodeId(node_id), float(value)) for node_id, value in rows]

    async def merged_into(
        self, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
    ) -> dict[GraphNodeId, GraphNodeId]:
        if not node_ids:
            return {}
        root = {i.value: i for i in node_ids}
        level = list(root)
        for _ in range(MAX_MERGE_DEPTH):  # merges are rare: nearly always one query, no rows
            rows = await self._session.execute(
                select(GraphNodeRecord.id, GraphNodeRecord.merged_into).where(
                    GraphNodeRecord.tenant_id == tenant_id.value,
                    GraphNodeRecord.merged_into.in_(level),
                )
            )
            below = {node: root[into] for node, into in rows if into is not None}
            if not below:
                break
            root |= below
            level = list(below)
        return {GraphNodeId(node): canonical for node, canonical in root.items()}

    async def search(
        self, tenant_id: TenantId, type_key: str | None, *, after: GraphNodeId | None, limit: int
    ) -> list[GraphNodeId]:
        statement = select(GraphNodeRecord.id).where(
            GraphNodeRecord.tenant_id == tenant_id.value,
            GraphNodeRecord.status == NodeStatus.ACTIVE.value,
        )
        if type_key is not None:
            statement = statement.where(GraphNodeRecord.type_key == type_key)
        if after is not None:
            statement = statement.where(GraphNodeRecord.id > after.value)
        rows = await self._session.scalars(statement.order_by(GraphNodeRecord.id).limit(limit))
        return [GraphNodeId(node_id) for node_id in rows]

    # ----------------------------------------------------------------- writes

    async def add(self, node: GraphNode) -> None:
        events = node.pending_events
        self._session.add(GraphNodeRecord(**_node_columns(node, node.version + len(events))))
        await self._session.flush()  # the node row must exist before rows that reference it
        await self._insert_identifiers([(node, i) for i in node.identifiers])
        self._session.add_all(GraphNodeAliasRecord(**a) for a in _alias_columns(node, node.aliases))
        self._session.add_all(_merge_row(node, m) for m in node.merges)
        self._append_events(node, node.version + 1)

    async def save_many(self, created: Sequence[GraphNode], changed: Sequence[GraphNode]) -> None:
        if created:
            await self._session.execute(
                insert(GraphNodeRecord),
                [_node_columns(n, n.version + len(n.pending_events)) for n in created],
            )
            await self._insert_identifiers([(n, i) for n in created for i in n.identifiers])
        changed = [n for n in changed if n.pending_events]
        if changed:
            await self._change_descriptions(changed)
        aliases = [r for n in (*created, *changed) for r in _alias_columns(n, n.aliases)]
        if aliases:
            await self._session.execute(
                insert(GraphNodeAliasRecord).on_conflict_do_nothing(), aliases
            )
        for node in (*created, *changed):
            self._append_events(node, node.version + 1)

    async def _change_descriptions(self, nodes: Sequence[GraphNode]) -> None:
        """One UPDATE for all of them; each must still be at the version it was read at."""
        row = GraphNodeRecord
        new = values(
            column("id", row.id.type),
            column("expected", row.version.type),
            column("version", row.version.type),
            column("display_name", row.display_name.type),
            column("properties", row.properties.type),
            column("validated_under", row.validated_under.type),
            name="new",
        ).data(
            [
                (
                    n.id.value,
                    n.version,
                    n.version + len(n.pending_events),
                    n.display_name,
                    dict(n.properties),
                    n.validated_under.value,
                )
                for n in sorted(nodes, key=lambda n: n.id.value)
            ]
        )
        result = await self._session.scalars(
            update(row)
            .where(
                row.tenant_id == nodes[0].tenant_id.value,
                row.id == new.c.id,
                row.version == new.c.expected,
            )
            .values(
                {c: new.c[c] for c in ("version", "display_name", "properties", "validated_under")}
            )
            .returning(row.id)
            .execution_options(synchronize_session=False)
        )
        updated = set(result)
        for node in nodes:
            if node.id.value not in updated:
                raise ConcurrencyConflictError(node.AGGREGATE_TYPE, str(node.id), node.version)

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

        stored = (await self._links_for(node.tenant_id.value, [node.id.value]))[node.id.value]
        new = node.identifiers - stored.identifiers
        await self._insert_identifiers([(node, i) for i in new])
        self._session.add_all(
            GraphNodeAliasRecord(**a) for a in _alias_columns(node, node.aliases - stored.aliases)
        )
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
        self, wanted: Sequence[tuple[GraphNode, ExternalIdentifier]]
    ) -> None:
        if not wanted:
            return
        record = GraphNodeIdentifierRecord
        statement = (
            insert(record)
            .on_conflict_do_nothing()
            .returning(record.type_key, record.source_system, record.external_key)
        )
        rows = [
            {
                "tenant_id": node.tenant_id.value,
                "source_system": i.source_system,
                "type_key": node.type_key,
                "external_key": i.external_key,
                "node_id": node.id.value,
                "assigned_at": node.pending_events[-1].occurred_at
                if node.pending_events
                else node.created_at,
            }
            # Stable order: no lock-order deadlocks.
            for node, i in sorted(wanted, key=lambda at: (at[0].type_key, str(at[1])))
        ]
        inserted = {tuple(row) for row in await self._session.execute(statement, rows)}
        for node, i in wanted:
            if (node.type_key, i.source_system, i.external_key) not in inserted:
                raise IdentifierTakenError(node.type_key, [i])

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

    async def _links_for(self, tenant_id: UUID, node_ids: list[UUID]) -> dict[UUID, "_Links"]:
        """Identifiers, aliases and merge records of several nodes: three queries in all."""
        identifiers: dict[UUID, set[ExternalIdentifier]] = {i: set() for i in node_ids}
        aliases: dict[UUID, set[Alias]] = {i: set() for i in node_ids}
        merges: dict[UUID, list[MergeRecord]] = {i: [] for i in node_ids}
        if node_ids:
            for node_id, system, key in await self._session.execute(
                select(
                    GraphNodeIdentifierRecord.node_id,
                    GraphNodeIdentifierRecord.source_system,
                    GraphNodeIdentifierRecord.external_key,
                ).where(
                    GraphNodeIdentifierRecord.tenant_id == tenant_id,
                    GraphNodeIdentifierRecord.node_id.in_(node_ids),
                )
            ):
                identifiers[node_id].add(ExternalIdentifier(system, key))
            for node_id, text in await self._session.execute(
                select(GraphNodeAliasRecord.node_id, GraphNodeAliasRecord.alias).where(
                    GraphNodeAliasRecord.tenant_id == tenant_id,
                    GraphNodeAliasRecord.node_id.in_(node_ids),
                )
            ):
                aliases[node_id].add(Alias(text))
            for row in await self._session.scalars(
                select(GraphNodeMergeRecord)
                .where(
                    GraphNodeMergeRecord.tenant_id == tenant_id,
                    GraphNodeMergeRecord.node_id.in_(node_ids),
                )
                .order_by(GraphNodeMergeRecord.node_id, GraphNodeMergeRecord.sequence)
            ):
                merges[row.node_id].append(_merge_from_row(row))
        return {
            i: _Links(
                identifiers=frozenset(identifiers[i]),
                aliases=frozenset(aliases[i]),
                merges=tuple(merges[i]),
            )
            for i in node_ids
        }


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


def _to_domain(record: GraphNodeRecord, links: _Links) -> GraphNode:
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


def _alias_columns(node: GraphNode, aliases: Iterable[Alias]) -> list[dict[str, Any]]:
    added_at = node.pending_events[-1].occurred_at if node.pending_events else node.created_at
    return [
        {
            "node_id": node.id.value,
            "alias": alias.text,
            "tenant_id": node.tenant_id.value,
            "normalized": alias.normalized,
            "added_at": added_at,
        }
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
