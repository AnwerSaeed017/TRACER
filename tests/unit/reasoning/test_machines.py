"""A production that is late also waits for its machine: known answers, every moment tried, and
random factories against the checker."""

from datetime import timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.networks import PUMP, day, lot, network, offer, order, production, shipment, usd
from tracer.modules.reasoning.adapters.cp_sat_planner import CpSatPlanner
from tracer.modules.reasoning.domain.deduction import Outcome, evaluate, net
from tracer.modules.reasoning.domain.machines import Calendar, calendars
from tracer.modules.reasoning.domain.network import (
    NO_DISRUPTION,
    Booking,
    Disruption,
    Move,
    Network,
    SourceKind,
    WorkCenter,
)
from tracer.modules.reasoning.domain.recovery import (
    DEFAULT_SCENARIOS,
    Limits,
    Scenario,
    Strategy,
    assess,
    check,
    decide_by,
    do_nothing,
    find_options,
)

SURE = (Scenario("as estimated", 100, 0),)
PLANNER = CpSatPlanner()
LATE = Disruption({"S": 8})  # the motors come on day 9 instead of 1


def factory(*bookings: tuple[int, int], lanes: int = 1, **more: object) -> Network:
    """Sets for A on days 2 to 4, sets for B on days 4 to 6, on one line, from late motors."""
    parts: dict[str, object] = {
        "shipments": (shipment("S", 20, arrives=1, product="motor"),),
        "productions": (
            production("MO1", "set", 10, {"motor": 10}, starts=2, days=2, uses="line"),
            production("MO2", "valve", 10, {"motor": 10}, starts=4, days=2, uses="line"),
        ),
        "orders": (order("A", {"set": 10}, due=5), order("B", {"valve": 10}, due=7)),
        "work_centers": (WorkCenter(id="line", label="Line", lanes=lanes),),
        "bookings": tuple(Booking("line", day(a), day(b)) for a, b in bookings),
    }
    return network(**(parts | more))


def left_alone(world: Network, disruption: Disruption) -> Outcome:
    outcome = evaluate(world, disruption, net(world, disruption))
    assert outcome.violations == ()
    return outcome


def ready(world: Network, disruption: Disruption = LATE) -> dict[str, object]:
    return {p.production_id: p.ready_at for p in left_alone(world, disruption).productions}


def test_what_is_planned_keeps_its_place_and_two_late_ones_follow_each_other() -> None:
    world = factory()
    assert ready(world, NO_DISRUPTION) == {"MO1": day(4), "MO2": day(6)}
    assert ready(world) == {"MO1": day(11), "MO2": day(13)}  # both could start on day 9
    [_, second] = left_alone(world, LATE).orders
    assert second.because == ("MO2 is ready 18 Nov, because Line is busy until 16 Nov and S "
                              "arrives 14 Nov",)  # fmt: skip


def test_a_line_that_works_on_two_at_once_has_no_queue() -> None:
    assert ready(factory(lanes=2)) == {"MO1": day(11), "MO2": day(11)}


def test_a_late_production_never_pushes_another_one_aside() -> None:
    """The line has other work on days 10 to 12: one day before it is too short for two."""
    assert ready(factory((10, 12))) == {"MO1": day(14), "MO2": day(16)}
    assert ready(factory((10, 12), (15, 20))) == {"MO1": day(14), "MO2": day(22)}


def test_the_place_a_late_production_leaves_is_free_for_another_one() -> None:
    world = factory(
        shipments=(
            shipment("S", 10, arrives=1, product="motor"), shipment("T", 10, 2, product=PUMP),
        ),
        productions=(
            production("MO1", "set", 10, {"motor": 10}, starts=6, days=2, uses="line"),
            production("MO2", "valve", 10, {PUMP: 10}, starts=4, days=2, uses="line"),
        ),
    )  # fmt: skip
    assert ready(world, Disruption({"S": 8})) == {"MO1": day(11), "MO2": day(6)}
    assert ready(world, Disruption({"S": 8, "T": 3})) == {"MO1": day(12), "MO2": day(10)}
    # MO2 has its pumps on day 5, when MO1 is not known to be late yet: its place from day 6 to 8
    # is still taken. Careful, not clever.


def test_more_is_made_only_when_the_line_has_time() -> None:
    """The finished sets are late; new ones take 2 days, and the line is busy until day 3."""
    world = factory(
        (0, 3),
        shipments=(shipment("S", 8, arrives=1, product="set"),),
        lots=(lot("M", 8, product="motor"),),
        productions=(
            production("new", "set", 100, {"motor": 100}, days=2, planned=False,
                       cost_per_unit=usd(20), uses="line"),
        ),
        orders=(order("A", {"set": 8}, due=6, penalty=500),),
    )  # fmt: skip
    [option, *_] = find_options(PLANNER, world, LATE, SURE, Limits())
    assert (option.spend, option.likely.late_days) == (usd(160), 0)
    assert option.likely.productions[0].ready_at == day(5)
    assert decide_by(world, LATE, option) == day(3)  # the gap is there now, not later


def test_the_plan_knows_that_only_one_can_be_first() -> None:
    """Motors for ten can be bought and be here on day 2; a late day of B costs ten times more."""
    world = factory(
        orders=(order("A", {"set": 10}, due=5, penalty=10), order("B", {"valve": 10}, 7, 100)),
        offers=(offer("s", 5, days=4, available=10, product="motor"),),
    )
    [option, *_] = find_options(PLANNER, world, LATE, SURE, Limits())
    bought = {f.order_id for f in option.flows if f.source is SourceKind.OFFER}
    assert bought == {"MO2"}
    assert {p.production_id: p.ready_at for p in option.likely.productions} == {
        "MO1": day(11), "MO2": day(6),
    }  # fmt: skip


