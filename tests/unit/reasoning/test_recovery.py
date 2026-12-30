"""The CP-SAT planner: known answers, limits, and random networks against the checker."""

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.networks import PUMP, lot, network, offer, order, shipment, usd
from tracer.modules.reasoning.adapters.cp_sat_planner import CpSatPlanner
from tracer.modules.reasoning.domain.network import Disruption, Reservation, SourceKind
from tracer.modules.reasoning.domain.recovery import (
    DEFAULT_SCENARIOS,
    Limits,
    Option,
    Scenario,
    Strategy,
    check,
    do_nothing,
    find_options,
)
from tracer.shared.errors import InvalidValueError

SURE = (Scenario("as estimated", 100, 0),)
PLANNER = CpSatPlanner()
NO_LIMITS = Limits()


def by_strategy(options: tuple[Option, ...]) -> dict[Strategy, Option]:
    return {o.strategy: o for o in options}


def test_a_hedge_is_found_that_optimising_the_likely_case_would_miss() -> None:
    """70 %: no delay, waiting is free. 30 %: 10 days late, 100,000 lost. Expediting costs 12,000.
    Judged on the likely case alone waiting wins; judged on expected cost expediting does."""
    world = network(
        shipments=(shipment("S", 5, arrives=1, expedite_cost=usd(12_000), expedite_days_saved=20),),
        orders=(order("A", 5, due=2, penalty=10_000),),
    )
    disruption = Disruption({"S": 1})
    likely_only = find_options(PLANNER, world, disruption, SURE, NO_LIMITS)
    assert [o.strategy for o in likely_only] == [Strategy.DO_NOTHING]

    uncertain = (Scenario("clears", 70, 0), Scenario("drags on", 30, 10))
    best = find_options(PLANNER, world, disruption, uncertain, NO_LIMITS)[0]
    assert best.expedited == {"S"}
    assert best.expected_total == usd(12_000)
    assert best.worst_total == usd(12_000)


def test_free_reshuffling_is_offered_next_to_paid_options() -> None:
    """The urgent, expensive order can take the stock reserved for one that is due much later."""
    world = network(
        lots=(lot("L", 10),),
        reservations=(Reservation(lot_id="L", order_id="relaxed", quantity=Decimal(10)),),
        shipments=(shipment("S", 10, arrives=1),),
        orders=(order("urgent", 10, due=2, penalty=500), order("relaxed", 10, due=9, penalty=10)),
        offers=(offer("supplier", 30, days=1),),
    )
    options = by_strategy(find_options(PLANNER, world, Disruption({"S": 6}), SURE, NO_LIMITS))
    assert options[Strategy.DO_NOTHING].expected_total == usd(2500)
    best = min(options.values(), key=lambda o: o.expected_total.amount)
    assert best.spend == usd(0)
    assert best.expected_total == usd(0)
    assert {(f.order_id, f.source_id) for f in best.flows} == {("urgent", "L"), ("relaxed", "S")}


def test_normal_and_expedited_goods_share_one_shipment() -> None:
    world = network(
        shipments=(shipment("S", 5, arrives=1, expedite_cost=usd(1), expedite_days_saved=5),),
        orders=(order("A", 5, due=2), order("B", 5, due=2)),
    )
    for option in find_options(PLANNER, world, Disruption({"S": 5}), SURE, NO_LIMITS):
        assert sum(f.quantity for f in option.flows) <= 5


def test_a_minimum_order_is_respected() -> None:
    world = network(
        orders=(order("A", 5, due=3), order("B", 4, due=3)),
        offers=(offer("supplier", 1, days=1, minimum=7),),
    )
    best = find_options(PLANNER, world, Disruption(), SURE, NO_LIMITS)[0]
    assert best.expected_total == usd(9)
    small = network(orders=(order("A", 5, due=3),), offers=(offer("s", 1, days=1, minimum=7),))
    options = find_options(PLANNER, small, Disruption(), SURE, NO_LIMITS)
    assert [o.strategy for o in options] == [Strategy.DO_NOTHING]


def test_a_planners_limits_are_hard() -> None:
    world = network(
        lots=(lot("L", 5),),
        reservations=(Reservation(lot_id="L", order_id="vip", quantity=Decimal(5)),),
        shipments=(shipment("S", 5, arrives=1),),
        orders=(order("vip", 5, due=2, penalty=1), order("big", 5, due=2, penalty=900)),
        offers=(offer("cheap", 10, days=1), offer("trusted", 20, days=1)),
    )
    late = Disruption({"S": 5})

    def best(**limits: object) -> Option:
        return find_options(PLANNER, world, late, SURE, Limits(**limits))[0]  # type: ignore[arg-type]

    assert best().spend == usd(0)  # takes the stock from the vip order
    protected = frozenset({"vip"})
    assert best(protected_orders=protected).spend == usd(50)
    without_cheap = best(protected_orders=protected, excluded_suppliers=frozenset({"cheap"}))
    assert without_cheap.spend == usd(100)
    capped = best(protected_orders=protected, max_spend=usd(49))
    assert capped.spend == usd(0)
    assert capped.expected_total == usd(3600)


