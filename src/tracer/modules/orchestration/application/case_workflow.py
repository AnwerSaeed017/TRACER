"""The steps of one disruption case. Each is a use case of its own: safe to run again after a
crash, and free of any workflow framework (LangGraph only decides which one runs next).

    assess       what is hit, and what happens if nobody acts          (graph + deduction)
    investigate  why, how sure, and what happened last time            (retrieval + abduction)
    plan         what could be done, verified, as a plan to approve    (optimiser + checker)
    explain      the case in words, from the facts above               (context compiler + model)
    decide       wait until a person has approved, or closed the case
    execute      check again on fresh data, reserve, carry out         (holds + executor)
    learn        remember how it ended                                 (episodic memory)

A model is used in two places only, reading signals and writing the explanation, and both work
without it. No model output reaches a quantity, a cost, a limit, an approval or an action.
"""

import asyncio
import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final, Protocol

from tracer.modules.decisioning.application.recovery_plans import RecoveryPlans
from tracer.modules.decisioning.application.supply_holds import SupplyHolds, SupplyTakenError
from tracer.modules.decisioning.domain.recovery_plan import RecoveryPlan
from tracer.modules.decisioning.domain.values import (
    MAX_ACTIONS,
    ActionKind,
    PlanContent,
    PlanStatus,
)
from tracer.modules.execution.application.plan_executor import ExecutionResult, PlanExecutor
from tracer.modules.execution.domain.values import AttemptStatus
from tracer.modules.governance.domain.access import Principal
from tracer.modules.knowledge.application.assertion_ledger import AssertionLedger, Statement
from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.domain.assertions import Evidence
from tracer.modules.knowledge.domain.identity import ExternalIdentifier
from tracer.modules.memory.application.episodic_memory import EpisodicMemory
from tracer.modules.memory.domain.episode import Episode, Promise
from tracer.modules.orchestration.application.actions import (
    actions_for,
    holds_for,
    request_for,
)
from tracer.modules.orchestration.application.assembly import OWN_SYSTEM, Situation
from tracer.modules.orchestration.application.narrative import (
    ExplanationWriter,
    explain,
)
from tracer.modules.orchestration.application.signals import (
    KeywordSignalReader,
    SignalReader,
    structural_signals,
    without_instructions,
)
from tracer.modules.orchestration.application.situation import SituationBuilder, not_found
from tracer.modules.orchestration.application.views import (
    amount_text,
    diagnosis_view,
    finding_view,
    limits_from,
    limits_view,
    money,
    money_from,
    option_view,
    outcome_view,
    plain,
    situation_view,
    solution_from,
)
from tracer.modules.reasoning.domain.abduction import diagnose
from tracer.modules.reasoning.domain.counterfactual import attribute
from tracer.modules.reasoning.domain.recovery import (
    Limits,
    Option,
    RecoveryPlanner,
    Scenario,
    Strategy,
    assess,
    check,
    do_nothing,
    find_options,
    made_later,
)
from tracer.modules.retrieval.application.evidence_index import EvidenceIndex, Question
from tracer.modules.retrieval.domain.context import (
    CompiledContext,
    ContextItem,
    ContextOverflowError,
    compile_context,
)
from tracer.modules.supply_chain.application.cases import DisruptionCases
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import (
    AffectedEntities,
    CaseResolution,
    CaseStatus,
    Mention,
    ResolutionOutcome,
)
from tracer.shared.clock import Clock
from tracer.shared.errors import BusinessRuleError
from tracer.shared.identifiers import (
    CustomerOrderId,
    DisruptionCaseId,
    ProductId,
    ShipmentId,
    SupplierId,
    TenantId,
)

logger = logging.getLogger("tracer.workflow")

MAX_PASSAGES: Final = 12
CONTEXT_TOKENS: Final = 3000
_AFFECTED_TYPES: Final = {
    "SUPPLIER", "SHIPMENT", "PRODUCT", "PORT", "CARRIER", "WAREHOUSE", "FACTORY"
}  # fmt: skip
NO_LIMITS: Final = Limits()
NAMED_ACTIONS: Final = 3  # in the summary
STRATEGY_NAMES: Final = {
    Strategy.BALANCED.value: "lowest expected cost",
    Strategy.CAUTIOUS.value: "safest in the worst case",
    Strategy.NO_SPEND.value: "move only what we have",
    Strategy.DO_NOTHING.value: "do nothing",
}


