from collections.abc import Callable, Sequence
from typing import Any, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.execution.adapters.persistence.models import ExecutionAttemptRecord
from tracer.modules.execution.domain.execution_attempt import ExecutionAttempt
from tracer.modules.execution.domain.values import AttemptStatus, ExecutionFailure, TargetSystem
from tracer.platform.database.unit_of_work import SqlAlchemyUnitOfWork
from tracer.platform.messaging.envelope import MessageContext
from tracer.platform.messaging.outbox import OutboxWriter
from tracer.shared.aggregate import AggregateRoot
from tracer.shared.clock import Clock
from tracer.shared.errors import ConcurrencyConflictError
from tracer.shared.identifiers import ExecutionAttemptId, RecoveryPlanId, TenantId


class SqlAlchemyAttemptRepository:
    def __init__(
        self,
        session: AsyncSession,
        outbox: OutboxWriter,
        track: Callable[[AggregateRoot], None],
        clock: Clock,
    ) -> None:
        self._session = session
        self._outbox = outbox
        self._track = track
        self._clock = clock

    async def prepare(self, attempts: Sequence[ExecutionAttempt]) -> None:
        if not attempts:
            return
        now = self._clock.now()
        await self._session.execute(
            insert(ExecutionAttemptRecord)
            .values([_columns(a) | {"created_at": now, "updated_at": now} for a in attempts])
            .on_conflict_do_nothing()
        )

    async def for_plan(
        self, tenant_id: TenantId, plan_id: RecoveryPlanId, fingerprint: str | None = None
    ) -> list[ExecutionAttempt]:
        statement = select(ExecutionAttemptRecord).where(
            ExecutionAttemptRecord.tenant_id == tenant_id.value,
            ExecutionAttemptRecord.plan_id == plan_id.value,
        )
        if fingerprint is not None:
            statement = statement.where(ExecutionAttemptRecord.plan_fingerprint == fingerprint)
        rows = await self._session.scalars(
            statement.order_by(
                ExecutionAttemptRecord.created_at, ExecutionAttemptRecord.action_index
            )
        )
        return [_to_domain(r) for r in rows]

    async def update(self, attempt: ExecutionAttempt) -> None:
        if not attempt.pending_events:
            return
        columns = _columns(attempt)
        del columns["id"], columns["tenant_id"], columns["idempotency_key"]
        result = await self._session.execute(
            update(ExecutionAttemptRecord)
            .where(
                ExecutionAttemptRecord.id == attempt.id.value,
                ExecutionAttemptRecord.tenant_id == attempt.tenant_id.value,
                ExecutionAttemptRecord.version == attempt.version,
            )
            .values(**columns, updated_at=self._clock.now())
            .execution_options(synchronize_session=False)
        )
        if cast(CursorResult[Any], result).rowcount != 1:
            raise ConcurrencyConflictError(attempt.AGGREGATE_TYPE, str(attempt.id), attempt.version)
        self._outbox.append(
            aggregate_type=attempt.AGGREGATE_TYPE,
            aggregate_id=attempt.id.value,
            first_version=attempt.version + 1,
            events=attempt.pending_events,
        )
        self._track(attempt)


class SqlAlchemyExecutionUnitOfWork(SqlAlchemyUnitOfWork):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        super().__init__(session_factory)
        self._clock = clock

    @property
    def attempts(self) -> SqlAlchemyAttemptRepository:
        return SqlAlchemyAttemptRepository(
            self.session,
            OutboxWriter(self.session, self._clock, MessageContext()),
            self.track,
            self._clock,
        )


def _columns(a: ExecutionAttempt) -> dict[str, Any]:
    failure = a.last_failure
    return {
        "id": a.id.value,
        "tenant_id": a.tenant_id.value,
        "plan_id": a.plan_id.value,
        "plan_fingerprint": a.plan_fingerprint,
        "action_index": a.action_index,
        "target": a.target.value,
        "operation": a.operation,
        "payload": dict(a.payload),
        "reversible": a.reversible,
        "idempotency_key": a.idempotency_key,
        "status": a.status.value,
        "tries": a.tries,
        "max_tries": a.max_tries,
        "external_reference": a.external_reference,
        "last_failure": None
        if failure is None
        else {"reason": failure.reason, "retryable": failure.retryable},
        "version": a.version + len(a.pending_events),
    }


def _to_domain(row: ExecutionAttemptRecord) -> ExecutionAttempt:
    return ExecutionAttempt(
        attempt_id=ExecutionAttemptId(row.id),
        tenant_id=TenantId(row.tenant_id),
        plan_id=RecoveryPlanId(row.plan_id),
        plan_fingerprint=row.plan_fingerprint,
        action_index=row.action_index,
        target=TargetSystem(row.target),
        operation=row.operation,
        payload=row.payload,
        reversible=row.reversible,
        max_tries=row.max_tries,
        status=AttemptStatus(row.status),
        tries=row.tries,
        external_reference=row.external_reference,
        last_failure=None if row.last_failure is None else ExecutionFailure(**row.last_failure),
        version=row.version,
    )
