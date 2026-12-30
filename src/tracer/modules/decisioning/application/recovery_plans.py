"""Use cases on recovery plans: propose (or revise), approve, reject.

A case has one plan, revised as things change, so "the plan" is never ambiguous and an approval
of an earlier revision can never be used for a later one.
"""

from collections.abc import Callable, Collection, Sequence
from types import TracebackType
from typing import Protocol, Self

from tracer.modules.decisioning.domain.recovery_plan import RecoveryPlan
from tracer.modules.decisioning.domain.values import PlanContent, PlanStatus
from tracer.shared.clock import Clock
from tracer.shared.errors import NotFoundError
from tracer.shared.identifiers import DisruptionCaseId, RecoveryPlanId, TenantId, UserId


class RecoveryPlanRepository(Protocol):
    async def get(self, tenant_id: TenantId, plan_id: RecoveryPlanId) -> RecoveryPlan | None: ...

    async def for_case(
        self, tenant_id: TenantId, case_id: DisruptionCaseId
    ) -> RecoveryPlan | None: ...

    async def statuses(
        self, tenant_id: TenantId, case_ids: Collection[DisruptionCaseId]
    ) -> dict[DisruptionCaseId, PlanStatus]: ...

    async def add(self, plan: RecoveryPlan) -> None: ...

    async def update(self, plan: RecoveryPlan) -> None:
        """Raises ConcurrencyConflictError on a stale version."""
        ...


class DecisioningUnitOfWork(Protocol):
    @property
    def plans(self) -> RecoveryPlanRepository: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...


class RecoveryPlans:
    def __init__(self, unit_of_work: Callable[[], DecisioningUnitOfWork], clock: Clock) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def propose(
        self,
        tenant_id: TenantId,
        case_id: DisruptionCaseId,
        content: PlanContent,
        violations: Sequence[str],
    ) -> RecoveryPlan:
        """Store this content as the case's plan together with the result of its checks.
        Repeating the same proposal (a resumed workflow) changes nothing."""
        async with self._unit_of_work() as uow:
            plan = await uow.plans.for_case(tenant_id, case_id)
            if plan is None:
                plan = RecoveryPlan.propose(
                    tenant_id=tenant_id, case_id=case_id, content=content, clock=self._clock
                )
                plan.record_validation(violations, self._clock)
                await uow.plans.add(plan)
            else:
                if plan.content == content:
                    return plan
                plan.revise(content, self._clock)
                plan.record_validation(violations, self._clock)
                await uow.plans.update(plan)
            await uow.commit()
        return plan

    async def for_case(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> RecoveryPlan | None:
        async with self._unit_of_work() as uow:
            return await uow.plans.for_case(tenant_id, case_id)

    async def statuses(
        self, tenant_id: TenantId, case_ids: Collection[DisruptionCaseId]
    ) -> dict[DisruptionCaseId, PlanStatus]:
        """The plan's status for each of these cases that has one."""
        async with self._unit_of_work() as uow:
            return await uow.plans.statuses(tenant_id, case_ids)

    async def get(self, tenant_id: TenantId, plan_id: RecoveryPlanId) -> RecoveryPlan:
        async with self._unit_of_work() as uow:
            return await self._require(uow, tenant_id, plan_id)

    async def approve(
        self,
        tenant_id: TenantId,
        plan_id: RecoveryPlanId,
        *,
        by: UserId,
        fingerprint: str,
        approvals_needed: int,
    ) -> RecoveryPlan:
        async with self._unit_of_work() as uow:
            plan = await self._require(uow, tenant_id, plan_id)
            plan.approve(
                by=by,
                fingerprint=fingerprint,
                clock=self._clock,
                approvals_needed=approvals_needed,
            )
            await uow.plans.update(plan)
            await uow.commit()
        return plan

    async def reject(
        self, tenant_id: TenantId, plan_id: RecoveryPlanId, *, by: UserId, reason: str
    ) -> RecoveryPlan:
        async with self._unit_of_work() as uow:
            plan = await self._require(uow, tenant_id, plan_id)
            plan.reject(reason, by=by, clock=self._clock)
            await uow.plans.update(plan)
            await uow.commit()
        return plan

    async def withdraw(self, tenant_id: TenantId, case_id: DisruptionCaseId, reason: str) -> None:
        async with self._unit_of_work() as uow:
            plan = await uow.plans.for_case(tenant_id, case_id)
            if plan is None or plan.status is PlanStatus.WITHDRAWN:
                return
            plan.withdraw(reason, self._clock)
            await uow.plans.update(plan)
            await uow.commit()

    @staticmethod
    async def _require(
        uow: DecisioningUnitOfWork, tenant_id: TenantId, plan_id: RecoveryPlanId
    ) -> RecoveryPlan:
        plan = await uow.plans.get(tenant_id, plan_id)
        if plan is None:
            raise NotFoundError(f"recovery plan {plan_id} does not exist")
        return plan
