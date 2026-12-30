"""The executor against the simulator over real HTTP semantics (in process, no network)."""

from collections.abc import AsyncIterator, Sequence
from types import TracebackType
from typing import Any, Self

import httpx2
import pytest

from tests.support import T0
from tracer.entrypoints.simulator.app import create_simulator
from tracer.modules.execution.adapters.http_connector import Endpoint, HttpConnector
from tracer.modules.execution.application.plan_executor import (
    ActionRefusedError,
    ActionRequest,
    ExecutionResult,
    NoAnswerError,
    PlanExecutor,
)
from tracer.modules.execution.domain.execution_attempt import ExecutionAttempt
from tracer.modules.execution.domain.values import AttemptStatus, TargetSystem
from tracer.shared.clock import FrozenClock
from tracer.shared.identifiers import RecoveryPlanId, TenantId

TENANT = TenantId.new()
PLAN = RecoveryPlanId.new()
FINGERPRINT = "a" * 64
TOKEN = "simulator-token"

RESERVE = ActionRequest(
    index=0,
    target=TargetSystem.WMS,
    operation="reserve",
    payload={"quantity": "5"},
    reversible=True,
)
TRANSFER = ActionRequest(
    index=1, target=TargetSystem.WMS, operation="transfer", payload={}, reversible=True
)
EXPEDITE = ActionRequest(
    index=2, target=TargetSystem.ERP, operation="expedite", payload={}, reversible=False
)


