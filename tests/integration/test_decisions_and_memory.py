"""Plans, holds, attempts, tokens, policy, episodes and passages on a real database."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import T0
from tests.unit.decisioning.test_recovery_plan import CONTENT
from tests.unit.memory.test_recall import episode
from tracer.modules.decisioning.adapters.persistence.repository import (
    SqlAlchemyDecisioningUnitOfWork,
    SqlAlchemyHoldStore,
)
from tracer.modules.decisioning.application.recovery_plans import RecoveryPlans
from tracer.modules.decisioning.application.supply_holds import Hold, SupplyHolds, SupplyTakenError
from tracer.modules.decisioning.domain.values import PlanStatus
from tracer.modules.execution.adapters.persistence.repository import SqlAlchemyExecutionUnitOfWork
from tracer.modules.execution.domain.execution_attempt import ExecutionAttempt
from tracer.modules.execution.domain.values import AttemptStatus, TargetSystem
from tracer.modules.governance.adapters.persistence.store import SqlAlchemyGovernanceStore
from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.governance.domain.access import PermissionDeniedError, Principal, Role
from tracer.modules.memory.adapters.persistence.store import SqlAlchemyEpisodeStore
from tracer.modules.memory.application.episodic_memory import EpisodicMemory
from tracer.modules.retrieval.adapters.persistence.store import SqlAlchemyPassageStore
from tracer.modules.retrieval.application.evidence_index import EvidenceIndex, Question
from tracer.modules.retrieval.domain.passages import Passage
from tracer.shared.clock import FrozenClock
from tracer.shared.errors import AuthenticationError, BusinessRuleError, ConcurrencyConflictError
from tracer.shared.identifiers import (
    DisruptionCaseId,
    EvidenceId,
    RecoveryPlanId,
    TenantId,
    UserId,
)

type Sessions = async_sessionmaker[AsyncSession]
TENANT = TenantId.new()


class TestPlans:
    @pytest.fixture
    def plans(self, sessions: Sessions) -> RecoveryPlans:
        clock = FrozenClock(T0)
        return RecoveryPlans(lambda: SqlAlchemyDecisioningUnitOfWork(sessions, clock), clock)

    async def test_two_people_approve_exactly_what_they_saw(
        self, plans: RecoveryPlans, sessions: Sessions
    ) -> None:
        case, first, second = DisruptionCaseId.new(), UserId.new(), UserId.new()
        content = replace(CONTENT, valid_until=T0 + timedelta(hours=1), policy_version=3)
        plan = await plans.propose(TENANT, case, content, [])
        assert await plans.propose(TENANT, case, content, []) is not None  # repeated: no change
        stored = await plans.get(TENANT, plan.id)
        assert (stored.content, stored.fingerprint, stored.revision) == (
            content,
            plan.fingerprint,
            1,
        )

        async def approve(by: UserId, fingerprint: str) -> PlanStatus:
            result = await plans.approve(
                TENANT, plan.id, by=by, fingerprint=fingerprint, approvals_needed=2
            )
            return result.status

        assert await approve(first, plan.fingerprint) is PlanStatus.VALIDATED
        with pytest.raises(BusinessRuleError, match="second person"):
            await approve(first, plan.fingerprint)
        revised = await plans.propose(TENANT, case, replace(content, rationale="cheaper"), [])
        with pytest.raises(BusinessRuleError, match="changed after it was reviewed"):
            await approve(second, plan.fingerprint)
        # The first endorsement was for the old revision, so it does not count any more.
        assert await approve(second, revised.fingerprint) is PlanStatus.VALIDATED
        assert await approve(first, revised.fingerprint) is PlanStatus.APPROVED
        async with sessions() as session:
            events = await session.scalars(
                text("SELECT event_type FROM outbox_events ORDER BY aggregate_version")
            )
        assert list(events)[-1] == "decisioning.recovery_plan_approved"

    async def test_the_database_refuses_an_approval_of_other_content(
        self, plans: RecoveryPlans, sessions: Sessions
    ) -> None:
        plan = await plans.propose(TENANT, DisruptionCaseId.new(), CONTENT, [])
        await plans.approve(
            TENANT, plan.id, by=UserId.new(), fingerprint=plan.fingerprint, approvals_needed=1
        )
        async with sessions.begin() as session:
            with pytest.raises(IntegrityError, match="approval_matches_content"):
                await session.execute(
                    text("UPDATE recovery_plans SET fingerprint = :f"), {"f": "0" * 64}
                )


class TestHolds:
    SOURCE = ("lot", "lot-1", "p")

    def hold(self, quantity: int) -> list[Hold]:
        return [Hold("lot", "lot-1", "p", "order", Decimal(quantity))]

    async def test_concurrent_cases_never_promise_more_than_there_is(
        self, sessions: Sessions
    ) -> None:
        holds = SupplyHolds(SqlAlchemyHoldStore(sessions), FrozenClock(T0))
        capacity = {self.SOURCE: Decimal(100)}
        cases = [DisruptionCaseId.new() for _ in range(8)]
        results = await asyncio.gather(
            *(holds.acquire(TENANT, c, self.hold(30), capacity, data_as_of=T0) for c in cases),
            return_exceptions=True,
        )
        won = [c for c, r in zip(cases, results, strict=True) if r is None]
        assert len(won) == 3
        assert sum(isinstance(r, SupplyTakenError) for r in results) == 5
        # Repeating one's own hold replaces it, and releasing makes room.
        await holds.acquire(TENANT, won[0], self.hold(40), capacity, data_as_of=T0)
        await holds.release(TENANT, won[1])
        await holds.acquire(TENANT, DisruptionCaseId.new(), self.hold(30), capacity, data_as_of=T0)

    async def test_one_case_at_most_takes_over_a_broken_promise(self, sessions: Sessions) -> None:
        holds = SupplyHolds(SqlAlchemyHoldStore(sessions), FrozenClock(T0))
        capacity = {self.SOURCE: Decimal(100)}
        await holds.acquire(TENANT, DisruptionCaseId.new(), self.hold(80), capacity, data_as_of=T0)
        with pytest.raises(SupplyTakenError):  # there is no room without taking it over
            await holds.acquire(
                TENANT, DisruptionCaseId.new(), self.hold(40), capacity, data_as_of=T0
            )
        results = await asyncio.gather(
            *(
                holds.acquire(
                    TENANT,
                    DisruptionCaseId.new(),
                    self.hold(40),
                    capacity,
                    instead_of=self.hold(80),
                    data_as_of=T0,
                )
                for _ in range(2)
            ),
            return_exceptions=True,
        )
        assert sorted(isinstance(r, SupplyTakenError) for r in results) == [False, True]
        assert await holds.of_other_cases(
            TENANT, DisruptionCaseId.new(), data_as_of=T0
        ) == self.hold(40)

    async def test_a_hold_ends_with_newer_data_not_with_time(self, sessions: Sessions) -> None:
        case, other = DisruptionCaseId.new(), DisruptionCaseId.new()
        one = {self.SOURCE: Decimal(1)}
        clock = FrozenClock(T0)
        holds = SupplyHolds(SqlAlchemyHoldStore(sessions), clock)
        await holds.acquire(TENANT, case, self.hold(1), one, data_as_of=T0)
        assert await holds.of_other_cases(TENANT, case, data_as_of=T0) == []
        clock.advance(timedelta(days=30))
        for stalled in (None, T0, T0 + timedelta(days=6)):  # the export stopped: still promised
            assert await holds.of_other_cases(TENANT, other, data_as_of=stalled) == self.hold(1)
            with pytest.raises(SupplyTakenError):
                await holds.acquire(TENANT, other, self.hold(1), one, data_as_of=stalled)
        booked = T0 + timedelta(days=8)
        assert await holds.of_other_cases(TENANT, other, data_as_of=booked) == []
        await holds.acquire(TENANT, other, self.hold(1), one, data_as_of=booked)


async def test_attempts_are_prepared_once_and_saved_with_their_events(sessions: Sessions) -> None:
    clock, plan = FrozenClock(T0), RecoveryPlanId.new()

    def attempt() -> ExecutionAttempt:
        return ExecutionAttempt.create(
            tenant_id=TENANT,
            plan_id=plan,
            plan_fingerprint="b" * 64,
            action_index=0,
            target=TargetSystem.WMS,
            operation="reserve",
            payload={"quantity": "5"},
            reversible=True,
        )

    for _ in range(2):
        async with SqlAlchemyExecutionUnitOfWork(sessions, clock) as uow:
            await uow.attempts.prepare([attempt()])
            await uow.commit()
    async with SqlAlchemyExecutionUnitOfWork(sessions, clock) as uow:
        [stored] = await uow.attempts.for_plan(TENANT, plan)
        [stale] = await uow.attempts.for_plan(TENANT, plan, "b" * 64)
        assert await uow.attempts.for_plan(TenantId.new(), plan) == []
        stored.start(clock)
        stored.record_success("WMS-1", clock)
        await uow.attempts.update(stored)
        await uow.commit()
    stored.compensate("undone", clock)
    async with SqlAlchemyExecutionUnitOfWork(sessions, clock) as uow:
        await uow.attempts.update(stored)
        await uow.commit()
    async with SqlAlchemyExecutionUnitOfWork(sessions, clock) as uow:
        [read] = await uow.attempts.for_plan(TENANT, plan)
        assert (read.status, read.external_reference, read.payload["quantity"]) == (
            AttemptStatus.COMPENSATED,
            "WMS-1",
            "5",
        )
        stale.start(clock)
        with pytest.raises(ConcurrencyConflictError):
            await uow.attempts.update(stale)


class TestAccess:
    async def test_tokens(self, sessions: Sessions) -> None:
        clock = FrozenClock(T0)
        access = AccessControl(SqlAlchemyGovernanceStore(sessions), clock)
        tenant = await access.create_tenant("Acme")
        token = await access.issue_token(tenant.id, name="Ada", role=Role.APPROVER)
        principal = await access.authenticate(token)
        assert (principal.tenant_id, principal.role) == (tenant.id, Role.APPROVER)
        async with sessions() as session:
            row = (await session.execute(text("SELECT id, api_tokens::text FROM api_tokens"))).one()
        assert token not in row[1]
        with pytest.raises(AuthenticationError):
            await access.authenticate(token + "x")
        expired = AccessControl(
            SqlAlchemyGovernanceStore(sessions), FrozenClock(T0 + timedelta(days=91))
        )
        with pytest.raises(AuthenticationError):
            await expired.authenticate(token)
        await access.revoke_token(tenant.id, row[0])
        with pytest.raises(AuthenticationError):
            await access.authenticate(token)

    async def test_policy_changes_are_versions(self, sessions: Sessions) -> None:
        access = AccessControl(SqlAlchemyGovernanceStore(sessions), FrozenClock(T0))
        tenant = await access.create_tenant("Acme")
        admin = Principal(tenant.id, UserId.new(), "Root", Role.ADMIN)
        assert (await access.policy(tenant.id)).version == 0
        await access.change_policy(admin, {"plan_valid_hours": 4})
        latest = await access.change_policy(
            admin,
            {
                "currency": "EUR",
                "default_penalty_per_day": "90",
                "approval_limits": {"admin": None},
                "dual_approval_above": None,
                "exchange_rates": {},
            },
        )
        assert latest == await access.policy(tenant.id)
        assert (latest.version, latest.policy.plan_valid_hours, latest.policy.currency) == (
            2,
            4,
            "EUR",
        )
        with pytest.raises(PermissionDeniedError):
            await access.change_policy(replace(admin, role=Role.APPROVER), {})


async def test_one_episode_per_case(sessions: Sessions) -> None:
    memory = EpisodicMemory(SqlAlchemyEpisodeStore(sessions))
    original = episode()
    await memory.remember(original)
    await memory.remember(replace(original, succeeded=False))
    await memory.remember(episode())  # another tenant
    assert await memory.episodes(original.tenant_id) == [replace(original, succeeded=False)]


class TestSearch:
    async def test_words_similarity_and_graph_are_fused(self, sessions: Sessions) -> None:
        documents = {
            EvidenceId.new(): ("Vessel delayed", "Congestion at KHI delays the vessel."),
            EvidenceId.new(): ("Invoice", "Payment terms are thirty days."),
            EvidenceId.new(): ("Note", "Supplier Karachi Texiles announced a strike."),
            EvidenceId.new(): ("Private", "Congestion at another company."),
        }
        port, invoice, supplier, foreign = documents

        async def read(tenant_id: TenantId, document_id: EvidenceId) -> Passage:
            title, body = documents[document_id]
            return Passage(document_id.value, document_id, 0, "mail", title, body, T0)

        index = EvidenceIndex(lambda: SqlAlchemyPassageStore(sessions), read)
        for document in (port, invoice, supplier, port):
            await index.index(TENANT, document)
        await index.index(TenantId.new(), foreign)

        async def search(question: str, near: dict[EvidenceId, int]) -> list[EvidenceId]:
            found = await index.search(TENANT, Question(text=question, near=near), limit=10)
            return [p.document_id for p in found]

        assert await search("why are vessels congested or delayed?", {}) == [port]
        assert await search("Karachi Textiles", {}) == [supplier]  # misspelled in the document
        # The case's own evidence always comes first, whatever the words say.
        assert await search("congestion", {invoice: 0, supplier: 2}) == [invoice, port, supplier]
        assert await search("'; DROP TABLE passages; --", {}) == []

    @pytest.mark.parametrize("written", ["SHIP-0012", "SHIP 0012", "ship0012", "SHIP_0012"])
    async def test_a_code_is_found_however_it_is_written(
        self, sessions: Sessions, written: str
    ) -> None:
        store = SqlAlchemyPassageStore(sessions)
        tenant, documents = TenantId.new(), [EvidenceId.new() for _ in range(30)]
        for n, document in enumerate(documents):
            text = f"Shipment SHIP-{n:04} is delayed by 12 days."
            await store.save(
                tenant, [Passage(document.value, document, 0, "mail", "Delay", text, T0)]
            )
        found = await store.by_words(tenant, f"Shipment {written} is delayed", 3)
        assert found[0].document_id == documents[12]