def test_the_checker_refuses_what_breaks_a_limit() -> None:
    world = network(orders=(order("A", 5, due=3),), offers=(offer("s", 10, days=1),))
    baseline = do_nothing(world, Disruption(), SURE)
    option = find_options(PLANNER, world, Disruption(), SURE, NO_LIMITS)[0]
    limits = Limits(max_spend=usd(1), excluded_suppliers=frozenset({"s"}))
    rules = {p.split(":")[0] for p in check(option, baseline, limits)}
    assert rules == {"MAX_SPEND", "EXCLUDED_SUPPLIER"}
    assert check(option, baseline, NO_LIMITS) == ()


def test_scenario_weights_must_be_complete() -> None:
    with pytest.raises(InvalidValueError, match="100"):
        find_options(PLANNER, network(), Disruption(), (Scenario("half", 50, 0),), NO_LIMITS)


small = st.integers(min_value=1, max_value=6)


@settings(max_examples=25, deadline=None)
@given(
    stock=st.lists(st.tuples(small, st.sampled_from(["north", "south"])), max_size=2),
    inbound=st.lists(st.tuples(small, small, st.integers(0, 5)), max_size=2),
    demand=st.lists(st.tuples(small, small, st.integers(1, 90)), min_size=1, max_size=3),
    price=st.integers(1, 60),
)
def test_no_random_network_yields_an_impossible_or_worse_plan(
    stock: list[tuple[int, str]],
    inbound: list[tuple[int, int, int]],
    demand: list[tuple[int, int, int]],
    price: int,
) -> None:
    """The checker recomputes everything itself, so agreement is evidence, not an echo."""
    world = network(
        lots=tuple(lot(f"L{i}", q, site) for i, (q, site) in enumerate(stock)),
        shipments=tuple(
            shipment(f"S{i}", q, arrives, expedite_cost=usd(40), expedite_days_saved=3)
            for i, (q, arrives, _) in enumerate(inbound)
        ),
        orders=tuple(order(f"O{i}", q, due, p) for i, (q, due, p) in enumerate(demand)),
        offers=(offer("supplier", price, days=2, available=8, minimum=3),),
    )
    disruption = Disruption({f"S{i}": d for i, (_, _, d) in enumerate(inbound)})
    options = find_options(PLANNER, world, disruption, DEFAULT_SCENARIOS, NO_LIMITS)
    baseline = by_strategy(options)[Strategy.DO_NOTHING]
    solved = PLANNER.solve(world, disruption, DEFAULT_SCENARIOS, NO_LIMITS, Strategy.BALANCED)
    assert solved is not None
    for option in options:
        assert check(option, baseline, NO_LIMITS) == ()
        assert option.proven_optimal
    assert options[0].expected_total <= baseline.expected_total
    # What the solver claims to have found is what the checker says it is worth.
    balanced = by_strategy(options).get(Strategy.BALANCED, options[0])
    assert balanced.expected_total == options[0].expected_total


def test_the_plan_is_the_cheapest_of_every_possible_plan() -> None:
    """Exhaustive search over a tiny network as an independent oracle."""
    from itertools import product as every

    from tracer.modules.reasoning.domain.network import Flow
    from tracer.modules.reasoning.domain.recovery import assess

    world = network(
        lots=(lot("L", 2, "south"),),
        shipments=(shipment("S", 3, arrives=1, expedite_cost=usd(25), expedite_days_saved=4),),
        orders=(order("A", 3, due=1, penalty=30), order("B", 2, due=2, penalty=11)),
        offers=(offer("supplier", 9, days=2, available=4, minimum=2),),
    )
    late = Disruption({"S": 3})
    sources = [(SourceKind.LOT, "L"), (SourceKind.SHIPMENT, "S"), (SourceKind.OFFER, "supplier")]
    cheapest = None
    for quantities in every(range(4), repeat=6):
        flows = [
            Flow(o, PUMP, kind, source, Decimal(q))
            for (o, (kind, source)), q in zip(every("AB", sources), quantities, strict=True)
            if q
        ]
        for fast in (frozenset[str](), frozenset({"S"})):
            option = assess(world, late, DEFAULT_SCENARIOS, Strategy.BALANCED, flows, fast)
            if not option.violations and (cheapest is None or option.expected_total < cheapest):
                cheapest = option.expected_total
    assert find_options(PLANNER, world, late, DEFAULT_SCENARIOS, NO_LIMITS)[0].expected_total == (
        cheapest
    )
