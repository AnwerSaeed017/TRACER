"""What a case analysis looks like when stored and shown: plain JSON, amounts as strings.

Only what code decided is read back: the planner's flows (``solution_from``) and what a disruption
changes (``finding_from``). Everything else is for people, never input to a decision.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from tracer.modules.decisioning.domain.values import PlannedAction
from tracer.modules.orchestration.application.assembly import Finding, Situation
from tracer.modules.reasoning.domain.abduction import Diagnosis, Hypothesis, Observation
from tracer.modules.reasoning.domain.counterfactual import Attribution, attribute
from tracer.modules.reasoning.domain.deduction import Outcome, net
from tracer.modules.reasoning.domain.network import (
    NO_DISRUPTION,
    Cut,
    Disruption,
    Flow,
    Move,
    Network,
    SourceKind,
)
from tracer.modules.reasoning.domain.recovery import (
    Limits,
    Option,
    Scenario,
    Solution,
    Strategy,
    decide_by,
    made_later,
)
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
        "productions": [
            {
                "label": p.label,
                "product_id": p.product_id,
                "quantity": number(p.quantity),
                "ready_at": p.ready_at.isoformat(),
                "because": list(p.because),
            }
            for p in outcome.productions
        ],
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


def option_view(
    option: Option,
    actions: Sequence[PlannedAction],
    situation: Situation,
    baseline: Option,
    *,
    recommended: bool,
) -> Json:
    until = decide_by(situation.network, situation.disruption, option)
    return {
        "strategy": option.strategy.value,
        "recommended": recommended,
        "spend": money(option.spend),
        "saved": money(option.saved),
        "expected_total": money(option.expected_total),
        "worst_total": money(option.worst_total),
        "proven_optimal": option.proven_optimal,
        "decide_by": until.isoformat() if until else None,
        "made_later": [o.label for o in made_later(option, baseline)],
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
        "flows": _flows_view(option.flows),
        "expedited": sorted(option.expedited),
        "cancelled": [
            [c.shipment_id, c.product_id, number(c.quantity)] for c in sorted(option.cancelled)
        ],
        "moves": [[m.production_id, m.starts_at.isoformat()] for m in sorted(option.moves)],
    }


def _flows_view(flows: Sequence[Flow]) -> list[list[str]]:
    return [
        [f.order_id, f.product_id, f.source.value, f.source_id, number(f.quantity)] for f in flows
    ]


def solution_from(data: Mapping[str, Any], network: Network) -> tuple[Strategy, Solution]:
    flows = tuple(
        Flow(order, product, SourceKind(kind), source, Decimal(quantity))
        for order, product, kind, source, quantity in data["flows"]
    )
    carries = {s.id: s.carries for s in network.shipments}
    cuts: set[Cut] = set()
    for cancelled in data.get("cancelled", ()):
        if isinstance(cancelled, str):  # stored when a purchase could only be cancelled whole
            goods = carries.get(cancelled) or {"": Decimal(0)}
            cuts |= {Cut(cancelled, product, quantity) for product, quantity in goods.items()}
        else:
            shipment, product, amount = cancelled
            cuts.add(Cut(shipment, product, Decimal(amount)))
    return Strategy(data["strategy"]), Solution(
        flows,
        frozenset(data["expedited"]),
        frozenset(cuts),
        frozenset(Move(p, datetime.fromisoformat(at)) for p, at in data.get("moves", ())),
    )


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


@dataclass(frozen=True, slots=True)
class Headline:
    """What a list of cases shows of an analysis. Costs are expected totals over the scenarios,
    as in the comparison of options: the same case never has two costs."""

    late_orders: int | None = None  # if nobody acts
    if_nothing: Json | None = None
    proposal: str | None = None
    late_with_plan: int | None = None
    spend: Json | None = None
    with_plan: Json | None = None  # spend, and what the delays it leaves are expected to cost
    execution: str | None = None
    decide_by: str | None = None
    unclear: bool = False  # nobody knows what is affected: no number would be true


def headline_of(analysis: Mapping[str, Any]) -> Headline:
    impact, proposal = analysis.get("impact") or {}, analysis.get("proposal")
    unclear = bool(impact.get("unclear"))
    return Headline(
        late_orders=None if unclear else impact.get("late_orders"),
        if_nothing=None if unclear else impact.get("expected_total"),
        unclear=unclear,
        execution=(analysis.get("execution") or {}).get("result"),
        **(
            {
                "proposal": proposal["strategy"],
                "late_with_plan": proposal["likely"]["late_orders"],
                "spend": proposal["spend"],
                "with_plan": proposal["expected_total"],
                "decide_by": proposal.get("decide_by"),
            }
            if proposal
            else {}
        ),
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
        # To draw how goods reach each order: what was meant to happen, what the disruption hits,
        # and a name for every id in this and in the options' flows.
        "intended": _flows_view(net(network, NO_DISRUPTION)),
        "hit": sorted(
            {i for i, days in delays.items() if days}
            | situation.disruption.unusable_lots
            | situation.disruption.unavailable_suppliers
        ),
        "names": {s.id: s.label for s in network.shipments}
        | {lot.id: lot.label for lot in network.lots}
        | {o.supplier_id: o.label for o in network.offers}
        | {p.id: p.label for p in network.productions if p.planned}
        | dict(network.products),
    }


def scenarios_of(situation: Situation) -> tuple[Scenario, ...]:
    return tuple(Scenario(*s) for s in situation.policy.scenarios)


def impact_view(situation: Situation, baseline: Option) -> Json:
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
