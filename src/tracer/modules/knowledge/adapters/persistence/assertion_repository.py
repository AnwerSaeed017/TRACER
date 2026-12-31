"""PostgreSQL store of bi-temporal assertions.

Versions are only ever inserted, and closed once (``recorded_to``). Concurrent writers of one
fact are decided by the database: rows are locked before they are closed, and the exclusion
constraint refuses a second current version of an overlapping period.
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tracer.modules.knowledge.adapters.persistence.graph_models import (
    GraphEdgeEvidenceRecord,
    GraphEdgeRecord,
    GraphNodeIdentifierRecord,
    GraphNodeRecord,
)
from tracer.modules.knowledge.application.graph_ports import EdgeFilter
from tracer.modules.knowledge.domain.assertions import (
    Assertion,
    AssertionId,
    AssertionStatus,
    Evidence,
    Stance,
)
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.ontology import OntologyPackageId
from tracer.shared.errors import ConcurrencyConflictError
from tracer.shared.identifiers import EvidenceId, TenantId

_EDGE: Final = GraphEdgeRecord
# A traversal is interactive: better a clear failure than a query that occupies a connection.
TRAVERSAL_TIMEOUT_MS: Final = 3000
FINISHED: Final = ("delivered", "shipped", "done", "cancelled", "released")


class SqlAlchemyAssertionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: TenantId, assertion_id: AssertionId) -> Assertion | None:
        row = await self._session.scalar(
            select(_EDGE)
            .where(_EDGE.id == assertion_id.value, _EDGE.tenant_id == tenant_id.value)
            .with_for_update()
        )
        return None if row is None else _to_domain(row)

    async def current(
        self,
        tenant_id: TenantId,
        relation_keys: Collection[str],
        sources: Collection[GraphNodeId],
        targets: Collection[GraphNodeId],
    ) -> list[Assertion]:
        rows = await self._session.scalars(
            select(_EDGE)
            .where(
                _EDGE.tenant_id == tenant_id.value,
                _EDGE.relation_key.in_(relation_keys),
                _EDGE.source_node_id.in_([i.value for i in sources]),
                _EDGE.target_node_id.in_([i.value for i in targets]),
                _EDGE.recorded_to.is_(None),
                _EDGE.status != AssertionStatus.RETRACTED.value,
            )
            .order_by(_EDGE.id)
            .with_for_update()
        )
        return [_to_domain(r) for r in rows]

    async def get_many(
        self, tenant_id: TenantId, assertion_ids: Collection[AssertionId]
    ) -> list[Assertion]:
        rows = await self._session.scalars(
            select(_EDGE)
            .where(
                _EDGE.tenant_id == tenant_id.value,
                _EDGE.id.in_([i.value for i in assertion_ids]),
            )
            .order_by(_EDGE.id)
            .with_for_update()
        )
        return [_to_domain(r) for r in rows]

    async def stated_by(
        self, tenant_id: TenantId, source_system: str, source_type: str, relations: Collection[str]
    ) -> list[tuple[AssertionId, str, str, str]]:
        key = GraphNodeIdentifierRecord
        starts: dict[UUID, str] = {}
        ends: dict[UUID, str] = {}
        for node, type_key, name in await self._session.execute(
            select(key.node_id, key.type_key, key.external_key).where(
                key.tenant_id == tenant_id.value, key.source_system == source_system
            )
        ):
            ends[node] = name
            if type_key == source_type:
                starts[node] = name
        rows = await self._session.execute(
            select(_EDGE.id, _EDGE.relation_key, _EDGE.source_node_id, _EDGE.target_node_id).where(
                _EDGE.tenant_id == tenant_id.value,
                _EDGE.relation_key.in_(relations),
                _EDGE.recorded_to.is_(None),
                _EDGE.status != AssertionStatus.RETRACTED.value,
            )
        )
        return [
            (AssertionId(edge), relation, starts[a], ends[b])
            for edge, relation, a, b in rows
            if a in starts and b in ends
        ]

    async def replace(
        self,
        close: Sequence[Assertion],
        add: Sequence[tuple[Assertion, Sequence[Evidence]]],
        *,
        at: datetime,
    ) -> None:
        if close:
            await self._session.execute(
                update(_EDGE)
                .where(
                    _EDGE.tenant_id == close[0].tenant_id.value,
                    _EDGE.id.in_([a.id.value for a in close]),
                )
                .values(recorded_to=at)
                .execution_options(synchronize_session=False)
            )
        try:
            await self._session.execute(insert(_EDGE), [_columns(a) for a, _ in add])
        except IntegrityError as error:
            if "ex_graph_edges_one_current_belief" in str(error.orig):
                raise ConcurrencyConflictError("assertion", str(add[0][0].id), 0) from None
            raise
        # Read and written in two steps: joined, a fresh database without statistics has been seen
        # to read the whole table once per row.
        earlier = await self._evidence_rows([a.supersedes for a, _ in add if a.supersedes])
        inherited = [
            {**row, "edge_id": a.id.value}
            for a, _ in add
            if a.supersedes
            for row in earlier.get(a.supersedes, ())
        ]
        if inherited:
            await self._session.execute(insert(GraphEdgeEvidenceRecord), inherited)
        await self.add_evidence(add, at=at)

    async def add_evidence(
        self, evidence: Sequence[tuple[Assertion, Sequence[Evidence]]], *, at: datetime
    ) -> None:
        if not any(sources for _, sources in evidence):
            return
        await self._session.execute(
            # The same source saying it again adds nothing.
            insert(GraphEdgeEvidenceRecord).on_conflict_do_nothing(),
            [
                {
                    "edge_id": assertion.id.value,
                    "source_id": e.source_id.value,
                    "stance": e.stance.value,
                    "tenant_id": assertion.tenant_id.value,
                    "excerpt": e.excerpt,
                    "recorded_at": at,
                }
                for assertion, sources in evidence
                for e in sources
            ],
        )

    async def _evidence_rows(
        self, assertion_ids: Collection[AssertionId]
    ) -> dict[AssertionId, list[dict[str, Any]]]:
        found: dict[AssertionId, list[dict[str, Any]]] = {}
        if assertion_ids:
            row = GraphEdgeEvidenceRecord
            for r in await self._session.scalars(
                select(row).where(row.edge_id.in_([i.value for i in assertion_ids]))
            ):
                found.setdefault(AssertionId(r.edge_id), []).append(
                    {c.key: getattr(r, c.key) for c in row.__table__.columns}
                )
        return found

    async def evidence_for(
        self, tenant_id: TenantId, assertion_ids: Collection[AssertionId]
    ) -> dict[AssertionId, tuple[Evidence, ...]]:
        found: dict[AssertionId, list[Evidence]] = {i: [] for i in assertion_ids}
        if found:
            for row in await self._session.scalars(
                select(GraphEdgeEvidenceRecord)
                .where(
                    GraphEdgeEvidenceRecord.tenant_id == tenant_id.value,
                    GraphEdgeEvidenceRecord.edge_id.in_([i.value for i in assertion_ids]),
                )
                .order_by(GraphEdgeEvidenceRecord.recorded_at, GraphEdgeEvidenceRecord.source_id)
            ):
                found[AssertionId(row.edge_id)].append(
                    Evidence(EvidenceId(row.source_id), Stance(row.stance), row.excerpt)
                )
        return {i: tuple(e) for i, e in found.items()}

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
        ids: list[UUID] = [i.value for i in node_ids]
        sides: list[ColumnElement[bool]] = []
        for column, relations in (
            (_EDGE.source_node_id, outgoing),
            (_EDGE.target_node_id, incoming),
        ):
            if relations is None:
                sides.append(column.in_(ids))
            elif relations:
                sides.append(and_(column.in_(ids), _EDGE.relation_key.in_(relations)))
        if not ids or not sides:
            return []
        await self._session.execute(
            text("SELECT set_config('statement_timeout', :ms, true)"),
            {"ms": str(TRAVERSAL_TIMEOUT_MS)},
        )
        believed = (
            _EDGE.recorded_to.is_(None)
            if seen.known_at is None
            else and_(
                _EDGE.recorded_from <= seen.known_at,
                or_(_EDGE.recorded_to.is_(None), _EDGE.recorded_to > seen.known_at),
            )
        )
        rows = await self._session.scalars(
            select(_EDGE)
            .where(
                _EDGE.tenant_id == tenant_id.value,
                or_(*sides),
                believed,
                func.coalesce(_EDGE.valid_from <= seen.valid_at, True),
                func.coalesce(_EDGE.valid_to > seen.valid_at, True),
                _EDGE.status.in_([s.value for s in seen.statuses]),
            )
            .order_by(_EDGE.id)
            .limit(limit)
        )
        return [_to_domain(r) for r in rows]

    async def count_by_relation(self, tenant_id: TenantId) -> dict[tuple[str, str], int]:
        starts = (
            select(_EDGE.relation_key, _EDGE.source_node_id)
            .where(
                _EDGE.tenant_id == tenant_id.value,
                _EDGE.recorded_to.is_(None),
                _EDGE.status != AssertionStatus.RETRACTED.value,
            )
            .distinct()
            .subquery()
        )
        node = GraphNodeRecord
        rows = await self._session.execute(
            select(node.type_key, starts.c.relation_key, func.count())
            .join(starts, starts.c.source_node_id == node.id)
            .where(
                node.tenant_id == tenant_id.value,
                func.coalesce(node.properties["status"].astext, "").not_in(FINISHED),
            )
            .group_by(node.type_key, starts.c.relation_key)
        )
        return {(kind, relation): n for kind, relation, n in rows}

    async def history(self, assertion: Assertion, *, limit: int) -> list[Assertion]:
        rows = await self._session.scalars(
            select(_EDGE)
            .where(
                _EDGE.tenant_id == assertion.tenant_id.value,
                _EDGE.source_node_id == assertion.source_id.value,
                _EDGE.target_node_id == assertion.target_id.value,
                _EDGE.relation_key == assertion.relation_key,
            )
            .order_by(_EDGE.recorded_from.desc(), _EDGE.valid_from.desc().nulls_last(), _EDGE.id)
            .limit(limit)
        )
        return [_to_domain(r) for r in rows]


def _columns(a: Assertion) -> dict[str, Any]:
    return {
        "id": a.id.value,
        "tenant_id": a.tenant_id.value,
        "relation_key": a.relation_key,
        "source_node_id": a.source_id.value,
        "target_node_id": a.target_id.value,
        "properties": dict(a.properties),
        "valid_from": a.valid_from,
        "valid_to": a.valid_to,
        "recorded_from": a.recorded_from,
        "recorded_to": a.recorded_to,
        "status": a.status.value,
        "confidence": a.confidence,
        "validated_under": a.validated_under.value,
        "supersedes": None if a.supersedes is None else a.supersedes.value,
        "reason": a.reason,
    }


def _to_domain(row: GraphEdgeRecord) -> Assertion:
    return Assertion(
        id=AssertionId(row.id),
        tenant_id=TenantId(row.tenant_id),
        relation_key=row.relation_key,
        source_id=GraphNodeId(row.source_node_id),
        target_id=GraphNodeId(row.target_node_id),
        properties=row.properties,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        recorded_from=row.recorded_from,
        recorded_to=row.recorded_to,
        status=AssertionStatus(row.status),
        confidence=row.confidence,
        validated_under=OntologyPackageId(row.validated_under),
        supersedes=None if row.supersedes is None else AssertionId(row.supersedes),
        reason=row.reason,
    )