class Step(StrEnum):
    ASSESS = "assess"
    INVESTIGATE = "investigate"
    PLAN = "plan"
    EXPLAIN = "explain"
    DECIDE = "decide"
    EXECUTE = "execute"
    LEARN = "learn"
    END = "end"


class AnalysisStore(Protocol):
    async def read(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> dict[str, Any]: ...

    async def save(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, sections: Mapping[str, Any]
    ) -> None:
        """Replace these sections and keep the others."""
        ...


@dataclass(frozen=True, slots=True)
class CaseServices:
    """Everything the steps use. Built once, in the composition root."""

    cases: DisruptionCases
    situations: SituationBuilder
    evidence: EvidenceIndex
    memory: EpisodicMemory
    planner: RecoveryPlanner
    plans: RecoveryPlans
    holds: SupplyHolds
    executor: PlanExecutor
    registry: EntityRegistry
    ledger: AssertionLedger
    analyses: AnalysisStore
    clock: Clock
    signal_reader: SignalReader | None = None  # None: keywords only
    explanation_writer: ExplanationWriter | None = None  # None: template only


class CaseWorkflow:
    def __init__(self, services: CaseServices) -> None:
        self._s = services

    # ----------------------------------------------------------------- assess

    async def assess(self, tenant: TenantId, case_id: DisruptionCaseId) -> Step:
        case = await self._s.cases.get(tenant, case_id)
        if not case.is_open:
            return Step.END
        situation = await self._s.situations.build(case)
        baseline = do_nothing(situation.network, situation.disruption, _scenarios(situation))
        await self._note_disruption(case, situation)
        await self._s.cases.investigate(tenant, case_id, _affected(situation, baseline))
        await self._s.analyses.save(
            tenant,
            case_id,
            _impact(situation, baseline),
        )
        return Step.INVESTIGATE

    async def _note_disruption(self, case: DisruptionCase, situation: Situation) -> None:
        """The disruption becomes part of the graph, so later cases can find it. Only what the
        report *names* is stated; what merely depends on it is derived when needed."""
        named = [n for n in situation.named if n.type_key in _AFFECTED_TYPES]
        if not named:
            return
        node = await self._s.registry.register(
            case.tenant_id,
            type_key="DISRUPTION",
            display_name=case.summary[:300],
            properties={"kind": case.kind.value},
            identifiers=[ExternalIdentifier(OWN_SYSTEM, str(case.id))],
        )
        sources = [Evidence(e) for e in sorted(case.evidence_ids, key=str)]
        for target in named:
            await self._s.ledger.assert_fact(
                case.tenant_id,
                Statement(
                    relation_key="AFFECTS",
                    source_id=node.node.id,
                    target_id=target.id,
                    evidence=sources,
                    properties={},
                    valid_from=case.detected_at,
                ),
            )

    # ------------------------------------------------------------ investigate

    async def investigate(self, tenant: TenantId, case_id: DisruptionCaseId) -> Step:
        case = await self._s.cases.get(tenant, case_id)
        situation = await self._s.situations.build(case)
        related = await self._s.situations.related_reports(situation)
        near = {**dict.fromkeys(related, 1), **dict.fromkeys(case.evidence_ids, 0)}
        question = " ".join([case.summary, *(n.display_name for n in situation.named)])
        found = await self._s.evidence.search(
            tenant, Question(text=question, near=near), limit=MAX_PASSAGES
        )
        cleaned = {p.id: without_instructions(p.text) for p in found}
        passages = [replace(p, text=cleaned[p.id][0]) for p in found]
        # Only reports about this disruption's parties say something about its cause; a passage
        # that merely shares words with it (another port's strike) must not.
        relevant = [p for p in passages if p.document_id in near]
        read_by = "keywords"
        observations = await KeywordSignalReader().read(relevant)
        if self._s.signal_reader is not None and relevant:
            try:
                observations = await self._s.signal_reader.read(relevant)
                read_by = "model"
            except Exception as error:  # the keyword reading stands
                logger.warning("signal model failed", extra={"error": type(error).__name__})
        diagnosis = diagnose(case.kind.value, [*observations, *structural_signals(situation)])
        similar = await self._s.memory.similar(
            tenant,
            kind=case.kind.value,
            cause=diagnosis.cause,
            entity_ids=situation.entity_ids,
            now=self._s.clock.now(),
        )
        await self._s.analyses.save(
            tenant,
            case_id,
            {
                "diagnosis": diagnosis_view(diagnosis) | {"read_by": read_by},
                "evidence": [
                    {
                        "document_id": str(p.document_id),
                        "source": p.source_name,
                        "title": p.title,
                        "text": p.text,
                        "withheld": list(cleaned[p.id][1]),
                        "received_at": p.received_at.isoformat(),
                        "distance": near.get(p.document_id),
                    }
                    for p in passages
                ],
                "similar": [
                    {
                        "case_id": str(r.episode.case_id),
                        "summary": r.episode.summary,
                        "succeeded": r.episode.succeeded,
                        "strategy": r.episode.strategy,
                        "actions": sorted(r.episode.actions),
                        "happened_at": r.episode.happened_at.isoformat(),
                        "because": list(r.because),
                    }
                    for r in similar
                    if r.episode.case_id != case_id
                ],
            },
        )
        return Step.PLAN

    # ------------------------------------------------------------------- plan

    async def plan(
        self,
        tenant: TenantId,
        case_id: DisruptionCaseId,
        *,
        limits: Limits | None = None,
        because: str | None = None,
    ) -> Step:
        """Find options with fresh data and propose the best one. ``limits`` None: as before."""
        case = await self._s.cases.get(tenant, case_id)
        if not case.is_open:
            return Step.END
        analysis = await self._s.analyses.read(tenant, case_id)
        plan = await self._s.plans.for_case(tenant, case_id)
        proposal = analysis.get("proposal")
        if (
            plan is not None and proposal is not None and limits is None and because is None
            and plan.status in (PlanStatus.VALIDATED, PlanStatus.APPROVED)
            and proposal["fingerprint"] == plan.fingerprint
        ):  # fmt: skip
            return Step.EXPLAIN  # this step already ran before a crash
        if limits is None:
            limits = limits_from(analysis["options"]["limits"]) if "options" in analysis else None
        limits = limits or NO_LIMITS
        situation = await self._s.situations.build(case)
        options = await asyncio.to_thread(
            find_options, self._s.planner, situation.network, situation.disruption,
            _scenarios(situation), limits,
        )  # fmt: skip
        baseline = do_nothing(situation.network, situation.disruption, _scenarios(situation))
        views = [
            option_view(o, actions_for(o, situation), situation, baseline, recommended=i == 0)
            for i, o in enumerate(options)
        ]
        await self._s.analyses.save(
            tenant,
            case_id,
            _impact(situation, baseline)
            | {
                "options": {
                    "computed_at": self._s.clock.now().isoformat(),
                    "limits": limits_view(limits),
                    "because": because,
                    "items": views,
                },
            },
        )
        await self.propose(case, situation, options[0], limits)
        return Step.EXPLAIN

    async def choose(self, tenant: TenantId, case_id: DisruptionCaseId, strategy: Strategy) -> None:
        """Propose another of the stored options. It is checked again on today's data first."""
        case = await self._s.cases.get(tenant, case_id)
        analysis = await self._s.analyses.read(tenant, case_id)
        stored = analysis.get("options", {"items": []})
        item = next((o for o in stored["items"] if o["strategy"] == strategy.value), None)
        if item is None:
            raise BusinessRuleError(f"there is no '{strategy}' option for this case")
        situation = await self._s.situations.build(case)
        limits = limits_from(stored["limits"])
        option, problems = _recheck(situation, item, limits)
        if problems:
            raise BusinessRuleError(
                "this option is no longer possible, plan again: " + "; ".join(problems)
            )
        await self.propose(case, situation, option, limits)

    async def propose(
        self, case: DisruptionCase, situation: Situation, option: Option, limits: Limits
    ) -> None:
        actions = actions_for(option, situation)
        if not actions:  # nothing is late and nothing needs doing: a person may close the case
            await self._s.plans.withdraw(case.tenant_id, case.id, "no action is needed any more")
            await self._s.analyses.save(
                case.tenant_id, case.id, {"proposal": None, "execution": None}
            )
            return
        if len(actions) > MAX_ACTIONS:
            raise BusinessRuleError(
                f"this plan needs {len(actions)} actions, more than {MAX_ACTIONS}"
            )
        baseline = do_nothing(situation.network, situation.disruption, _scenarios(situation))
        now = self._s.clock.now()
        content = PlanContent(
            actions=actions,
            estimated_cost=option.spend,
            rationale=_rationale(option, baseline),
            evidence_ids=case.evidence_ids,
            valid_until=now + timedelta(hours=situation.policy.plan_valid_hours),
            policy_version=situation.policy_version,
        )
        plan = await self._s.plans.propose(
            case.tenant_id, case.id, content, check(option, baseline, limits)
        )
        view = option_view(option, actions, situation, baseline, recommended=False)
        await self._s.analyses.save(
            case.tenant_id,
            case.id,
            {
                "proposal": view
                | {
                    "plan_id": str(plan.id),
                    "fingerprint": plan.fingerprint,
                    "limits": limits_view(limits),
                    "late_orders_if_nothing": len(baseline.likely.late_orders),
                },
                "execution": None,
            },
        )

    # ---------------------------------------------------------------- explain

    async def explain(self, tenant: TenantId, case_id: DisruptionCaseId) -> Step:
        analysis = await self._s.analyses.read(tenant, case_id)
        facts = _facts(analysis)
        context: CompiledContext | None = None
        try:
            context = compile_context(
                critical=facts,
                ranked=[
                    ContextItem(f"{e['title']}: {e['text']}", e["document_id"], untrusted=True)
                    for e in analysis["evidence"]
                ],
                max_tokens=CONTEXT_TOKENS,
            )
        except ContextOverflowError:
            logger.warning("facts exceed the context budget", extra={"case_id": str(case_id)})
        written = await explain(
            self._s.explanation_writer,
            context,
            [f"{f.text} [F{i}]" for i, f in enumerate(facts, start=1)],
        )
        await self._s.analyses.save(
            tenant,
            case_id,
            {
                "explanation": {
                    "text": written.text,
                    "written_by": written.written_by,
                    "rejected_because": written.rejected_because,
                    "sources": {
                        k: {"text": v.text, "source": v.source, "untrusted": v.untrusted}
                        for k, v in (context.sources if context else {}).items()
                    },
                    "omitted": context.omitted if context else None,
                    "context_tokens": context.estimated_tokens if context else None,
                }
            },
        )
        return Step.DECIDE

    # ---------------------------------------------------------- name what is affected

    async def name_affected(
        self, by: Principal, case_id: DisruptionCaseId, things: Collection[Mention]
    ) -> None:
        """A person says what the report is about. What it named and was found stays, what could
        not be found is replaced; then the case is worked out again from the start."""
        tenant = by.tenant_id
        case = await self._s.cases.get(tenant, case_id)
        found = await self._s.situations.resolve(tenant, {*case.mentions, *things})
        wrong = [not_found(m, found[m]) for m in sorted(things) if found[m].node is None]
        if wrong:
            raise BusinessRuleError("; ".join(wrong))
        known = [m for m, resolution in found.items() if resolution.node is not None]
        await self._s.cases.name_affected(tenant, case_id, known, by=by.user_id)
        await self.assess(tenant, case_id)
        await self.investigate(tenant, case_id)
        await self.plan(tenant, case_id, because=f"{by.name} said what is affected")
        await self.explain(tenant, case_id)

    # ----------------------------------------------------------------- decide

    async def decide(self, tenant: TenantId, case_id: DisruptionCaseId) -> Step:
        """What the case is waiting for is read from the domain, never from a message: a lost,
        late or repeated wake-up cannot execute anything that was not approved."""
        case = await self._s.cases.get(tenant, case_id)
        plan = await self._s.plans.for_case(tenant, case_id)
        if not case.is_open:
            attempts = await self._s.executor.attempts(tenant, plan.id) if plan else ()
            # Goods stay reserved only if we know they were used. Closing a plan that waited to be
            # carried out by hand means that it was not: what a person did book after all is in the
            # next import, while a transfer nobody made would hide a late order from other cases.
            execution = (await self._s.analyses.read(tenant, case_id)).get("execution") or {}
            if execution.get("result") != ExecutionResult.COMPLETED and not any(
                a.status is AttemptStatus.COMMITTED for a in attempts
            ):
                await self._s.holds.release(tenant, case_id)
            if case.status is CaseStatus.DISMISSED:  # a false alarm must not reach other cases
                await self._s.analyses.save(tenant, case_id, {"finding": None})
            return Step.END
        approved = plan is not None and plan.status is PlanStatus.APPROVED
        return Step.EXECUTE if approved else Step.DECIDE

    # ---------------------------------------------------------------- execute

    async def execute(self, tenant: TenantId, case_id: DisruptionCaseId) -> tuple[Step, str | None]:
        """The next step, and why planning must start again if it must."""
        case = await self._s.cases.get(tenant, case_id)
        plan = await self._s.plans.for_case(tenant, case_id)
        if plan is None or plan.status is not PlanStatus.APPROVED or not case.is_open:
            return Step.DECIDE, None
        analysis = await self._s.analyses.read(tenant, case_id)
        proposal = analysis.get("proposal")
        if proposal is None or proposal["fingerprint"] != plan.fingerprint:
            return Step.PLAN, "the approved plan's details were not found"
        if not self._s.executor.connected(tenant):
            return await self._by_hand(case, plan, analysis)
        attempts = await self._s.executor.attempts(tenant, plan.id)
        if not any(a.plan_fingerprint == plan.fingerprint for a in attempts):
            # Nothing sent yet: the world may have moved since the plan was made.
            problem = await self._reserve(case, plan, proposal)
            if problem is not None:
                return Step.PLAN, problem
        report = await self._s.executor.execute(
            tenant,
            plan.id,
            plan.fingerprint,
            [request_for(i, a) for i, a in enumerate(plan.content.actions)],
        )
        if report.result is ExecutionResult.REVERSED:
            await self._s.holds.release(tenant, case_id)
        await self._s.analyses.save(
            tenant,
            case_id,
            {
                "execution": {
                    "result": report.result.value,
                    "problem": report.problem,
                    "at": self._s.clock.now().isoformat(),
                }
            },
        )
        if report.result is ExecutionResult.NEEDS_ATTENTION:
            return Step.DECIDE, None
        return Step.LEARN, None

    async def _by_hand(
        self, case: DisruptionCase, plan: RecoveryPlan, analysis: Mapping[str, Any]
    ) -> tuple[Step, str | None]:
        """No ERP is connected: reserve the goods, show the actions as a list, and wait until a
        person says they are done (``CaseDecisions.confirm_done``)."""
        execution = analysis.get("execution")
        if execution is None:
            problem = await self._reserve(case, plan, analysis["proposal"])
            if problem is not None:
                return Step.PLAN, problem
            execution = {
                "result": ExecutionResult.BY_HAND.value,
                "problem": None,
                "at": self._s.clock.now().isoformat(),
            }
            await self._s.analyses.save(case.tenant_id, case.id, {"execution": execution})
        done = execution["result"] == ExecutionResult.COMPLETED
        return (Step.LEARN if done else Step.DECIDE), None

    async def confirm_done(self, tenant: TenantId, case_id: DisruptionCaseId) -> None:
        execution = (await self._s.analyses.read(tenant, case_id)).get("execution") or {}
        if execution.get("result") != ExecutionResult.BY_HAND:
            raise BusinessRuleError("this case has no plan that is being carried out by hand")
        done = execution | {"result": ExecutionResult.COMPLETED.value}
        await self._s.analyses.save(tenant, case_id, {"execution": done})

    async def _reserve(
        self, case: DisruptionCase, plan: RecoveryPlan, proposal: Mapping[str, Any]
    ) -> str | None:
        situation = await self._s.situations.build(case)
        option, problems = _recheck(situation, proposal, limits_from(proposal["limits"]))
        if not problems and option.spend != plan.content.estimated_cost:
            problems = (
                f"the cost is now {option.spend}, approved was {plan.content.estimated_cost}",
            )
        if problems:
            return "the data changed after the approval: " + "; ".join(problems)
        try:
            await self._s.holds.acquire(
                case.tenant_id,
                case.id,
                holds_for(option, situation.network),
                situation.capacity,
                instead_of=situation.broken,
                data_as_of=situation.data_as_of,
            )
        except SupplyTakenError as error:
            return str(error)
        return None

    # ------------------------------------------------------------------ learn

    async def learn(self, tenant: TenantId, case_id: DisruptionCaseId) -> Step:
        case = await self._s.cases.get(tenant, case_id)
        plan = await self._s.plans.for_case(tenant, case_id)
        analysis = await self._s.analyses.read(tenant, case_id)
        proposal, execution = analysis["proposal"], analysis["execution"]
        done = execution["result"] == ExecutionResult.COMPLETED
        summary = f"{'Carried out' if done else 'Could not be carried out'}: " + "; ".join(
            a["description"] for a in proposal["actions"]
        )
        entity_ids = frozenset(n["id"] for n in analysis["situation"]["named"]) | {
            f[1] for f in proposal["flows"]
        }
        await self._s.memory.remember(
            Episode(
                case_id=case_id,
                tenant_id=tenant,
                kind=case.kind.value,
                cause=analysis["diagnosis"]["cause"],
                entity_ids=entity_ids,
                actions=frozenset(a["parameters"]["operation"] for a in proposal["actions"]),
                strategy=proposal["strategy"],
                succeeded=done,
                predicted_cost=Decimal(proposal["expected_total"]["amount"]),
                predicted_late_orders=proposal["likely"]["late_orders"],
                late_orders_if_nothing=proposal["late_orders_if_nothing"],
                currency=proposal["spend"]["currency"],
                summary=summary[:2000],
                happened_at=self._s.clock.now(),
                promises=tuple(
                    Promise(o["id"], o["label"], datetime.fromisoformat(o["complete_at"]))
                    for o in proposal["likely"]["orders"]
                    if o["complete_at"]
                ),
            )
        )
        if not done:
            return Step.DECIDE  # a person decides what to try next
        if case.status is CaseStatus.INVESTIGATING and plan is not None and plan.approval:
            count = len(plan.content.actions)
            text = (
                f"The approved plan was carried out: {count} action{'s' if count != 1 else ''}, "
                f"{amount_text(plan.content.estimated_cost)}."
            )
            await self._s.cases.resolve(
                tenant,
                case_id,
                CaseResolution(ResolutionOutcome.RECOVERED, text, plan.id),
                by=plan.approval.approved_by,
            )
        return Step.END


# --------------------------------------------------------------------- pure helpers


def _scenarios(situation: Situation) -> tuple[Scenario, ...]:
    return tuple(Scenario(*s) for s in situation.policy.scenarios)


def _impact(situation: Situation, baseline: Option) -> dict[str, Any]:
    """Always saved together: the page and the explanation read both."""
    attributions = attribute(situation.network, situation.disruption)
    # "No order is late" is only true when it is known what the report is about.
    unclear = not any(o.late_orders for _, o in baseline.outcomes) and not (
        situation.named and situation.all_found
    )
    return {
        "situation": situation_view(situation),
        "finding": finding_view(situation),  # for other cases to count with
        "impact": outcome_view(baseline.likely, attributions)
        | {"expected_total": money(baseline.expected_total), "unclear": unclear},
    }


def _affected(situation: Situation, baseline: Option) -> AffectedEntities:
    network = situation.network
    return AffectedEntities(
        supplier_ids=frozenset(
            SupplierId(n.id.value) for n in situation.named if n.type_key == "SUPPLIER"
        ),
        shipment_ids=frozenset(ShipmentId.parse(s) for s in situation.disruption.delay_days),
        product_ids=frozenset(ProductId.parse(p) for p in network.products),
        customer_order_ids=frozenset(
            CustomerOrderId.parse(o.order_id) for o in baseline.likely.late_orders
        ),
    )


def _recheck(
    situation: Situation, stored: Mapping[str, Any], limits: Limits
) -> tuple[Option, tuple[str, ...]]:
    """A stored option, derived again from today's data, with every reason not to use it now."""
    strategy, plan = solution_from(stored, situation.network)
    scenarios = _scenarios(situation)
    option = assess(
        situation.network, situation.disruption, scenarios, strategy,
        plan.flows, plan.expedited, plan.cancelled, plan.moves,
    )  # fmt: skip
    baseline = do_nothing(situation.network, situation.disruption, scenarios)
    problems = [plain(p) for p in check(option, baseline, limits)]
    if baseline.dominates(option):
        problems.append("doing nothing is now at least as good")
    return option, tuple(dict.fromkeys(problems))


def _rationale(option: Option, baseline: Option) -> str:
    late, before = len(option.likely.late_orders), len(baseline.likely.late_orders)
    expected, worst = amount_text(baseline.expected_total), amount_text(baseline.worst_total)
    if option.strategy is Strategy.DO_NOTHING:
        return f"Nothing is moved or bought. Late orders: {before}. Expected cost: {expected}."
    return (
        f"Late orders: {late}{'' if late == before else f' instead of {before}'}. "
        f"Expected total cost {amount_text(option.expected_total)} instead of {expected}; "
        f"in the worst scenario {amount_text(option.worst_total)} instead of {worst}. "
        f"Spend now: {amount_text(option.spend)}."
        + (f" Not to be paid any more: {amount_text(option.saved)}." if option.saved.amount else "")
        + _sacrifice([o.label for o in made_later(option, baseline)])
    )


def _sacrifice(orders: Sequence[str]) -> str:
    if not orders:
        return ""
    named = ", ".join(orders[:NAMED_ACTIONS])
    more = f" and {len(orders) - NAMED_ACTIONS} more" if len(orders) > NAMED_ACTIONS else ""
    return f" This makes other orders later than if nobody acts: {named}{more}."


def _days(number: int) -> str:
    return f"{number} day{'' if number == 1 else 's'}"


def _facts(analysis: Mapping[str, Any]) -> list[ContextItem]:
    """The facts an explanation would be wrong without, as numbered sentences."""
    situation, impact = analysis["situation"], analysis["impact"]
    facts = []

    def fact(text: str, source: str) -> None:
        facts.append(ContextItem(text, source))

    delayed = [f"{s['label']} by {_days(s['delay_days'])}" for s in situation["shipments"]]
    if delayed:
        fact(f"Delayed: {', '.join(delayed)}.", "graph")
    if situation["stock_on_hold"]:
        fact(f"Stock on hold: {', '.join(situation['stock_on_hold'])}.", "graph")
    worse = money_from(impact["expected_total"])
    if impact["unclear"]:
        text = "It is not known what this affects, so nobody can say yet which orders are late."
    elif impact["late_orders"]:
        text = (
            f"If nobody acts, late orders: {impact['late_orders']} of {len(impact['orders'])}, "
            f"expected cost {amount_text(worse)}."
        )
    elif worse.amount:
        text = (
            "As estimated, no order is late. It could last longer: the expected cost if nobody "
            f"acts is {amount_text(worse)}."
        )
    else:
        text = "If nobody acts, no order is late."
    fact(text, "deduction")
    for order in [o for o in impact["orders"] if o["late_days"]][:5]:
        late, before = _days(order["late_days"]), order["without_disruption"]
        if order["complete_at"] is None:  # the days are how far ahead was looked, not a date
            text = f"{order['label']} would not be delivered, which counts as {late} late."
            why = " That is so without this disruption too." if before == order["late_days"] else ""
        else:
            text, why = f"{order['label']} would be {late} late.", ""
        if before and not why:
            why = f" It would be {_days(before)} late anyway."
        fact(text + why, "deduction")
    diagnosis = analysis["diagnosis"]
    first = diagnosis["hypotheses"][0]
    if diagnosis["verdict"] == "supported":
        fact(f"Most likely cause ({first['strength']} support): {first['label']}.", "abduction")
    else:
        fact(
            f"The cause is not established. To find out: {diagnosis['next_question']}", "abduction"
        )
    chosen = analysis.get("proposal")
    if chosen is None:
        fact(
            "What to do can be worked out once somebody says what is affected."
            if impact["unclear"]
            else "No action is needed.",
            "planner",
        )
    else:
        # What costs money or cannot be taken back first; the full list stands next to the decision.
        actions = sorted(
            chosen["actions"], key=lambda a: a["kind"] == ActionKind.REALLOCATE_INVENTORY
        )
        more = len(actions) - NAMED_ACTIONS
        fact(
            f"Proposed ({STRATEGY_NAMES[chosen['strategy']]}): "
            + "; ".join(a["description"] for a in actions[:NAMED_ACTIONS])
            + (f"; and {more} more" if more > 0 else "")
            + f". Spend now {amount_text(money_from(chosen['spend']))}, "
            f"late orders {chosen['likely']['late_orders']}, expected total cost "
            f"{amount_text(money_from(chosen['expected_total']))}, "
            f"worst case {amount_text(money_from(chosen['worst_total']))}."
            + _sacrifice(chosen["made_later"]),
            "planner",
        )
    for note in situation["assumptions"]:
        fact(f"Assumption: {note}.", "policy")
    for gap in situation["gaps"]:
        fact(f"Missing data: {gap}.", "graph")
    if not situation["gaps"]:  # said, so that nobody has to conclude it from silence
        fact("No data was missing.", "graph")
    return facts
