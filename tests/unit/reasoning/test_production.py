"""Packs, cancelled purchases and things that are made here: known answers, every possible plan of a
tiny factory, and random factories against the checker."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from itertools import product as every

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.networks import PUMP, day, lot, network, offer, order, production, shipment, usd
from tracer.modules.reasoning.adapters.cp_sat_planner import CpSatPlanner
from tracer.modules.reasoning.domain.deduction import evaluate, net
from tracer.modules.reasoning.domain.network import (
    NO_DISRUPTION,
    Cut,
    Disruption,
    Flow,
    Network,
    Reservation,
    Site,
    SourceKind,
)
from tracer.modules.reasoning.domain.recovery import (
    DEFAULT_SCENARIOS,
    Limits,
    Option,
    Scenario,
    Strategy,
    assess,
    check,
    decide_by,
    do_nothing,
    find_options,
)
from tracer.shared.errors import InvalidValueError
from tracer.shared.money import Money

SURE = (Scenario("as estimated", 100, 0),)
PLANNER = CpSatPlanner()
LOT, OFFER, MADE = SourceKind.LOT, SourceKind.OFFER, SourceKind.PRODUCTION


def best(world: Network, disruption: Disruption, **limits: object) -> Option:
    return find_options(PLANNER, world, disruption, SURE, Limits(**limits))[0]  # type: ignore[arg-type]


# --------------------------------------------------------------------------- packs


def test_what_comes_in_packs_is_paid_for_in_packs() -> None:
    world = network(
        orders=(order("A", 10, due=3), order("B", 5, due=3)),
        offers=(offer("supplier", 30, days=1, pack=12),),
    )
    option = best(world, NO_DISRUPTION)
    assert option.spend == usd(60)  # 15 pieces: two packs of 12
    assert sum(f.quantity for f in option.flows) == 15


def test_a_supplier_with_less_than_a_pack_cannot_deliver_one() -> None:
    world = network(
        orders=(order("A", 10, due=3),), offers=(offer("s", 30, days=1, pack=12, available=11),)
    )
    assert best(world, NO_DISRUPTION).strategy is Strategy.DO_NOTHING
    flow = [Flow("A", PUMP, OFFER, "s", Decimal(10))]
    assert evaluate(world, NO_DISRUPTION, flow).violations[0].startswith("SUPPLY")


# -------------------------------------------------------------------- cancellation


def test_a_late_purchase_is_cancelled_when_its_fee_is_less_than_its_worth() -> None:
    """Waiting costs 10 x 100. Buying again costs 900; without cancelling that is hardly worth it.
    With it the late goods need not be paid: 900 + 50 fee - 800."""

    def world(fee: int) -> Network:
        late = shipment("S", 10, arrives=1, cancel_fee=usd(fee), value=usd(800))
        return network(
            shipments=(late,), orders=(order("A", 10, due=2),), offers=(offer("s", 90, days=1),)
        )

    option = best(world(50), Disruption({"S": 11}))
    assert option.cancelled == {Cut("S", PUMP, Decimal(10))}
    assert (option.spend, option.saved, option.expected_total) == (usd(950), usd(800), usd(150))
    option = best(world(799), Disruption({"S": 11}))
    assert option.cancelled  # one dollar is a dollar
    option = best(world(801), Disruption({"S": 11}))
    assert option.cancelled == frozenset()
    assert option.expected_total == usd(900)


def test_only_what_is_replaced_is_cancelled() -> None:
    """The shipment also brings 40 for stock. Nobody asked for them today, someone will. What the
    ten alone cost is not known, so it is all or nothing."""
    late = shipment("S", 50, arrives=1, cancel_fee=usd(0), value=usd(4000))
    world = network(
        shipments=(late,), orders=(order("A", 10, due=2),), offers=(offer("s", 90, days=1),)
    )
    assert best(world, Disruption({"S": 11})).cancelled == frozenset()
    everything = frozenset({Cut("S", PUMP, Decimal(50))})
    dropped = evaluate(world, NO_DISRUPTION, [], cancelled=everything)
    assert dropped.violations[0].startswith("REPLACED")
    counted_on = evaluate(world, NO_DISRUPTION, net(world, NO_DISRUPTION), cancelled=everything)
    assert any(v.startswith("CANCELLED") for v in counted_on.violations)
    a_part = frozenset({Cut("S", PUMP, Decimal(10))})
    assert "CANCEL_POSSIBLE" in evaluate(world, NO_DISRUPTION, [], cancelled=a_part).violations[0]


def test_part_of_a_purchase_is_cancelled_and_the_rest_still_comes() -> None:
    """Ten of fifty are needed on day 2. They are bought elsewhere for 900 and need not be paid
    here (10 x 80); the supplier wants 50 for changing the purchase."""
    late = shipment(
        "S",
        50,
        arrives=1,
        cancel_fee=usd(50),
        line_values={PUMP: usd(4000)},
        packs={PUMP: Decimal(5)},
    )
    world = network(
        shipments=(late,),
        orders=(order("A", 10, due=2), order("B", 40, due=30)),
        offers=(offer("s", 90, days=1),),
    )
    disruption = Disruption({"S": 11})
    option = best(world, disruption)
    assert option.cancelled == {Cut("S", PUMP, Decimal(10))}
    assert (option.spend, option.saved, option.likely.late_days) == (usd(950), usd(800), 0)

    def problem(quantity: int, flows: tuple[Flow, ...] = option.flows) -> str:
        cut = frozenset({Cut("S", PUMP, Decimal(quantity))})
        return " ".join(evaluate(world, disruption, flows, cancelled=cut).violations)

    assert problem(10) == ""
    assert "CANCELLED" in problem(15)  # B counts on 40
    assert "CANCEL_POSSIBLE" in problem(7)  # sold in boxes of five
    assert "CANCEL_POSSIBLE" in problem(55)
    assert "CANCEL_POSSIBLE" in problem(0)


def test_a_part_that_has_no_exact_price_is_never_said_to_save_more() -> None:
    late = shipment("S", 3, arrives=1, cancel_fee=usd(0), line_values={PUMP: usd(100)})
    world = network(
        shipments=(late,),
        orders=(order("A", 2, due=2),),
        offers=(offer("s", 9, days=1, available=2),),
    )
    option = best(world, Disruption({"S": 11}))
    assert option.cancelled == {Cut("S", PUMP, Decimal(2))}
    assert option.saved == Money.of("66.66", "USD")
    whole = frozenset({Cut("S", PUMP, Decimal(3))})
    assert evaluate(world, NO_DISRUPTION, [], cancelled=whole).saved == usd(100)


def test_one_line_of_a_purchase_is_cancelled_and_the_fee_is_paid_once() -> None:
    late = shipment(
        "S", 10, arrives=1, cancel_fee=usd(20),
        line_values={PUMP: usd(800), "motor": usd(500), "valve": usd(70)},
    )  # fmt: skip
    late = replace(late, carries={**late.carries, "motor": Decimal(5), "valve": Decimal(7)})
    world = network(
        shipments=(late,),
        orders=(order("A", 10, due=2), order("B", {"motor": 5}, due=2)),
        offers=(offer("s", 90, days=1), offer("t", 100, days=1, product="motor")),
    )
    option = best(world, Disruption({"S": 11}))  # the valves nobody asked for still come
    assert option.cancelled == {Cut("S", PUMP, Decimal(10)), Cut("S", "motor", Decimal(5))}
    assert (option.spend, option.saved) == (usd(900 + 500 + 20), usd(1300))


def test_a_purchase_that_also_brings_something_unneeded_is_not_cancelled_as_a_whole() -> None:
    late = shipment("S", 10, arrives=1, cancel_fee=usd(0), value=usd(5000))
    late = replace(late, carries={**late.carries, "valve": Decimal(7)})
    world = network(
        shipments=(late,), orders=(order("A", 10, due=2),), offers=(offer("s", 90, days=1),)
    )
    option = best(world, Disruption({"S": 11}))
    assert (option.cancelled, option.likely.late_days) == (frozenset(), 0)


# ---------------------------------------------------------------------- production


def test_a_late_component_makes_the_order_for_the_product_late() -> None:
    """Motors come on day 1 instead of 9; sets take 2 days; the order is due on day 5."""
    world = network(
        lots=(lot("P", 10),),
        shipments=(shipment("S", 10, arrives=1, product="motor"),),
        productions=(production("MO", "set", 10, {PUMP: 10, "motor": 10}, starts=2, days=2),),
        orders=(order("A", {"set": 10}, due=5),),
    )
    fine = evaluate(world, NO_DISRUPTION, net(world, NO_DISRUPTION))
    assert (fine.orders[0].complete_at, fine.orders[0].late_days) == (day(4), 0)
    late = Disruption({"S": 8})
    outcome = evaluate(world, late, net(world, late))
    assert (outcome.violations, outcome.orders[0].complete_at) == ((), day(11))
    assert outcome.orders[0].late_days == 6
    assert "because S arrives" in outcome.orders[0].because[0]
    assert outcome.productions[0].ready_at == day(11)


def test_only_as_much_is_made_as_the_components_are_enough_for() -> None:
    world = network(
        lots=(lot("M", 5, product="motor"),),
        productions=(production("MO", "set", 10, {"motor": 20}),),
        orders=(order("A", {"set": 2}, due=5), order("B", {"set": 3}, due=6)),
    )
    flows = net(world, NO_DISRUPTION)
    assert {(f.order_id, int(f.quantity)) for f in flows if f.source is MADE} == {("A", 2)}
    too_much = [*flows, Flow("B", "set", MADE, "MO", Decimal(3))]
    assert evaluate(world, NO_DISRUPTION, too_much).violations[0].startswith("COMPONENTS")


def test_scarce_components_go_to_the_production_that_matters() -> None:
    """Ten motors are reserved for sets nobody waits for; another order cannot be built."""
    world = network(
        lots=(lot("M", 10, product="motor"), lot("P", 20)),
        reservations=(Reservation(lot_id="M", order_id="for stock", quantity=Decimal(10)),),
        shipments=(shipment("S", 10, arrives=1, product="motor"),),
        productions=(
            production("for stock", "set", 10, {"motor": 10, PUMP: 10}, starts=1),
            production("for A", "valve", 10, {"motor": 10, PUMP: 10}, starts=2),
        ),
        orders=(order("A", {"valve": 10}, due=4, penalty=500),),
    )
    late = Disruption({"S": 9})
    assert do_nothing(world, late, SURE).likely.late_days == 7
    option = best(world, late)
    assert (option.spend, option.likely.late_days) == (usd(0), 0)
    assert Flow("for A", "motor", LOT, "M", Decimal(10)) in option.flows


def test_making_more_is_one_of_the_things_one_can_do() -> None:
    """The finished sets are late, but the parts are here: 3 days of work at 20 each."""
    world = network(
        lots=(lot("P", 8), lot("M", 8, product="motor")),
        shipments=(shipment("S", 8, arrives=1, product="set"),),
        productions=(
            production(
                "new", "set", 100, {PUMP: 100, "motor": 100}, days=3,
                planned=False, cost_per_unit=usd(20),
            ),
        ),
        orders=(order("A", {"set": 8}, due=5, penalty=500),),
    )  # fmt: skip
    late = Disruption({"S": 9})
    assert not any(f.source is MADE for f in net(world, late))  # nobody ordered it
    option = best(world, late)
    assert (option.spend, option.likely.late_days) == (usd(160), 0)
    assert decide_by(world, late, option) == day(2)  # due on day 5, takes 3
    capped = best(world, late, max_spend=usd(100))
    assert capped.strategy is Strategy.DO_NOTHING


def test_delays_pass_through_two_steps_of_production() -> None:
    world = network(
        shipments=(shipment("S", 4, arrives=1, product="motor"),),
        productions=(
            production("final", "set", 4, {"valve": 4}, starts=3, days=1),
            production("first", "valve", 4, {"motor": 4}, starts=1, days=2),
        ),
        orders=(order("A", {"set": 4}, due=4),),
        offers=(offer("s", 10, days=3, product="motor"),),
    )
    late = Disruption({"S": 6})
    assert do_nothing(world, late, SURE).likely.late_days == 6  # 7 + 2 + 1 - 4
    option = best(world, late)
    assert (option.spend, option.likely.late_days) == (usd(40), 2)
    # The motors must come as promised (day 3): ordering them can only happen now.
    assert decide_by(world, late, option) == day(0)


def test_a_product_made_out_of_itself_is_refused() -> None:
    with pytest.raises(InvalidValueError, match="out of each other"):
        network(
            productions=(
                production("a", "set", 1, {"valve": 1}), production("b", "valve", 1, {"set": 1}),
            )
        )  # fmt: skip


def test_the_plan_of_a_factory_is_the_cheapest_of_every_possible_plan() -> None:
    world = network(
        lots=(lot("M", 2, product="motor"), lot("F", 1, product="set")),
        reservations=(Reservation(lot_id="M", order_id="MO1", quantity=Decimal(2)),),
        shipments=(
            shipment("S", 3, arrives=1, product="motor", expedite_cost=usd(35),
                     expedite_days_saved=4),
        ),
        productions=(
            production("MO1", "set", 2, {"motor": 2}, starts=1),
            production("MO2", "set", 2, {"motor": 2}, starts=2),
        ),
        orders=(
            order("A", {"set": 3}, due=2, penalty=30), order("B", {"set": 2}, due=3, penalty=20),
        ),
        offers=(offer("s", 9, days=2, available=4, pack=2, product="motor"),),
    )  # fmt: skip
    late = Disruption({"S": 4})
    parts = [(LOT, "M"), (SourceKind.SHIPMENT, "S"), (OFFER, "s")]
    sets = [(LOT, "F"), (MADE, "MO1"), (MADE, "MO2")]
    cheapest = None
    for motors in every(range(3), repeat=6):
        if sum(motors[:3]) > 2 or sum(motors[3:]) > 2:
            continue
        for given_out in every(range(3), repeat=6):
            if sum(given_out[:3]) > 3 or sum(given_out[3:]) > 2:
                continue
            flows = [
                Flow(to, "motor", kind, source, Decimal(q))
                for (to, (kind, source)), q in zip(
                    every(["MO1", "MO2"], parts), motors, strict=True
                )
                if q
            ] + [
                Flow(to, "set", kind, source, Decimal(q))
                for (to, (kind, source)), q in zip(every("AB", sets), given_out, strict=True)
                if q
            ]
            for fast in (frozenset[str](), frozenset({"S"})):
                option = assess(world, late, DEFAULT_SCENARIOS, Strategy.BALANCED, flows, fast)
                if not option.violations and (cheapest is None or option.expected_total < cheapest):
                    cheapest = option.expected_total
    found = find_options(PLANNER, world, late, DEFAULT_SCENARIOS, Limits())[0]
    assert found.expected_total == cheapest


def test_large_amounts_in_small_steps_still_fit() -> None:
    """Rupiah: a late day costs a billion, a gram a fraction of one."""
    world = network(
        currency="IDR", units={PUMP: "KG"},
        lots=(replace(lot("far", 1, site="south"), quantity=Decimal("80000.125")),),
        sites=(
            Site(id="north", label="North"),
            Site(id="south", label="South", transfer_cost_per_unit=Money.of("1250.3075", "IDR"),
                 transfer_days=1),
        ),
        orders=tuple(
            replace(
                order(f"O{i}", 700, due=2), needs={PUMP: Decimal("712.375")},
                penalty_per_day=Money.of("1000000000.5", "IDR"),
            )
            for i in range(60)
        ),
    )  # fmt: skip
    option = find_options(PLANNER, world, NO_DISRUPTION, DEFAULT_SCENARIOS, Limits())[0]
    assert option.likely.late_days == 0
    assert option.spend.amount == 60 * Decimal("712.375") * Decimal("1250.3075")


few = st.integers(1, 5)


@settings(max_examples=40, deadline=None)
@given(
    motors=few, sets=st.integers(0, 3), made=st.lists(st.tuples(few, few, few), max_size=3),
    inbound=st.tuples(few, few, few), fraction=st.sampled_from(["1", "0.5", "2.5"]),
    demand=st.lists(st.tuples(few, st.integers(1, 9), st.integers(1, 90)), min_size=1, max_size=3),
    hours=st.integers(0, 47), pack=st.sampled_from([None, 2, 3]),
)  # fmt: skip
def test_no_random_factory_yields_an_impossible_or_worse_plan(
    motors: int, sets: int, made: list[tuple[int, int, int]], inbound: tuple[int, int, int],
    fraction: str, demand: list[tuple[int, int, int]], hours: int, pack: int | None,
) -> None:  # fmt: skip
    quantity, arrives, delay = inbound
    world = network(
        units={PUMP: "KG", "valve": "EACH", "set": "EACH", "motor": "EACH"},
        lots=(
            lot("M", motors, product="motor"), lot("F", sets, product="set"), lot("K", 9, "south"),
        ),
        shipments=(
            shipment("S", quantity, arrives, product="motor", expedite_cost=usd(30),
                     expedite_days_saved=3, cancel_fee=usd(5),
                     line_values={"motor": usd(10 * quantity)}),
        ),
        productions=(
            *(
                production(f"MO{i}", "set", q, {"motor": q, PUMP: 1}, starts=start, days=0)
                for i, (q, start, _) in enumerate(made)
            ),
            production("new", "set", 9, {"motor": 9, "valve": 1}, planned=False,
                       cost_per_unit=usd(7), days=2),
        ),
        orders=tuple(order(f"O{i}", {"set": q}, due, p) for i, (q, due, p) in enumerate(demand)),
        offers=(
            offer("s", 11, days=2, available=8, minimum=3, pack=pack, product="motor"),
            offer("v", 3, days=1, product="valve"),
        ),
    )  # fmt: skip
    world = replace(
        world,
        productions=tuple(
            replace(p, takes=p.takes + timedelta(hours=hours),
                    needs={**p.needs, **({PUMP: Decimal(fraction)} if PUMP in p.needs else {})})
            for p in world.productions
        ),
    )  # fmt: skip
    disruption = Disruption({"S": delay})
    options = find_options(PLANNER, world, disruption, DEFAULT_SCENARIOS, Limits())
    baseline = do_nothing(world, disruption, DEFAULT_SCENARIOS)
    assert baseline.violations == ()
    solved = PLANNER.solve(world, disruption, DEFAULT_SCENARIOS, Limits(), Strategy.BALANCED)
    assert solved is not None
    claimed = assess(
        world, disruption, DEFAULT_SCENARIOS, Strategy.BALANCED,
        solved.flows, solved.expedited, solved.cancelled, solved.moves,
    )  # fmt: skip
    assert check(claimed, baseline, Limits()) == ()
    if baseline.worst_total.amount:
        assert claimed.expected_total == options[0].expected_total <= baseline.expected_total
    # Whole sets, whole motors, also when the kilograms are not whole.
    assert all(f.quantity == int(f.quantity) for f in solved.flows if f.product_id != PUMP)
