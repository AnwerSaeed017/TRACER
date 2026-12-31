"""PostgreSQL storage for recovery plans and supply holds."""

from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.decisioning.adapters.persistence.models import (
    RecoveryPlanRecord,
    SupplyHoldRecord,
)
from tracer.modules.decisioning.application.supply_holds import Hold, SourceKey
from tracer.modules.decisioning.domain.recovery_plan import RecoveryPlan
from tracer.modules.decisioning.domain.values import (
    ActionKind,
    Approval,
    PlanContent,
    PlannedAction,
    PlanStatus,
)
from tracer.platform.database.unit_of_work import SqlAlchemyUnitOfWork
from tracer.platform.messaging.envelope import MessageContext
from tracer.platform.messaging.outbox import OutboxWriter
from tracer.shared.aggregate import AggregateRoot
from tracer.shared.clock import Clock
from tracer.shared.errors import ConcurrencyConflictError
from tracer.shared.identifiers import (
    DisruptionCaseId,
    EvidenceId,
    ProductId,
    RecoveryPlanId,
    TenantId,
    UserId,
)
from tracer.shared.money import Money
from tracer.shared.quantity import Quantity, unit_of_measure


class SqlAlchemyRecoveryPlanRepository:
    def __init__(
        self,
        session: AsyncSession,
        outbox: OutboxWriter,
        track: Callable[[AggregateRoot], None],
    ) -> None:
        self._session = session
        self._outbox = outbox
        self._track = track

    async def get(self, tenant_id: TenantId, plan_id: RecoveryPlanId) -> RecoveryPlan | None:
        return await self._one(tenant_id, RecoveryPlanRecord.id == plan_id.value)

    async def for_case(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> RecoveryPlan | None:
        return await self._one(tenant_id, RecoveryPlanRecord.case_id == case_id.value)

    async def statuses(
        self, tenant_id: TenantId, case_ids: Collection[DisruptionCaseId]
    ) -> dict[DisruptionCaseId, PlanStatus]:
        rows = await self._session.execute(
            select(RecoveryPlanRecord.case_id, RecoveryPlanRecord.status).where(
                RecoveryPlanRecord.tenant_id == tenant_id.value,
                RecoveryPlanRecord.case_id.in_([c.value for c in case_ids]),
            )
        )
        return {DisruptionCaseId(case): PlanStatus(status) for case, status in rows}

    async def _one(self, tenant_id: TenantId, condition: Any) -> RecoveryPlan | None:
        row = await self._session.scalar(
            select(RecoveryPlanRecord).where(
                RecoveryPlanRecord.tenant_id == tenant_id.value, condition
            )
        )
        return None if row is None else _to_domain(row)

    async def add(self, plan: RecoveryPlan) -> None:
        self._session.add(RecoveryPlanRecord(**_columns(plan)))
        self._save_events(plan)

    async def update(self, plan: RecoveryPlan) -> None:
        if not plan.pending_events:
            return
        columns = _columns(plan)
        del columns["id"], columns["tenant_id"], columns["case_id"]
        result = await self._session.execute(
            update(RecoveryPlanRecord)
            .where(
                RecoveryPlanRecord.id == plan.id.value,
                RecoveryPlanRecord.tenant_id == plan.tenant_id.value,
                RecoveryPlanRecord.version == plan.version,
            )
            .values(**columns)
            .execution_options(synchronize_session=False)
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            raise ConcurrencyConflictError(plan.AGGREGATE_TYPE, str(plan.id), plan.version)
        self._save_events(plan)

    def _save_events(self, plan: RecoveryPlan) -> None:
        self._outbox.append(
            aggregate_type=plan.AGGREGATE_TYPE,
            aggregate_id=plan.id.value,
            first_version=plan.version + 1,
            events=plan.pending_events,
        )
        self._track(plan)


class SqlAlchemyDecisioningUnitOfWork(SqlAlchemyUnitOfWork):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        super().__init__(session_factory)
        self._clock = clock

    @property
    def plans(self) -> SqlAlchemyRecoveryPlanRepository:
        return SqlAlchemyRecoveryPlanRepository(
            self.session, OutboxWriter(self.session, self._clock, MessageContext()), self.track
        )


class SqlAlchemyHoldStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def acquire(
        self,
        tenant_id: TenantId,
        case_id: DisruptionCaseId,
        holds: Sequence[Hold],
        capacity: Mapping[SourceKey, Decimal],
        *,
        instead_of: Collection[Hold],
        data_as_of: datetime,
        now: datetime,
        expires_at: datetime,
    ) -> list[SourceKey]:
        wanted: dict[SourceKey, Decimal] = defaultdict(Decimal)
        for hold in holds:
            wanted[hold.source] += hold.quantity
        async with self._sessions.begin() as session:
            for source in sorted(
                {*wanted, *(h.source for h in instead_of)}
            ):  # one order for everybody: no deadlock
                await session.execute(
                    select(
                        func.pg_advisory_xact_lock(
                            func.hashtextextended("|".join((str(tenant_id), *source)), 0)
                        )
                    )
                )
            held: dict[SourceKey, Decimal] = defaultdict(Decimal)
            replaced: dict[UUID, Hold] = {}
            for row_id, other in await self._active(session, tenant_id, case_id, data_as_of):
                if other in instead_of:
                    replaced[row_id] = other
                else:
                    held[other.source] += other.quantity
            lacking = [s for s, q in wanted.items() if held[s] + q > capacity.get(s, Decimal(0))]
            lacking += [h.source for h in instead_of if h not in replaced.values()]
            if lacking:
                return lacking
            await self._release(session, tenant_id, now, SupplyHoldRecord.case_id == case_id.value)
            if replaced:
                await self._release(session, tenant_id, now, SupplyHoldRecord.id.in_(replaced))
            session.add_all(
                SupplyHoldRecord(
                    id=uuid4(),
                    tenant_id=tenant_id.value,
                    case_id=case_id.value,
                    kind=h.kind,
                    source_id=h.source_id,
                    product_id=h.product_id,
                    order_id=h.order_id,
                    quantity=h.quantity,
                    created_at=now,
                    expires_at=expires_at,
                )
                for h in holds
            )
        return []

    async def release(self, tenant_id: TenantId, case_id: DisruptionCaseId, at: datetime) -> None:
        async with self._sessions.begin() as session:
            await self._release(session, tenant_id, at, SupplyHoldRecord.case_id == case_id.value)

    async def active(
        self, tenant_id: TenantId, *, excluding: DisruptionCaseId, data_as_of: datetime
    ) -> list[Hold]:
        async with self._sessions() as session:
            rows = await self._active(session, tenant_id, excluding, data_as_of)
            return [hold for _, hold in rows]

    @staticmethod
    async def _release(
        session: AsyncSession, tenant_id: TenantId, at: datetime, which: ColumnElement[bool]
    ) -> None:
        await session.execute(
            update(SupplyHoldRecord)
            .where(
                SupplyHoldRecord.tenant_id == tenant_id.value,
                which,
                SupplyHoldRecord.released_at.is_(None),
            )
            .values(released_at=at)
        )

    @staticmethod
    async def _active(
        session: AsyncSession,
        tenant_id: TenantId,
        excluding: DisruptionCaseId,
        data_as_of: datetime,
    ) -> list[tuple[UUID, Hold]]:
        rows = await session.scalars(
            select(SupplyHoldRecord).where(
                SupplyHoldRecord.tenant_id == tenant_id.value,
                SupplyHoldRecord.case_id != excluding.value,
                SupplyHoldRecord.released_at.is_(None),
                SupplyHoldRecord.expires_at > data_as_of,
            )
        )
        return [
            (r.id, Hold(r.kind, r.source_id, r.product_id, r.order_id, r.quantity, r.created_at))
            for r in rows
        ]


# ---------------------------------------------------------------------- mapping


def _approval_json(approval: Approval) -> dict[str, str]:
    return {
        "approved_by": str(approval.approved_by),
        "approved_at": approval.approved_at.isoformat(),
        "fingerprint": approval.fingerprint,
    }


def _approval(data: Mapping[str, str]) -> Approval:
    return Approval(
        approved_by=UserId.parse(data["approved_by"]),
        approved_at=datetime.fromisoformat(data["approved_at"]),
        fingerprint=data["fingerprint"],
    )


def _content_json(content: PlanContent) -> dict[str, Any]:
    return {
        "actions": [
            {
                "kind": a.kind.value,
                "description": a.description,
                "product_id": str(a.product_id) if a.product_id else None,
                "quantity": [str(a.quantity.amount), a.quantity.unit.code] if a.quantity else None,
                "parameters": [list(p) for p in a.parameters],
            }
            for a in content.actions
        ],
        "estimated_cost": [str(content.estimated_cost.amount), content.estimated_cost.currency],
        "rationale": content.rationale,
        "evidence_ids": sorted(str(e) for e in content.evidence_ids),
        "valid_until": content.valid_until.isoformat() if content.valid_until else None,
        "policy_version": content.policy_version,
    }


def _content(data: Mapping[str, Any]) -> PlanContent:
    return PlanContent(
        actions=tuple(
            PlannedAction(
                kind=ActionKind(a["kind"]),
                description=a["description"],
                product_id=ProductId.parse(a["product_id"]) if a["product_id"] else None,
                quantity=Quantity(Decimal(a["quantity"][0]), unit_of_measure(a["quantity"][1]))
                if a["quantity"]
                else None,
                parameters=tuple((k, v) for k, v in a["parameters"]),
            )
            for a in data["actions"]
        ),
        estimated_cost=Money.of(*data["estimated_cost"]),
        rationale=data["rationale"],
        evidence_ids=frozenset(EvidenceId(UUID(e)) for e in data["evidence_ids"]),
        valid_until=datetime.fromisoformat(data["valid_until"]) if data["valid_until"] else None,
        policy_version=data["policy_version"],
    )


def _columns(plan: RecoveryPlan) -> dict[str, Any]:
    return {
        "id": plan.id.value,
        "tenant_id": plan.tenant_id.value,
        "case_id": plan.case_id.value,
        "revision": plan.revision,
        "content": _content_json(plan.content),
        "fingerprint": plan.fingerprint,
        "status": plan.status.value,
        "proposed_at": plan.proposed_at,
        "approval": None if plan.approval is None else _approval_json(plan.approval),
        "endorsements": [_approval_json(e) for e in plan.endorsements],
        "violations": list(plan.violations),
        "status_reason": plan.status_reason,
        "version": plan.version + len(plan.pending_events),
    }


def _to_domain(row: RecoveryPlanRecord) -> RecoveryPlan:
    return RecoveryPlan(
        plan_id=RecoveryPlanId(row.id),
        tenant_id=TenantId(row.tenant_id),
        case_id=DisruptionCaseId(row.case_id),
        revision=row.revision,
        content=_content(row.content),
        status=PlanStatus(row.status),
        proposed_at=row.proposed_at,
        approval=None if row.approval is None else _approval(row.approval),
        endorsements=tuple(_approval(e) for e in row.endorsements),
        violations=tuple(row.violations),
        status_reason=row.status_reason,
        version=row.version,
    )
