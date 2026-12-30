"""Carry out an approved plan in the outside systems, once, whatever goes wrong.

    for each action (reversible ones first, so what cannot be undone happens last):
        start, save         the intention is durable before anything is sent
        submit              with the action's idempotency key; no transaction is open meanwhile
        record, save        committed | refused | no answer = UNKNOWN, which is not a failure

    UNKNOWN   ask the system what happened (several times: it may answer late). Found: committed.
              Not found: send again *with the same key*, which the system ignores if it did apply.
    refused   finally: reverse the actions already done, newest first. If something cannot be
              reversed, or its outcome stays unknown, a person is asked: NEEDS_ATTENTION.

Running the same plan again after a crash continues: committed actions are skipped, and an action
that was being sent when the process died is treated as UNKNOWN.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import TracebackType
from typing import Any, Final, Protocol, Self

from tracer.modules.execution.domain.execution_attempt import ExecutionAttempt
from tracer.modules.execution.domain.values import AttemptStatus, TargetSystem
from tracer.shared.clock import Clock
from tracer.shared.identifiers import RecoveryPlanId, TenantId

LOOKUPS: Final = 3
LOOKUP_WAIT_SECONDS: Final = 1.0


class ActionRefusedError(Exception):
    """The system answered, or was never reached: the action did not happen."""

    def __init__(self, reason: str, *, retryable: bool) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


class NoAnswerError(Exception):
    """The request may or may not have been applied."""


class ExternalSystem(Protocol):
    """An ERP or WMS. ``submit`` with a key it has already applied changes nothing and answers
    with the first reference; everything the executor does relies on that."""

    def connected(self, tenant_id: TenantId) -> bool:
        """False: this tenant has no system TRACER can write to; people do it by hand."""
        ...

    async def submit(
        self,
        tenant_id: TenantId,
        target: TargetSystem,
        key: str,
        operation: str,
        payload: Mapping[str, Any],
    ) -> str:
        """The system's reference. The same key again returns the same reference."""
        ...

    async def find(self, tenant_id: TenantId, target: TargetSystem, key: str) -> str | None:
        """The reference of an applied action, or None if the system does not know the key."""
        ...

    async def reverse(self, tenant_id: TenantId, target: TargetSystem, key: str) -> None: ...


class AttemptRepository(Protocol):
    async def prepare(self, attempts: Sequence[ExecutionAttempt]) -> None:
        """Store new attempts; ones that already exist (same plan content and action) stay."""
        ...

    async def for_plan(
        self, tenant_id: TenantId, plan_id: RecoveryPlanId, fingerprint: str | None = None
    ) -> list[ExecutionAttempt]: ...

    async def update(self, attempt: ExecutionAttempt) -> None: ...


class ExecutionUnitOfWork(Protocol):
    @property
    def attempts(self) -> AttemptRepository: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ActionRequest:
    index: int  # position in the approved plan
    target: TargetSystem
    operation: str
    payload: Mapping[str, Any]
    reversible: bool


class ExecutionResult(StrEnum):
    COMPLETED = "completed"
    REVERSED = "reversed"  # it failed, and everything already done was undone
    NEEDS_ATTENTION = "needs_attention"  # partly done or unknown: a person must decide
    BY_HAND = "by_hand"  # nothing is connected: people carry it out and confirm


@dataclass(frozen=True, slots=True)
class ExecutionReport:
    result: ExecutionResult
    attempts: tuple[ExecutionAttempt, ...]
    problem: str | None = None


