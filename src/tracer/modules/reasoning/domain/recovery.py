"""Recovery options: the vocabulary shared by the planner, its checker and the people choosing.

The delay is an estimate, so a plan is judged over several *scenarios* (it clears early, as
estimated, late), never only over the most likely one: optimising the single best guess and
stress-testing afterwards cannot find a hedge that was never generated.

An option is offered only if no other option is at least as good on all of: spend now, expected
total cost, worst-case total cost (Pareto dominance). A person sees a handful, not a frontier.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final, NamedTuple, Protocol

from tracer.modules.reasoning.domain.deduction import DAY, OrderOutcome, Outcome, evaluate, net
from tracer.modules.reasoning.domain.network import (
    Cut,
    Disruption,
    Flow,
    Move,
    Network,
    SourceKind,
    arrival,
    making_order,
)
from tracer.shared.errors import InvalidValueError
from tracer.shared.money import Money


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    percent: int  # weight; a tenant's assumption, not a measured probability
    extra_days: int  # added to every estimated delay
    purchase_days: int = 0  # a purchase made now comes this much later than its supplier says

    def of(self, disruption: Disruption) -> Disruption:
        """What the disruption looks like if this is what happens."""
        return disruption.later(self.extra_days, self.purchase_days)


DEFAULT_SCENARIOS: Final = (
    Scenario("clears early", 20, -2),
    Scenario("as estimated", 50, 0),
    Scenario("lasts longer", 30, 5, 2),
)


class Strategy(StrEnum):
    DO_NOTHING = "do_nothing"
    NO_SPEND = "no_spend"  # only reshuffle what we already have
    BALANCED = "balanced"  # lowest expected total cost
    CAUTIOUS = "cautious"  # lowest worst-case total cost


@dataclass(frozen=True, slots=True, kw_only=True)
class Limits:
    """What a planner insists on. Hard constraints for the planner *and* the checker."""

    max_spend: Money | None = None
    excluded_suppliers: frozenset[str] = frozenset()
    protected_orders: frozenset[str] = frozenset()  # must not end up later than doing nothing


@dataclass(frozen=True, slots=True, kw_only=True)
class Option:
    strategy: Strategy
    flows: tuple[Flow, ...]
    expedited: frozenset[str]
    cancelled: frozenset[Cut]  # of purchases on their way: bought elsewhere instead
    moves: frozenset[Move]  # planned productions that begin later
    outcomes: tuple[tuple[Scenario, Outcome], ...]
    proven_optimal: bool = True  # False: the solver's best answer when its time ran out

    @property
    def spend(self) -> Money:
        return self.outcomes[0][1].spend

    @property
    def saved(self) -> Money:
        return self.outcomes[0][1].saved

    @property
    def expected_total(self) -> Money:
        total = self.spend - self.saved
        for scenario, outcome in self.outcomes:
            total = total + outcome.penalty * (Decimal(scenario.percent) / 100)
        return total

    @property
    def worst_total(self) -> Money:
        return max((o.total_cost for _, o in self.outcomes), key=lambda m: m.amount)

    @property
    def likely(self) -> Outcome:
        return max(self.outcomes, key=lambda pair: pair[0].percent)[1]

    @property
    def violations(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(v for _, o in self.outcomes for v in o.violations))

    def dominates(self, other: "Option") -> bool:
        mine = (self.spend, self.expected_total, self.worst_total)
        theirs = (other.spend, other.expected_total, other.worst_total)
        return all(a <= b for a, b in zip(mine, theirs, strict=True)) and mine != theirs


class Solution(NamedTuple):
    flows: tuple[Flow, ...]
    expedited: frozenset[str] = frozenset()
    cancelled: frozenset[Cut] = frozenset()
    moves: frozenset[Move] = frozenset()
    proven_optimal: bool = True


class RecoveryPlanner(Protocol):
    """Finds options. Not trusted: every option is recomputed by ``assess`` and ``check``."""

    def solve(
        self,
        network: Network,
        disruption: Disruption,
        scenarios: Sequence[Scenario],
        limits: Limits,
        strategy: Strategy,
    ) -> Solution | None:
        """None if the limits leave no plan."""
        ...


def validate_scenarios(scenarios: Sequence[Scenario]) -> None:
    if not scenarios or sum(s.percent for s in scenarios) != 100:
        raise InvalidValueError("scenario weights must add up to 100 percent")


def assess(
    network: Network,
    disruption: Disruption,
    scenarios: Sequence[Scenario],
    strategy: Strategy,
    flows: Iterable[Flow],
    expedited: frozenset[str] = frozenset(),
    cancelled: frozenset[Cut] = frozenset(),
    moves: frozenset[Move] = frozenset(),
    *,
    proven_optimal: bool = True,
) -> Option:
    """What a set of flows leads to in every scenario, derived from first principles."""
    flows = tuple(sorted(flows))
    return Option(
        strategy=strategy,
        flows=flows,
        expedited=expedited,
        cancelled=cancelled,
        moves=moves,
        outcomes=tuple(
            (
                s,
                evaluate(network, s.of(disruption), flows, expedited, cancelled, moves),
            )
            for s in scenarios
        ),
        proven_optimal=proven_optimal,
    )


def do_nothing(network: Network, disruption: Disruption, scenarios: Sequence[Scenario]) -> Option:
    return assess(network, disruption, scenarios, Strategy.DO_NOTHING, net(network, disruption))


def made_later(option: Option, baseline: Option) -> tuple[OrderOutcome, ...]:
    """Orders that pay for this plan: later than if nobody acts."""
    before = {o.order_id: o.late_days for o in baseline.likely.orders}
    return tuple(o for o in option.likely.orders if o.late_days > before[o.order_id])


def decide_by(network: Network, disruption: Disruption, option: Option) -> datetime | None:
    """Until when the plan delivers what it promises: whatever starts with the decision (a
    transfer, a purchase, making something) must still be there on the day it was counted with.
    None: nothing waits."""
    needed = {o.order_id: o.due_at + o.late_days * DAY for o in option.likely.orders}
    consumers = network.consumers
    lots, sites = {lot.id: lot for lot in network.lots}, {s.id: s for s in network.sites}
    lead = {(o.supplier_id, o.product_id): o.lead_time_days for o in network.offers}
    times = [
        arrival(network, disruption, s, expedited=True)
        for s in network.shipments
        if s.id in option.expedited
    ]
    ready = {p.production_id: p.ready_at for p in option.likely.productions}
    served: dict[str, list[str]] = defaultdict(list)  # production -> who gets what it makes
    for flow in option.flows:
        if flow.source is SourceKind.PRODUCTION:
            served[flow.source_id].append(flow.order_id)
    for m in reversed(making_order(network.productions)):  # finished products first
        ends = [needed[i] for i in served[m.id] if i in needed]
        if ends:
            needed[m.id] = min(ends) - m.takes
            if not m.planned:
                if m.uses:  # its place on the machine is free now, nobody knows about later
                    needed[m.id] = min(needed[m.id], ready[m.id] - m.takes)
                times.append(needed[m.id])
    planned = {p.id: p.starts_at for p in network.productions}
    times += [planned[m.production_id] for m in option.moves]  # before it begins as planned
    for flow in set(option.flows) - set(net(network, disruption)):
        days = 0
        if flow.source in (SourceKind.SHIPMENT, SourceKind.PRODUCTION):
            continue  # it arrives when it arrives
        if flow.order_id not in needed:
            continue  # components of something nobody waits for
        if flow.source is SourceKind.OFFER:
            days = lead[flow.source_id, flow.product_id]
        elif consumers[flow.order_id].site_id not in (None, lots[flow.source_id].site_id):
            days = sites[lots[flow.source_id].site_id].transfer_days
        times.append(needed[flow.order_id] - timedelta(days=days))
    return min(times, default=None)


def check(option: Option, baseline: Option, limits: Limits) -> tuple[str, ...]:
    """Every reason this option must not be proposed or executed; empty means it may."""
    problems = list(option.violations)
    if limits.max_spend is not None and option.spend > limits.max_spend:
        problems.append(f"MAX_SPEND: {option.spend} is more than {limits.max_spend}")
    problems += [
        f"EXCLUDED_SUPPLIER: {flow.source_id} must not be used"
        for flow in option.flows
        if flow.source is SourceKind.OFFER and flow.source_id in limits.excluded_suppliers
    ]
    before = {o.order_id: o.late_days for o in baseline.likely.orders}
    problems += [
        f"PROTECTED_ORDER: {o.label} would be {o.late_days} days late instead of "
        f"{before[o.order_id]}"
        for o in made_later(option, baseline)
        if o.order_id in limits.protected_orders
    ]
    return tuple(dict.fromkeys(problems))


def find_options(
    planner: RecoveryPlanner,
    network: Network,
    disruption: Disruption,
    scenarios: Sequence[Scenario],
    limits: Limits,
) -> tuple[Option, ...]:
    """Verified, non-dominated options, best expected total first. Always at least DO_NOTHING."""
    validate_scenarios(scenarios)
    baseline = do_nothing(network, disruption, scenarios)
    if baseline.worst_total.amount == 0:
        return (baseline,)  # nothing is late in any scenario
    found = [baseline]
    for strategy in (Strategy.BALANCED, Strategy.NO_SPEND, Strategy.CAUTIOUS):
        solved = planner.solve(network, disruption, scenarios, limits, strategy)
        if solved is None:
            continue
        option = assess(
            network, disruption, scenarios, strategy, solved.flows, solved.expedited,
            solved.cancelled, solved.moves, proven_optimal=solved.proven_optimal,
        )  # fmt: skip
        if not check(option, baseline, limits):
            found.append(option)
    unique: dict[tuple[Money, Money, Money], Option] = {}
    for option in found:
        key = (option.spend, option.expected_total, option.worst_total)
        unique.setdefault(key, option)  # equal value: the first, so doing nothing wins a tie
    kept = [
        o
        for o in unique.values()
        if o.strategy is Strategy.DO_NOTHING or not any(p.dominates(o) for p in unique.values())
    ]
    return tuple(sorted(kept, key=lambda o: (o.expected_total.amount, o.spend.amount)))