def test_what_can_wait_lets_what_is_urgent_go_first() -> None:
    """The motors for A come on day 4, when the line starts B, which nobody needs before day 20."""
    world = factory(
        shipments=(
            shipment("S", 10, arrives=1, product="motor"), shipment("T", 10, 2, product=PUMP),
        ),
        productions=(
            production("MO1", "set", 10, {"motor": 10}, starts=2, days=2, uses="line"),
            production("MO2", "valve", 10, {PUMP: 10}, starts=4, days=2, uses="line"),
        ),
        orders=(order("A", {"set": 10}, due=6), order("B", {"valve": 10}, due=20)),
    )  # fmt: skip
    late = Disruption({"S": 3})
    assert do_nothing(world, late, SURE).likely.late_days == 2  # the line is free on day 6
    [option, *_] = find_options(PLANNER, world, late, SURE, Limits())
    assert option.moves == {Move("MO2", day(6))}
    assert (option.spend, option.likely.late_days) == (usd(0), 0)
    assert decide_by(world, late, option) == day(4)  # then it has begun


def test_a_production_is_not_moved_to_where_it_cannot_go() -> None:
    world = factory((6, 9))

    def problem(name: str, at: int) -> str:
        moves = frozenset({Move(name, day(at))})
        return " ".join(evaluate(world, NO_DISRUPTION, [], moves=moves).violations)

    assert problem("MO1", 9) == ""
    assert "MACHINE_FREE" in problem("MO1", 5)  # MO2 is there, and other work after it
    assert "MOVE_POSSIBLE" in problem("MO1", 1)  # never earlier than planned
    assert "MOVE_POSSIBLE" in problem("gone", 9)


hours = st.integers(0, 30)


@settings(max_examples=200, deadline=None)
@given(
    taken=st.lists(st.tuples(hours, st.integers(1, 8)), max_size=12),
    lanes=st.integers(1, 3), can=hours, takes=st.integers(0, 6),
)  # fmt: skip
def test_the_first_gap_is_the_first_of_all_moments(
    taken: list[tuple[int, int]], lanes: int, can: int, takes: int
) -> None:
    calendar = Calendar(lanes)
    for begins, length in taken:
        calendar.book(day(begins), day(begins + length))

    def fits(at: int) -> bool:
        return all(
            sum(b <= h < b + length for b, length in taken) < lanes for h in range(at, at + takes)
        )

    expected = next(at for at in range(can, 100) if fits(at))
    assert calendar.earliest(day(can), timedelta(days=takes)) == day(expected)
    for begins, length in taken:
        calendar.book(day(begins), day(begins + length), by=-1)
    assert calendar.earliest(day(can), timedelta(days=takes)) == day(can)


few = st.integers(1, 5)


@settings(max_examples=40, deadline=None)
@given(
    made=st.lists(st.tuples(few, few, st.integers(0, 3)), min_size=1, max_size=4),
    other=st.lists(st.tuples(hours, few), max_size=4), lanes=st.integers(1, 2),
    due=st.lists(few, min_size=4, max_size=4), delay=st.integers(1, 9), price=few,
)  # fmt: skip
def test_no_random_shop_floor_yields_an_impossible_or_worse_plan(
    made: list[tuple[int, int, int]], other: list[tuple[int, int]], lanes: int, due: list[int],
    delay: int, price: int,
) -> None:  # fmt: skip
    names = ["set", "valve", "set", "valve"]
    world = factory(
        *((a, a + length) for a, length in other), lanes=lanes,
        shipments=(shipment("S", 20, arrives=1, product="motor"),),
        productions=(
            *(
                production(f"MO{i}", names[i], q, {"motor": q}, starts=start, days=days,
                           uses="line")
                for i, (q, start, days) in enumerate(made)
            ),
            production("new", "set", 9, {"motor": 9}, planned=False, cost_per_unit=usd(7), days=2,
                       uses="line"),
        ),
        orders=tuple(
            order(f"O{i}", {names[i]: q}, start + due[i], 40)
            for i, (q, start, _) in enumerate(made)
        ),
        offers=(offer("s", price, days=2, available=12, product="motor"),),
    )  # fmt: skip
    disruption = Disruption({"S": delay})
    baseline = do_nothing(world, disruption, DEFAULT_SCENARIOS)
    assert baseline.violations == ()
    options = find_options(PLANNER, world, disruption, DEFAULT_SCENARIOS, Limits())
    assert options[0].expected_total <= baseline.expected_total
    solved = PLANNER.solve(world, disruption, DEFAULT_SCENARIOS, Limits(), Strategy.BALANCED)
    assert solved is not None
    claimed = assess(
        world, disruption, DEFAULT_SCENARIOS, Strategy.BALANCED,
        solved.flows, solved.expedited, solved.cancelled, solved.moves,
    )  # fmt: skip
    assert check(claimed, baseline, Limits()) == ()
    _never_more_than_its_lanes(world, claimed.likely)


def _never_more_than_its_lanes(world: Network, outcome: Outcome) -> None:
    """Whatever did not keep its planned time got one that was free, or as free as the ERP plans."""
    most = max(world.work_centers[0].lanes, calendars(world)["line"].most())
    of = {p.id: p for p in world.productions}
    slots = {p.production_id: (p.ready_at - of[p.production_id].takes, p.ready_at)
             for p in outcome.productions}  # fmt: skip
    busy = [(b.begins, b.ends) for b in world.bookings] + list(slots.values())
    for name, (begins, ends) in slots.items():
        if begins != of[name].starts_at or not of[name].planned:
            for moment in (begins, *(a for a, _ in busy if begins < a < ends)):
                at_once = sum(a <= moment < b for a, b in busy)
                assert at_once <= most or begins == ends