class PlanExecutor:
    def __init__(
        self,
        unit_of_work: Callable[[], ExecutionUnitOfWork],
        systems: ExternalSystem,
        clock: Clock,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._systems = systems
        self._clock = clock
        self._sleep = sleep

    def connected(self, tenant_id: TenantId) -> bool:
        return self._systems.connected(tenant_id)

    async def attempts(
        self, tenant_id: TenantId, plan_id: RecoveryPlanId
    ) -> tuple[ExecutionAttempt, ...]:
        async with self._unit_of_work() as uow:
            return tuple(await uow.attempts.for_plan(tenant_id, plan_id))

    async def execute(
        self,
        tenant_id: TenantId,
        plan_id: RecoveryPlanId,
        fingerprint: str,
        requests: Sequence[ActionRequest],
    ) -> ExecutionReport:
        async with self._unit_of_work() as uow:
            await uow.attempts.prepare(
                [
                    ExecutionAttempt.create(
                        tenant_id=tenant_id,
                        plan_id=plan_id,
                        plan_fingerprint=fingerprint,
                        action_index=r.index,
                        target=r.target,
                        operation=r.operation,
                        payload=r.payload,
                        reversible=r.reversible,
                    )
                    for r in requests
                ]
            )
            await uow.commit()
        async with self._unit_of_work() as uow:
            attempts = await uow.attempts.for_plan(tenant_id, plan_id, fingerprint)
        attempts.sort(key=lambda a: (not a.reversible, a.action_index))

        for attempt in attempts:
            if attempt.status is AttemptStatus.COMPENSATED:
                return await self._undo(attempts, "an earlier run was being reversed")
            await self._carry_out(attempt)
            if attempt.status is AttemptStatus.OUTCOME_UNKNOWN:
                return ExecutionReport(
                    ExecutionResult.NEEDS_ATTENTION,
                    tuple(attempts),
                    f"{attempt.target} did not say whether '{attempt.operation}' was applied",
                )
            if attempt.status is AttemptStatus.FAILED:
                reason = attempt.last_failure.reason if attempt.last_failure else "failed"
                return await self._undo(attempts, f"'{attempt.operation}' was refused: {reason}")
        return ExecutionReport(ExecutionResult.COMPLETED, tuple(attempts))

    # ------------------------------------------------------------- one action

    async def _carry_out(self, attempt: ExecutionAttempt) -> None:
        if attempt.status is AttemptStatus.EXECUTING:  # the process died while waiting
            attempt.record_unknown_outcome("the worker stopped before the answer", self._clock)
            await self._save(attempt)
        while True:
            if attempt.status is AttemptStatus.OUTCOME_UNKNOWN and not await self._look_up(attempt):
                return
            if attempt.status is not AttemptStatus.PENDING and not attempt.can_retry:
                return
            if attempt.tries:
                await self._sleep(2.0 ** (attempt.tries - 1))
            attempt.start(self._clock)
            await self._save(attempt)
            try:
                reference = await self._systems.submit(
                    attempt.tenant_id,
                    attempt.target,
                    attempt.idempotency_key,
                    attempt.operation,
                    attempt.payload,
                )
            except NoAnswerError as error:
                attempt.record_unknown_outcome(str(error) or "no answer", self._clock)
            except ActionRefusedError as error:
                attempt.record_failure(error.reason, retryable=error.retryable, clock=self._clock)
            else:
                attempt.record_success(reference, self._clock)
            await self._save(attempt)

    async def _look_up(self, attempt: ExecutionAttempt) -> bool:
        """Settle an unknown outcome. False if the system still does not answer."""
        answered = False
        for _ in range(LOOKUPS):  # "not found" is asked again too: the system may be catching up
            await self._sleep(LOOKUP_WAIT_SECONDS)
            try:
                reference = await self._systems.find(
                    attempt.tenant_id, attempt.target, attempt.idempotency_key
                )
            except (NoAnswerError, ActionRefusedError):
                continue
            answered = True
            if reference is not None:
                attempt.reconcile(applied=True, external_reference=reference, clock=self._clock)
                await self._save(attempt)
                return True
        if answered:
            attempt.reconcile(applied=False, external_reference=None, clock=self._clock)
            await self._save(attempt)
        return answered

    # ------------------------------------------------------------------- undo

    async def _undo(self, attempts: Sequence[ExecutionAttempt], reason: str) -> ExecutionReport:
        stuck = []
        for attempt in reversed(attempts):
            if attempt.status is not AttemptStatus.COMMITTED:
                continue
            if not attempt.reversible:
                stuck.append(attempt.operation)
                continue
            try:
                await self._systems.reverse(
                    attempt.tenant_id, attempt.target, attempt.idempotency_key
                )
            except (NoAnswerError, ActionRefusedError):
                stuck.append(attempt.operation)
                continue
            attempt.compensate(reason, self._clock)
            await self._save(attempt)
        if stuck:
            return ExecutionReport(
                ExecutionResult.NEEDS_ATTENTION,
                tuple(attempts),
                f"{reason}; could not be reversed: {', '.join(stuck)}",
            )
        return ExecutionReport(ExecutionResult.REVERSED, tuple(attempts), reason)

    async def _save(self, attempt: ExecutionAttempt) -> None:
        async with self._unit_of_work() as uow:
            await uow.attempts.update(attempt)
            await uow.commit()
