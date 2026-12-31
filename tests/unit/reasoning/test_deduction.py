"""Deduction and counterfactuals on networks small enough to check by hand."""

from decimal import Decimal
from time import perf_counter

from tests.networks import PUMP, day, lot, network, offer, order, shipment, usd
from tracer.modules.reasoning.domain.counterfactual import attribute
from tracer.modules.reasoning.domain.deduction import evaluate, net
from tracer.modules.reasoning.domain.network import (
    NO_DISRUPTION,
    Disruption,
    Flow,
    Reservation,
    SourceKind,
)

LOT, SHIP, OFFER = SourceKind.LOT, SourceKind.SHIPMENT, SourceKind.OFFER


def test_reservations_first_then_the_earliest_due_order() -> None:
    """10 in stock, 4 reserved for the late-due order; the urgent order gets the other 6 and
    waits for the shipment for its last 2."""
    world = network(
        lots=(lot("L", 10),),
        reservations=(Reservation(lot_id="L", order_id="later", quantity=Decimal(4)),),
        shipments=(shipment("S", 20, arrives=3),),
        orders=(order("later", 4, due=9), order("urgent", 8, due=2)),
    )
    flows = net(world, NO_DISRUPTION)
    assert sorted((f.order_id, f.source_id, int(f.quantity)) for f in flows) == [
        ("later", "L", 4),
        ("urgent", "L", 6),
        ("urgent", "S", 2),
    ]
    outcome = evaluate(world, NO_DISRUPTION, flows)
    assert outcome.violations == ()
    assert [(o.label, o.late_days) for o in outcome.orders] == [("urgent", 1), ("later", 0)]
    assert outcome.penalty == usd(100)
    assert outcome.spend == usd(0)


def test_stock_at_another_site_needs_a_decision() -> None:
    world = network(lots=(lot("L", 5, site="south"),), orders=(order("A", 5, due=2),))
    assert net(world, NO_DISRUPTION) == ()
    moved = evaluate(world, NO_DISRUPTION, [Flow("A", PUMP, LOT, "L", Decimal(5))])
    assert (moved.spend, moved.late_orders, moved.violations) == (usd(10), (), ())


def test_goods_nobody_supplies_count_as_late_for_the_whole_horizon() -> None:
    world = network(orders=(order("A", 5, due=2),), horizon_days=30)
    outcome = evaluate(world, NO_DISRUPTION, ())
    assert outcome.orders[0].complete_at is None
    assert outcome.orders[0].short == {PUMP: 5}
    assert outcome.penalty == usd(3000)


def test_every_broken_rule_is_named() -> None:
    world = network(
        lots=(lot("L", 5), lot("bad", 9)),
        shipments=(shipment("S", 5, arrives=1),),
        orders=(order("A", 8, due=2),),
        offers=(offer("supplier", 1, 1, available=40, minimum=50),),
    )
    disruption = Disruption(unusable_lots=frozenset({"bad"}))
    flows = [
        Flow("A", PUMP, LOT, "L", Decimal(6)),  # only 5 there
        Flow("A", PUMP, LOT, "bad", Decimal(1)),
        Flow("A", PUMP, SHIP, "ghost", Decimal(1)),
        Flow("A", PUMP, OFFER, "supplier", Decimal(3)),  # sells 50 or more, has 40
        Flow("nobody", PUMP, LOT, "L", Decimal(1)),
    ]
    rules = {v.split(":")[0] for v in evaluate(world, disruption, flows, {"S"}).violations}  # type: ignore[arg-type]
    assert rules == {
        "CONSERVATION", "QUALITY_HOLD", "SOURCE_EXISTS", "SUPPLY", "DEMAND_EXISTS",
        "NO_OVER_DELIVERY", "EXPEDITE_POSSIBLE",
    }  # fmt: skip


def test_an_order_that_was_late_anyway_is_not_blamed_on_the_disruption() -> None:
    world = network(
        shipments=(shipment("slow", 5, arrives=5), shipment("hit", 5, arrives=1, product="valve")),
        orders=(order("A", 5, due=2), order("B", {"valve": 5}, due=2)),
    )
    found = {a.order_id: a for a in attribute(world, Disruption({"hit": 4}))}
    assert not found["A"].caused_by_disruption
    assert found["B"].causes == ("hit",)
    assert (found["B"].late_days, found["B"].late_days_without) == (3, 0)


def test_two_delays_that_only_matter_together_are_reported_as_joint() -> None:
    world = network(
        shipments=(shipment("S1", 5, arrives=1), shipment("S2", 5, arrives=1, product="valve")),
        orders=(order("A", {PUMP: 5, "valve": 5}, due=2),),
    )
    (blame,) = attribute(world, Disruption({"S1": 5, "S2": 5}))
    assert blame.caused_by_disruption
    assert blame.causes == ()
    assert blame.joint


def test_expediting_never_beats_the_original_plan_or_the_present() -> None:
    world = network(
        shipments=(shipment("S", 5, arrives=3, expedite_cost=usd(50), expedite_days_saved=9),),
        orders=(order("A", 5, due=2),),
    )
    flow = [Flow("A", PUMP, SHIP, "S", Decimal(5))]
    outcome = evaluate(world, Disruption({"S": 4}), flow, frozenset({"S"}))
    assert outcome.orders[0].complete_at == day(3)
    assert outcome.spend == usd(50)


def test_a_product_everybody_orders_is_worked_out_in_one_pass() -> None:
    """Every order looking at every lot again took ten seconds here instead of a tenth."""
    many = range(5000)
    world = network(
        lots=tuple(lot(f"L{i}", 6) for i in many),
        shipments=tuple(shipment(f"S{i}", 6, arrives=3) for i in many[::2]),
        orders=tuple(order(f"O{i}", 8, due=4 + i % 9) for i in many),
    )
    began = perf_counter()
    flows = net(world, NO_DISRUPTION)
    assert perf_counter() - began < 3
    assert sum(f.quantity for f in flows) == 5000 * 8