class InMemoryAttempts:
    """Repository and unit of work in one; stores what was saved, not the live object."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, int], ExecutionAttempt] = {}

    @property
    def attempts(self) -> Self:
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def prepare(self, attempts: Sequence[ExecutionAttempt]) -> None:
        for a in attempts:
            self.rows.setdefault((a.plan_fingerprint, a.action_index), a)

    async def for_plan(
        self, tenant_id: TenantId, plan_id: RecoveryPlanId, fingerprint: str | None = None
    ) -> list[ExecutionAttempt]:
        return [a for a in self.rows.values() if fingerprint in (None, a.plan_fingerprint)]

    async def update(self, attempt: ExecutionAttempt) -> None:
        attempt.pull_events()


class Rig:
    def __init__(self, client: httpx2.AsyncClient) -> None:
        self.client = client
        self.store = InMemoryAttempts()
        endpoint = Endpoint("http://simulator", TOKEN)
        self.connector = HttpConnector(
            client, {(TENANT, target): endpoint for target in TargetSystem}
        )
        self.executor = self.with_connector(self.connector)

    def with_connector(self, connector: Any) -> PlanExecutor:
        async def no_wait(_: float) -> None: ...

        return PlanExecutor(lambda: self.store, connector, FrozenClock(T0), no_wait)

    async def fault(self, fault: str, operation: str | None = None, times: int = 1) -> None:
        await self.client.post(
            "/faults",
            json={"fault": fault, "operation": operation, "times": times},
            headers={"Authorization": f"Bearer {TOKEN}"},
        )

    async def applied(self) -> list[tuple[str, bool]]:
        response = await self.client.get(
            "/operations", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        return [(o["operation"], o["reversed"]) for o in response.json()]

    async def run(self, *requests: ActionRequest) -> Any:
        return await self.executor.execute(TENANT, PLAN, FINGERPRINT, requests)


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    transport = httpx2.ASGITransport(app=create_simulator(TOKEN))
    async with httpx2.AsyncClient(transport=transport, base_url="http://simulator") as client:
        yield Rig(client)


async def test_irreversible_actions_run_last(rig: Rig) -> None:
    report = await rig.run(EXPEDITE, RESERVE, TRANSFER)
    assert report.result is ExecutionResult.COMPLETED
    assert [name for name, _ in await rig.applied()] == ["reserve", "transfer", "expedite"]
    assert all(a.external_reference for a in report.attempts)


async def test_running_again_sends_nothing(rig: Rig) -> None:
    await rig.run(RESERVE, EXPEDITE)
    report = await rig.run(RESERVE, EXPEDITE)
    assert report.result is ExecutionResult.COMPLETED
    assert len(await rig.applied()) == 2
    assert {a.tries for a in report.attempts} == {1}


async def test_a_lost_answer_is_looked_up_not_resent(rig: Rig) -> None:
    await rig.fault("lost_answer", "reserve")
    report = await rig.run(RESERVE)
    [attempt] = report.attempts
    assert report.result is ExecutionResult.COMPLETED
    assert (attempt.tries, len(await rig.applied())) == (1, 1)


async def test_an_action_that_was_not_applied_is_sent_again(rig: Rig) -> None:
    await rig.fault("not_applied", "reserve")
    report = await rig.run(RESERVE)
    [attempt] = report.attempts
    assert report.result is ExecutionResult.COMPLETED
    assert (attempt.tries, len(await rig.applied())) == (2, 1)


async def test_a_busy_system_is_tried_again(rig: Rig) -> None:
    await rig.fault("busy", "reserve", times=2)
    report = await rig.run(RESERVE)
    assert report.result is ExecutionResult.COMPLETED
    assert report.attempts[0].tries == 3


async def test_a_final_refusal_reverses_what_was_done(rig: Rig) -> None:
    await rig.fault("refused", "transfer")
    report = await rig.run(RESERVE, TRANSFER, EXPEDITE)
    assert report.result is ExecutionResult.REVERSED
    assert "transfer is not possible" in report.problem
    assert await rig.applied() == [("reserve", True)]  # and the expedite was never sent
    assert [a.status for a in report.attempts] == [
        AttemptStatus.COMPENSATED,
        AttemptStatus.FAILED,
        AttemptStatus.PENDING,
    ]
    again = await rig.run(RESERVE, TRANSFER, EXPEDITE)
    assert again.result is ExecutionResult.REVERSED
    assert await rig.applied() == [("reserve", True)]


async def test_a_failed_reversal_needs_a_person(rig: Rig) -> None:
    await rig.fault("refused", "transfer")
    await rig.fault("busy", "reversal")
    report = await rig.run(RESERVE, TRANSFER)
    assert report.result is ExecutionResult.NEEDS_ATTENTION
    assert "could not be reversed: reserve" in report.problem


async def test_an_outcome_that_stays_unknown_needs_a_person(rig: Rig) -> None:
    class Silent:
        async def submit(self, *_: Any) -> str:
            raise NoAnswerError("timed out")

        async def find(self, *_: Any) -> str | None:
            raise NoAnswerError("timed out")

    report = await rig.with_connector(Silent()).execute(TENANT, PLAN, FINGERPRINT, [RESERVE])
    assert report.result is ExecutionResult.NEEDS_ATTENTION
    assert report.attempts[0].status is AttemptStatus.OUTCOME_UNKNOWN
    # The system is back: the same call settles it.
    report = await rig.run(RESERVE)
    assert report.result is ExecutionResult.COMPLETED
    assert len(await rig.applied()) == 1


async def test_a_crash_while_sending_does_not_execute_twice(rig: Rig) -> None:
    class DiesAfterSending(HttpConnector):
        async def submit(self, *args: Any) -> str:
            await rig.connector.submit(*args)
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        await rig.with_connector(DiesAfterSending(rig.client, {})).execute(
            TENANT, PLAN, FINGERPRINT, [RESERVE]
        )
    assert next(iter(rig.store.rows.values())).status is AttemptStatus.EXECUTING
    report = await rig.run(RESERVE)
    assert report.result is ExecutionResult.COMPLETED
    assert (report.attempts[0].tries, len(await rig.applied())) == (1, 1)


@pytest.mark.parametrize(
    ("answer", "expected", "retryable"),
    [
        (httpx2.Response(429), ActionRefusedError, True),
        (httpx2.Response(409, json={"detail": "locked"}), ActionRefusedError, False),
        (httpx2.Response(502), NoAnswerError, None),
        (httpx2.Response(200, json={"ok": True}), NoAnswerError, None),
        (httpx2.Response(200, text="<html>"), NoAnswerError, None),
        (httpx2.ConnectError("refused"), ActionRefusedError, True),
        (httpx2.ReadTimeout("slow"), NoAnswerError, None),
    ],
)
async def test_what_an_answer_means(
    answer: httpx2.Response | Exception, expected: type[Exception], retryable: bool | None
) -> None:
    def respond(_: httpx2.Request) -> httpx2.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        connector = HttpConnector(client, {(TENANT, TargetSystem.ERP): Endpoint("http://e", TOKEN)})
        with pytest.raises(expected) as caught:
            await connector.submit(TENANT, TargetSystem.ERP, "k" * 32, "op", {})
        if retryable is not None:
            assert caught.value.retryable is retryable  # type: ignore[attr-defined]
        with pytest.raises(ActionRefusedError, match="no wms is connected"):
            await connector.submit(TENANT, TargetSystem.WMS, "k" * 32, "op", {})


def test_the_token_is_never_printed() -> None:
    assert TOKEN not in repr(Endpoint("http://e", TOKEN))
