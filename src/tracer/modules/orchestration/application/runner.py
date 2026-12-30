"""Runs case workflows: one worker per case at a time, any number of workers.

A run is *woken*, never commanded: a wake-up only says "look again". Wake-ups are counted, so
one that arrives while the case is being worked on is not lost, and ten of them cost one look.

    wakes > handled, due, not leased   -> claim (SKIP LOCKED, fencing token, lease)
    the lease is renewed while working -> a worker that lost it stops before its next step
    waiting or done                    -> handled = the wakes seen when the work started
    an error                           -> again later, with backoff; after MAX_ATTEMPTS: failed,
                                          shown to people, who can wake it again
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final, Protocol
from uuid import UUID

from tracer.modules.orchestration.application.case_workflow import Step
from tracer.platform.database.tenancy import tenant_scope
from tracer.platform.model_gateway.gateway import model_subject
from tracer.shared.clock import Clock
from tracer.shared.errors import DomainError
from tracer.shared.identifiers import DisruptionCaseId, TenantId

logger = logging.getLogger("tracer.workflow")

LEASE: Final = timedelta(minutes=10)
MAX_ATTEMPTS: Final = 5
BACKOFF_SECONDS: Final = 5


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"  # for a person
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ClaimedRun:
    tenant_id: TenantId
    case_id: DisruptionCaseId
    wakes: int
    attempt: int
    token: UUID


@dataclass(frozen=True, slots=True)
class StepRecord:
    step: str
    started_at: datetime
    ended_at: datetime
    result: str
    failed: bool


@dataclass(frozen=True, slots=True)
class RunView:
    status: RunStatus
    last_error: str | None
    steps: tuple[StepRecord, ...]


class LeaseLostError(Exception):
    """Another worker took this run over; stop."""


class RunStore(Protocol):
    async def wake(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> None: ...

    async def claim(self, lease: timedelta) -> ClaimedRun | None: ...

    async def renew(self, run: ClaimedRun, lease: timedelta) -> bool: ...

    async def record_step(self, run: ClaimedRun, step: StepRecord) -> None: ...

    async def settle(
        self,
        run: ClaimedRun,
        status: RunStatus,
        *,
        error: str | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        """Give the run back. With ``retry_at`` its wake-ups stay unhandled."""
        ...

    async def view(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> RunView | None: ...


type Observe = Callable[[Step, Callable[[], Awaitable[Any]]], Awaitable[Any]]


class Flow(Protocol):
    """Decides which step runs next and remembers where a case is (LangGraph implements it)."""

    async def advance(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, observe: Observe
    ) -> bool:
        """Continue until the case waits (True) or has ended (False)."""
        ...


class WorkflowRunner:
    def __init__(self, store: RunStore, flow: Flow, clock: Clock) -> None:
        self._store = store
        self._flow = flow
        self._clock = clock

    async def run_once(self) -> bool:
        """Work on one due case. False if there is none."""
        run = await self._store.claim(LEASE)
        if run is None:
            return False

        async def observe(step: Step, work: Callable[[], Awaitable[Any]]) -> Any:
            if not await self._store.renew(run, LEASE):
                raise LeaseLostError
            started = self._clock.now()
            try:
                result = await work()
            except Exception as error:
                await self._store.record_step(
                    run, StepRecord(step.value, started, self._clock.now(), _describe(error), True)
                )
                raise
            next_step = result[0] if isinstance(result, tuple) else result
            if not (step is Step.DECIDE and next_step is Step.DECIDE):  # only looked, still waiting
                await self._store.record_step(
                    run, StepRecord(step.value, started, self._clock.now(), str(next_step), False)
                )
            return result

        async def keep() -> None:  # a slow ERP or a long plan must not look like a dead worker
            while True:
                await asyncio.sleep(LEASE.total_seconds() / 3)
                if not await self._store.renew(run, LEASE):
                    return

        keeping = asyncio.create_task(keep())
        # Every model call made below is logged under this case.
        subject = model_subject.set((run.tenant_id.value, run.case_id.value))
        try:
            with tenant_scope(run.tenant_id.value):
                waiting = await self._flow.advance(run.tenant_id, run.case_id, observe)
        except LeaseLostError:
            logger.warning("workflow lease lost", extra={"case_id": str(run.case_id)})
        except Exception as error:  # one case must not stop the worker
            await self._give_back(run, error)
        else:
            await self._store.settle(run, RunStatus.WAITING if waiting else RunStatus.DONE)
        finally:
            keeping.cancel()
            model_subject.reset(subject)
        return True

    async def _give_back(self, run: ClaimedRun, error: Exception) -> None:
        final = run.attempt >= MAX_ATTEMPTS
        logger.error(
            "workflow step failed",
            extra={"case_id": str(run.case_id), "attempt": run.attempt, "final": final},
            exc_info=error,
        )
        if final:
            await self._store.settle(run, RunStatus.FAILED, error=_describe(error))
            return
        delay = timedelta(seconds=BACKOFF_SECONDS * 2 ** (run.attempt - 1))
        await self._store.settle(
            run, RunStatus.QUEUED, error=_describe(error), retry_at=self._clock.now() + delay
        )


def _describe(error: Exception) -> str:
    """Domain messages are written for people; anything else is only named."""
    return str(error)[:1000] if isinstance(error, DomainError) else type(error).__name__
