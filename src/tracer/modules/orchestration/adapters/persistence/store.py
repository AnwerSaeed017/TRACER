from collections.abc import Collection, Mapping
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.orchestration.adapters.persistence.models import (
    CaseAnalysisRecord,
    WorkflowRunRecord,
    WorkflowStepRecord,
)
from tracer.modules.orchestration.application.runner import (
    ClaimedRun,
    RunStatus,
    RunView,
    StepRecord,
)
from tracer.modules.orchestration.application.situation import Finding
from tracer.modules.orchestration.application.views import Headline, finding_from, headline_of
from tracer.shared.clock import Clock
from tracer.shared.identifiers import DisruptionCaseId, TenantId


class SqlAlchemyRunStore:
    """Every method is one short transaction; none stays open while a case is worked on."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._sessions = session_factory
        self._clock = clock

    async def wake(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> None:
        now, run = self._clock.now(), WorkflowRunRecord
        new = insert(run).values(
            case_id=case_id.value,
            tenant_id=tenant_id.value,
            status=RunStatus.QUEUED.value,
            wakes=1,
            due_at=now,
            updated_at=now,
        )
        async with self._sessions.begin() as session:
            await session.execute(
                new.on_conflict_do_update(
                    index_elements=[run.case_id],
                    set_={"wakes": run.wakes + 1, "attempts": 0, "due_at": now, "updated_at": now},
                    where=run.tenant_id == tenant_id.value,
                )
            )

    async def claim(self, lease: timedelta) -> ClaimedRun | None:
        now, run = self._clock.now(), WorkflowRunRecord
        async with self._sessions.begin() as session:
            row = await session.scalar(
                select(run)
                .where(
                    run.handled < run.wakes,
                    run.due_at <= now,
                    or_(run.lease_expires_at.is_(None), run.lease_expires_at < now),
                )
                .order_by(run.due_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return None
            row.claim_token = uuid4()
            row.lease_expires_at = now + lease
            row.status = RunStatus.RUNNING.value
            row.attempts += 1
            row.updated_at = now
            return ClaimedRun(
                TenantId(row.tenant_id),
                DisruptionCaseId(row.case_id),
                row.wakes,
                row.attempts,
                row.claim_token,
            )

    async def renew(self, run: ClaimedRun, lease: timedelta) -> bool:
        return await self._change(run, lease_expires_at=self._clock.now() + lease)

    async def settle(
        self,
        run: ClaimedRun,
        status: RunStatus,
        *,
        error: str | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        values: dict[str, Any] = {
            "status": status.value,
            "claim_token": None,
            "lease_expires_at": None,
            "last_error": error,
        }
        if retry_at is not None:
            values["due_at"] = retry_at
        else:
            values |= {"handled": run.wakes, "attempts": 0}
        await self._change(run, **values)

    async def _change(self, run: ClaimedRun, **values: Any) -> bool:
        """Only while this claim is still the current one (fencing)."""
        async with self._sessions.begin() as session:
            changed = await session.scalar(
                update(WorkflowRunRecord)
                .where(
                    WorkflowRunRecord.case_id == run.case_id.value,
                    WorkflowRunRecord.claim_token == run.token,
                )
                .values(**values, updated_at=self._clock.now())
                .returning(WorkflowRunRecord.case_id)
            )
        return changed is not None

    async def record_step(self, run: ClaimedRun, step: StepRecord) -> None:
        async with self._sessions.begin() as session:
            session.add(
                WorkflowStepRecord(
                    tenant_id=run.tenant_id.value,
                    case_id=run.case_id.value,
                    step=step.step,
                    started_at=step.started_at,
                    ended_at=step.ended_at,
                    result=step.result,
                    failed=step.failed,
                )
            )

    async def view(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> RunView | None:
        async with self._sessions() as session:
            row = await session.scalar(
                select(WorkflowRunRecord).where(
                    WorkflowRunRecord.case_id == case_id.value,
                    WorkflowRunRecord.tenant_id == tenant_id.value,
                )
            )
            if row is None:
                return None
            steps = await session.scalars(
                select(WorkflowStepRecord)
                .where(
                    WorkflowStepRecord.tenant_id == tenant_id.value,
                    WorkflowStepRecord.case_id == case_id.value,
                )
                .order_by(WorkflowStepRecord.id)
            )
            return RunView(
                RunStatus(row.status),
                row.last_error,
                tuple(
                    StepRecord(s.step, s.started_at, s.ended_at, s.result, s.failed) for s in steps
                ),
            )

    async def statuses(
        self, tenant_id: TenantId, case_ids: Collection[DisruptionCaseId]
    ) -> dict[DisruptionCaseId, RunStatus]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(WorkflowRunRecord.case_id, WorkflowRunRecord.status).where(
                    WorkflowRunRecord.tenant_id == tenant_id.value,
                    WorkflowRunRecord.case_id.in_([c.value for c in case_ids]),
                )
            )
            return {DisruptionCaseId(case): RunStatus(status) for case, status in rows}

    async def counts(self, tenant_id: TenantId) -> dict[RunStatus, int]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(WorkflowRunRecord.status, func.count())
                .where(WorkflowRunRecord.tenant_id == tenant_id.value)
                .group_by(WorkflowRunRecord.status)
            )
            return {RunStatus(status): count for status, count in rows}


class SqlAlchemyAnalysisStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._sessions = session_factory
        self._clock = clock

    async def read(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> dict[str, Any]:
        async with self._sessions() as session:
            sections = await session.scalar(
                select(CaseAnalysisRecord.sections).where(
                    CaseAnalysisRecord.tenant_id == tenant_id.value,
                    CaseAnalysisRecord.case_id == case_id.value,
                )
            )
        return dict(sections or {})

    async def headlines(
        self, tenant_id: TenantId, case_ids: Collection[DisruptionCaseId]
    ) -> dict[DisruptionCaseId, Headline]:
        """What a list shows of each case."""
        async with self._sessions() as session:
            rows = await session.execute(
                select(CaseAnalysisRecord.case_id, CaseAnalysisRecord.brief).where(
                    CaseAnalysisRecord.tenant_id == tenant_id.value,
                    CaseAnalysisRecord.case_id.in_([c.value for c in case_ids]),
                )
            )
            return {DisruptionCaseId(case): headline_of(brief) for case, brief in rows}

    async def of_other_cases(
        self, tenant_id: TenantId, *, excluding: DisruptionCaseId, now: datetime, since: datetime
    ) -> list[Finding]:
        finding = CaseAnalysisRecord.brief["finding"]
        until = finding["until"].astext.cast(DateTime(timezone=True))
        async with self._sessions() as session:
            rows = await session.scalars(
                select(finding).where(
                    CaseAnalysisRecord.tenant_id == tenant_id.value,
                    CaseAnalysisRecord.case_id != excluding.value,
                    or_(CaseAnalysisRecord.updated_at > since, until > now),
                )
            )
            return [finding_from(f) for f in rows if f]

    async def save(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, sections: Mapping[str, Any]
    ) -> None:
        now, row = self._clock.now(), CaseAnalysisRecord
        new = insert(row).values(
            case_id=case_id.value,
            tenant_id=tenant_id.value,
            sections=dict(sections),
            updated_at=now,
        )
        async with self._sessions.begin() as session:
            await session.execute(
                new.on_conflict_do_update(
                    index_elements=[row.case_id],
                    # Merged in the database, so two writers of different sections both win.
                    set_={"sections": row.sections.op("||")(new.excluded.sections),
                          "updated_at": now},
                    where=row.tenant_id == tenant_id.value,
                )
            )  # fmt: skip
