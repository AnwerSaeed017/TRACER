"""What people decide about a case. Every method checks the role first, then the policy, and
leaves the rest to the domain; the workflow is only woken up and reads the result itself."""

from collections.abc import Collection
from decimal import Decimal

from tracer.modules.decisioning.application.recovery_plans import RecoveryPlans
from tracer.modules.decisioning.domain.recovery_plan import RecoveryPlan
from tracer.modules.execution.application.plan_executor import PlanExecutor
from tracer.modules.execution.domain.values import AttemptStatus
from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.governance.domain.access import Principal, Role
from tracer.modules.orchestration.application.case_workflow import CaseWorkflow
from tracer.modules.orchestration.application.runner import RunStore
from tracer.modules.reasoning.domain.recovery import Limits, Strategy
from tracer.modules.supply_chain.application.cases import DisruptionCases
from tracer.modules.supply_chain.domain.values import (
    CaseResolution,
    Mention,
    ResolutionOutcome,
)
from tracer.shared.errors import BusinessRuleError, NotFoundError
from tracer.shared.identifiers import DisruptionCaseId
from tracer.shared.money import Money

_OPEN = frozenset({AttemptStatus.EXECUTING, AttemptStatus.OUTCOME_UNKNOWN})
_UNDER_WAY = _OPEN | {AttemptStatus.COMMITTED}


class CaseDecisions:
    def __init__(
        self,
        workflow: CaseWorkflow,
        cases: DisruptionCases,
        plans: RecoveryPlans,
        executor: PlanExecutor,
        access: AccessControl,
        runs: RunStore,
    ) -> None:
        self._workflow = workflow
        self._cases = cases
        self._plans = plans
        self._executor = executor
        self._access = access
        self._runs = runs

    async def approve(
        self, by: Principal, case_id: DisruptionCaseId, fingerprint: str
    ) -> RecoveryPlan:
        """Approve exactly the plan with this fingerprint. Whether that is enough, or a second
        person is needed, follows from its cost and the tenant's policy."""
        by.require(Role.APPROVER)
        plan = await self._plan(by, case_id)
        policy = await self._access.policy(by.tenant_id)
        needed = policy.policy.approvals_needed(plan.content.estimated_cost, by.role)
        return await self._plans.approve(
            by.tenant_id, plan.id, by=by.user_id, fingerprint=fingerprint, approvals_needed=needed
        )  # its event wakes the workflow

    async def reject(self, by: Principal, case_id: DisruptionCaseId, reason: str) -> RecoveryPlan:
        by.require(Role.APPROVER)
        plan = await self._plan(by, case_id)
        return await self._plans.reject(by.tenant_id, plan.id, by=by.user_id, reason=reason)

    async def choose(self, by: Principal, case_id: DisruptionCaseId, strategy: Strategy) -> None:
        by.require(Role.PLANNER)
        await self._not_under_way(by, case_id)
        await self._workflow.choose(by.tenant_id, case_id, strategy)
        await self._workflow.explain(by.tenant_id, case_id)

    async def replan(
        self,
        by: Principal,
        case_id: DisruptionCaseId,
        *,
        max_spend: Decimal | None,
        excluded_suppliers: frozenset[str],
        protected_orders: frozenset[str],
    ) -> None:
        """Plan again with today's data and what this person insists on."""
        by.require(Role.PLANNER)
        await self._not_under_way(by, case_id)
        policy = await self._access.policy(by.tenant_id)
        await self._workflow.plan(
            by.tenant_id,
            case_id,
            limits=Limits(
                max_spend=None if max_spend is None else Money(max_spend, policy.policy.currency),
                excluded_suppliers=excluded_suppliers,
                protected_orders=protected_orders,
            ),
            because=f"{by.name} planned again",
        )
        await self._workflow.explain(by.tenant_id, case_id)

    async def name_affected(
        self, by: Principal, case_id: DisruptionCaseId, things: Collection[Mention]
    ) -> None:
        by.require(Role.PLANNER)
        await self._not_under_way(by, case_id)
        await self._workflow.name_affected(by, case_id, things)

    async def dismiss(self, by: Principal, case_id: DisruptionCaseId, reason: str) -> None:
        by.require(Role.PLANNER)
        await self._not_under_way(by, case_id)
        await self._cases.dismiss(by.tenant_id, case_id, reason, by=by.user_id)
        await self._plans.withdraw(by.tenant_id, case_id, "the case was dismissed")

    async def accept_impact(self, by: Principal, case_id: DisruptionCaseId, summary: str) -> None:
        """Also the way out when a plan was carried out only in part (a purchase cannot be undone):
        a person settles the rest in the ERP and says so here. What was done stays reserved."""
        by.require(Role.APPROVER)
        await self._not_under_way(by, case_id, _OPEN)
        resolution = CaseResolution(ResolutionOutcome.IMPACT_ACCEPTED, summary)
        await self._cases.resolve(by.tenant_id, case_id, resolution, by=by.user_id)
        await self._plans.withdraw(by.tenant_id, case_id, "the impact was accepted")

    async def confirm_done(self, by: Principal, case_id: DisruptionCaseId) -> None:
        """A person carried the approved plan out, because no ERP is connected."""
        by.require(Role.PLANNER)
        await self._workflow.confirm_done(by.tenant_id, case_id)
        await self._runs.wake(by.tenant_id, case_id)

    async def retry(self, by: Principal, case_id: DisruptionCaseId) -> None:
        """Continue a case that stopped: a system is back, or a failed step was fixed."""
        by.require(Role.PLANNER)
        await self._cases.get(by.tenant_id, case_id)
        await self._runs.wake(by.tenant_id, case_id)

    async def _plan(self, by: Principal, case_id: DisruptionCaseId) -> RecoveryPlan:
        plan = await self._plans.for_case(by.tenant_id, case_id)
        if plan is None:
            raise NotFoundError("this case has no recovery plan yet")
        return plan

    async def _not_under_way(
        self,
        by: Principal,
        case_id: DisruptionCaseId,
        statuses: frozenset[AttemptStatus] = _UNDER_WAY,
    ) -> None:
        plan = await self._plans.for_case(by.tenant_id, case_id)
        if plan is None:
            return
        attempts = await self._executor.attempts(by.tenant_id, plan.id)
        if any(a.status in statuses for a in attempts):
            raise BusinessRuleError(
                "actions of this plan are already carried out or may have been; settle them first"
            )
