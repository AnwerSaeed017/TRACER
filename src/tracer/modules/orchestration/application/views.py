"""What a case analysis looks like when stored and shown: plain JSON, amounts as strings.

Only what code decided is read back: the planner's flows (``flows_from``) and what a disruption
changes (``finding_from``). Everything else is for people, never input to a decision.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from tracer.modules.decisioning.domain.values import PlannedAction
from tracer.modules.orchestration.application.situation import Finding, Situation
from tracer.modules.reasoning.domain.abduction import Diagnosis, Hypothesis, Observation
from tracer.modules.reasoning.domain.counterfactual import Attribution
from tracer.modules.reasoning.domain.deduction import Outcome
from tracer.modules.reasoning.domain.network import Disruption, Flow, SourceKind
from tracer.modules.reasoning.domain.recovery import Limits, Option, Strategy
from tracer.shared.money import Money

type Json = dict[str, Any]


def number(value: Decimal) -> str:
    return f"{value.normalize():f}"


def money(value: Money) -> Json:
    return {"amount": f"{value.amount:.2f}", "currency": value.currency}


def money_from(data: Mapping[str, str]) -> Money:
    return Money.of(data["amount"], data["currency"])


def plain(problem: str) -> str:
    """A rule violation for people: "MAX_SPEND: 9 is more than 5" without the rule's code."""
    code, _, text = problem.partition(": ")
    return text if text and code.isupper() else problem


def amount_text(value: Money) -> str:
    """For sentences: "3,000 USD", "12.50 USD"."""
    return f"{value.amount:,.2f}".removesuffix(".00") + f" {value.currency}"


def outcome_view(outcome: Outcome, attributions: Sequence[Attribution] = ()) -> Json:
    why = {a.order_id: a for a in attributions}
    return {
        "late_orders": len(outcome.late_orders),
        "penalty": money(outcome.penalty),
        "orders": [
            {
                "id": o.order_id,
                "label": o.label,
                "customer": o.customer,
                "due_at": o.due_at.isoformat(),
                "complete_at": o.complete_at.isoformat() if o.complete_at else None,
                "late_days": o.late_days,
                "penalty": money(o.penalty),
                "because": list(o.because),
                "without_disruption": why[o.order_id].late_days_without
                if o.order_id in why
                else None,
                "caused_by": list(why[o.order_id].causes) if o.order_id in why else [],
                "joint": o.order_id in why and why[o.order_id].joint,
            }
            for o in outcome.orders
        ],
    }


def option_view(option: Option, actions: Sequence[PlannedAction], *, recommended: bool) -> Json:
    return {
        "strategy": option.strategy.value,
        "recommended": recommended,
        "spend": money(option.spend),
        "expected_total": money(option.expected_total),
        "worst_total": money(option.worst_total),
        "proven_optimal": option.proven_optimal,
        "likely": outcome_view(option.likely),
        "scenarios": [
            {
                "name": s.name,
                "percent": s.percent,
                "late_orders": len(o.late_orders),
                "penalty": money(o.penalty),
                "total": money(o.total_cost),
            }
            for s, o in option.outcomes
        ],
        "actions": [
            {"kind": a.kind.value, "description": a.description, "parameters": dict(a.parameters)}
            for a in actions
        ],
        "flows": [
            [f.order_id, f.product_id, f.source.value, f.source_id, number(f.quantity)]
            for f in option.flows
        ],
        "expedited": sorted(option.expedited),
    }


def flows_from(data: Mapping[str, Any]) -> tuple[Strategy, tuple[Flow, ...], frozenset[str]]:
    flows = tuple(
        Flow(order, product, SourceKind(kind), source, Decimal(quantity))
        for order, product, kind, source, quantity in data["flows"]
    )
    return Strategy(data["strategy"]), flows, frozenset(data["expedited"])


def limits_view(limits: Limits) -> Json:
    return {
        "max_spend": None if limits.max_spend is None else money(limits.max_spend),
        "excluded_suppliers": sorted(limits.excluded_suppliers),
        "protected_orders": sorted(limits.protected_orders),
    }


def limits_from(data: Mapping[str, Any]) -> Limits:
    spend = data["max_spend"]
    return Limits(
        max_spend=None if spend is None else money_from(spend),
        excluded_suppliers=frozenset(data["excluded_suppliers"]),
        protected_orders=frozenset(data["protected_orders"]),
    )


def finding_view(situation: Situation) -> Json:
    disruption = situation.disruption
    return {
        "case": situation.case.summary[:80],
        "until": situation.lasts_until.isoformat(),
        "delay_days": dict(disruption.delay_days),
        "unusable_lots": sorted(disruption.unusable_lots),
        "unavailable_suppliers": sorted(disruption.unavailable_suppliers),
    }


def finding_from(data: Mapping[str, Any]) -> Finding:
    return Finding(
        data["case"],
        Disruption(
            data["delay_days"],
            frozenset(data["unusable_lots"]),
            frozenset(data["unavailable_suppliers"]),
        ),
    )


def situation_view(situation: Situation) -> Json:
    delays, network = situation.disruption.delay_days, situation.network
    return {
        "data_as_of": situation.data_as_of.isoformat() if situation.data_as_of else None,
        "policy_version": situation.policy_version,
        "assumptions": list(situation.assumptions),
        "gaps": list(situation.gaps),
        "named": [
            {"id": str(n.id), "type": n.type_key, "label": n.display_name} for n in situation.named
        ],
        "shipments": [
            {
                "id": s.id,
                "label": s.label,
                "arrives_at": s.arrives_at.isoformat(),  # before the delay
                "delay_days": delays[s.id],
            }
            for s in network.shipments
            if s.id in delays
        ],
        "stock_on_hold": [
            lot.label for lot in network.lots if lot.id in situation.disruption.unusable_lots
        ],
        "suppliers": [
            {"id": i, "label": label}
            for i, label in sorted({(o.supplier_id, o.label) for o in network.offers})
        ],
    }


def _strength(probability: float) -> str:
    """Bands, not percentages: the odds behind them are expert-set, not measured."""
    return "strong" if probability >= 0.75 else "moderate" if probability >= 0.4 else "weak"


def diagnosis_view(diagnosis: Diagnosis) -> Json:
    def seen(observations: Sequence[Observation]) -> list[Json]:
        return [
            {
                "signal": o.signal,
                "present": o.present,
                "evidence_id": o.evidence_id,
                "quote": o.quote,
            }
            for o in observations
        ]

    def hypothesis(h: Hypothesis) -> Json:
        return {
            "cause": h.cause,
            "label": h.label,
            "strength": _strength(h.probability),
            "score": h.probability,
            "supported_by": seen(h.supported_by),
            "weakened_by": seen(h.weakened_by),
        }

    return {
        "verdict": diagnosis.verdict.value,
        "cause": diagnosis.cause,
        "next_question": diagnosis.next_question,
        "hypotheses": [hypothesis(h) for h in diagnosis.hypotheses[:4]],
    }
