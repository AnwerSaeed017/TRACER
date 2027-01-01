"""A company that makes what it sells: a late component makes the product late. On a real
database, with purchases in boxes, stock in pounds and a purchase that can still be cancelled.

    100 fans are made from 100 motors and 50 kg of steel, starting on day 5 and ready on day 8, for
    an order due on day 10. The motors come in boxes of 12 through one port. A second supplier sells
    whole boxes only.
"""

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from tests.world import World
from tracer.modules.governance.domain.access import Role
from tracer.modules.knowledge.application.master_data import EntityRow, RelationRow

pytestmark = pytest.mark.integration

LATE_MOTORS = ("Congestion at PORT-SEA", "PORT-SEA is congested, arrivals are delayed by 14 days.")
type Rows = tuple[list[EntityRow], list[RelationRow]]


def factory(world: World, *, bought: int = 0, motors: int = 0, second: bool = True) -> Rows:
    """``bought``: boxes the ERP already shows as ordered from the second supplier."""
    now = world.container.clock.now()

    def day(days: float) -> str:
        return (now + timedelta(days=days)).isoformat()

    def usd(amount: str) -> dict[str, str]:
        return {"amount": amount, "currency": "USD"}

    def q(amount: str, unit: str = "EACH") -> dict[str, str]:
        return {"amount": amount, "unit": unit}

    things: list[tuple[str, str, dict[str, Any]]] = [
        ("PRODUCT", "FAN", {"unit_of_measure": "EACH"}),
        ("PRODUCT", "MOTOR", {"unit_of_measure": "EACH", "box_contains": q("12")}),
        ("PRODUCT", "STEEL", {"unit_of_measure": "KG"}),
        ("WAREHOUSE", "PLANT", {}),
        ("PORT", "PORT-SEA", {}),
        ("SUPPLIER", "SUP-FAR", {}),
        ("SUPPLIER", "SUP-NEAR", {}),
        ("SHIPMENT", "SHIP-M", {"status": "planned", "planned_arrival": day(4),
                                "purchase_value": usd("2000"), "cancellation_fee": usd("100")}),
        ("PRODUCTION_ORDER", "MO-1", {"status": "planned", "planned_start": day(5),
                                      "planned_finish": day(8)}),
        ("CUSTOMER", "CUS-FAN", {}),
        ("CUSTOMER_ORDER", "ORD-FAN", {"status": "open", "promised_date": day(10),
                                       "late_penalty_per_day": usd("1000")}),
        ("INVENTORY_LOT", "LOT-STEEL", {}),
    ]  # fmt: skip
    links: list[tuple[str, str, str, dict[str, Any]]] = [
        ("CARRIES", "SHIP-M", "MOTOR", {"quantity": q("9", "BOX")}),
        ("PASSES_THROUGH", "SHIP-M", "PORT-SEA", {}),
        ("SENT_BY", "SHIP-M", "SUP-FAR", {}),
        ("DESTINED_FOR", "SHIP-M", "PLANT", {}),
        ("PRODUCES", "MO-1", "FAN", {"quantity": q("100")}),
        ("REQUIRES", "MO-1", "MOTOR", {"quantity": q("100")}),
        ("REQUIRES", "MO-1", "STEEL", {"quantity": q("50", "KG")}),
        ("MADE_AT", "MO-1", "PLANT", {}),
        ("PLACED_BY", "ORD-FAN", "CUS-FAN", {}),
        ("FULFILLED_FROM", "ORD-FAN", "PLANT", {}),
        ("REQUIRES", "ORD-FAN", "FAN", {"quantity": q("100")}),
        ("LOT_OF", "LOT-STEEL", "STEEL", {"quantity": q("400", "LB")}),
        ("STORED_AT", "LOT-STEEL", "PLANT", {}),
        ("MADE_FROM", "FAN", "MOTOR", {"quantity": q("1")}),
        ("MADE_FROM", "FAN", "STEEL", {"quantity": q("0.5", "KG")}),
        ("MADE_AT", "FAN", "PLANT", {"days": 2, "cost_per_unit": usd("1"),
                                     "available_quantity": q("200")}),
    ]  # fmt: skip
    if second:
        links.append(("SUPPLIES", "SUP-NEAR", "MOTOR", {
            "unit_price": usd("240"), "sold_in": q("1", "BOX"), "lead_time_days": 3,
            "available_quantity": q("50", "BOX")}))  # fmt: skip
    if motors:
        things.append(("INVENTORY_LOT", "LOT-MOTOR", {}))
        links.append(("LOT_OF", "LOT-MOTOR", "MOTOR", {"quantity": q(str(motors))}))
        links.append(("STORED_AT", "LOT-MOTOR", "PLANT", {}))
    if bought:
        things.append(("SHIPMENT", "PO-NEW", {"status": "planned", "planned_arrival": day(3)}))
        links.append(("CARRIES", "PO-NEW", "MOTOR", {"quantity": q(str(bought), "BOX")}))
        links.append(("SENT_BY", "PO-NEW", "SUP-NEAR", {}))
        links.append(("DESTINED_FOR", "PO-NEW", "PLANT", {}))
    kind = {key: k for k, key, _ in things}
    return (
        [EntityRow(type_key=k, key=key, name=key, attributes=a) for k, key, a in things],
        [
            RelationRow(type_key=r, source=(kind[a], a), target=(kind[b], b), attributes=more)
            for r, a, b, more in links
        ],
    )


def operations(analysis: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        a["parameters"]["operation"]: a["parameters"] | {"text": a["description"]}
        for a in analysis["proposal"]["actions"]
    }


async def test_a_late_component_is_bought_elsewhere_and_the_late_purchase_cancelled(
    world: World,
) -> None:
    await world.load(*factory(world))
    case = await world.email(*LATE_MOTORS)
    analysis = await world.analysis(case)

    # The motors come on day 18 instead of 4, three days of work follow: the fans on day 21.
    [order] = [o for o in analysis["impact"]["orders"] if o["label"] == "ORD-FAN"]
    assert order["late_days"] == 11
    [made] = analysis["impact"]["productions"]
    assert (made["label"], made["quantity"]) == ("MO-1", "100")

    plan = operations(analysis)
    assert set(plan) == {"create_purchase_order", "cancel_purchase"}
    assert "Buy 108 x MOTOR from SUP-NEAR" in plan["create_purchase_order"]["text"]  # whole boxes
    assert plan["cancel_purchase"]["shipment"] == "SHIP-M"
    assert analysis["proposal"]["spend"]["amount"] == "2260.00"  # 9 boxes and the fee
    assert analysis["proposal"]["saved"]["amount"] == "2000.00"
    assert analysis["proposal"]["likely"]["late_orders"] == 0

    await world.approve(case)
    sent = {name for name, _ in await world.operations()}
    assert sent == {"create_purchase_order", "cancel_purchase"}


async def test_part_of_a_purchase_is_cancelled_and_stays_cancelled(world: World) -> None:
    """Two boxes more are on that ship, for an order nobody is in a hurry for: they still come."""
    entities, relations = factory(world)
    relations = [
        replace(r, attributes={
            "quantity": {"amount": "11", "unit": "BOX"},
            "value": {"amount": "2444.44", "currency": "USD"}})
        if r.type_key == "CARRIES" else r
        for r in relations
    ]  # fmt: skip
    entities.append(EntityRow(
        type_key="CUSTOMER_ORDER", key="ORD-SPARE", name="ORD-SPARE", attributes={
            "status": "open", "late_penalty_per_day": {"amount": "1", "currency": "USD"},
            "promised_date": (world.container.clock.now() + timedelta(days=40)).isoformat(),
        }))  # fmt: skip
    for relation, target, attributes in (
        ("REQUIRES", ("PRODUCT", "MOTOR"), {"quantity": {"amount": "24", "unit": "EACH"}}),
        ("FULFILLED_FROM", ("WAREHOUSE", "PLANT"), {}),
    ):
        relations.append(RelationRow(
            type_key=relation, source=("CUSTOMER_ORDER", "ORD-SPARE"), target=target,
            attributes=attributes))  # fmt: skip
    await world.load(entities, relations)
    case = await world.email(*LATE_MOTORS)
    analysis = await world.analysis(case)
    cancel = operations(analysis)["cancel_purchase"]
    assert (cancel["shipment"], cancel["product"]) == ("SHIP-M", "MOTOR")
    assert "Cancel 108 x MOTOR of the purchase that comes with" in cancel["text"]  # whole boxes
    assert analysis["proposal"]["saved"]["amount"] == "1999.99"  # 9 of 11 boxes, rounded down
    await world.approve(case)
    done = await world.simulator("GET", "/operations")
    [sent] = [o["payload"] for o in done if o["operation"] == "cancel_purchase"]
    assert (sent["product"], sent["quantity"], sent["unit"]) == ("MOTOR", "108", "EACH")

    # Another report about the same ship: what was cancelled does not come back.
    later = await world.email(LATE_MOTORS[0], LATE_MOTORS[1].replace("14", "20"))
    assert later.id != case.id
    again = await world.analysis(later)
    assert all(o["late_days"] == 0 for o in again["impact"]["orders"])
    assert "Cancel 1" not in str(again["options"])


async def test_what_can_wait_makes_room_on_the_machine(world: World) -> None:
    """The motors come on day 9. The line then makes grilles for stock until day 12, and other work
    of the company, which this disruption does not touch, until day 9."""
    entities, relations = factory(world, second=False)
    now = world.container.clock.now()

    def planned(name: str, starts: int, ends: int) -> EntityRow:
        times = {"planned_start": starts, "planned_finish": ends}
        return EntityRow(type_key="PRODUCTION_ORDER", key=name, name=name, attributes={
            "status": "planned", **{k: (now + timedelta(days=d)).isoformat()
                                    for k, d in times.items()}})  # fmt: skip

    def link(kind: str, a: tuple[str, str], b: tuple[str, str], **more: Any) -> RelationRow:
        return RelationRow(type_key=kind, source=a, target=b, attributes=more)

    line, pieces = ("WORK_CENTER", "LINE-1"), {"quantity": {"amount": "10", "unit": "EACH"}}
    grille, other = ("PRODUCTION_ORDER", "MO-GRILLE"), ("PRODUCTION_ORDER", "MO-OTHER")
    entities += [
        EntityRow(type_key=line[0], key=line[1], name="Assembly line", attributes={}),
        *(EntityRow(type_key="PRODUCT", key=p, name=p, attributes={}) for p in ("GRILLE", "PIPE")),
        planned("MO-GRILLE", 9, 12), planned("MO-OTHER", 8, 9),
    ]  # fmt: skip
    relations += [
        *(link("OCCUPIES", o, line) for o in (("PRODUCTION_ORDER", "MO-1"), grille, other)),
        link("PRODUCES", grille, ("PRODUCT", "GRILLE"), **pieces),
        # Grilles take steel too, so they are part of the same network; pipes are not.
        link("REQUIRES", grille, ("PRODUCT", "STEEL"), quantity={"amount": "1", "unit": "KG"}),
        link("PRODUCES", other, ("PRODUCT", "PIPE"), **pieces),
    ]
    await world.load(entities, relations)
    case = await world.email(LATE_MOTORS[0], LATE_MOTORS[1].replace("14", "5"))
    analysis = await world.analysis(case)
    [order] = [o for o in analysis["impact"]["orders"] if o["label"] == "ORD-FAN"]
    assert order["late_days"] == 5  # ready on day 15, due on day 10
    assert "Assembly line (LINE-1) is busy until" in order["because"][0]
    assert not any("people and machines" in a for a in analysis["situation"]["assumptions"])
    move = operations(analysis)["reschedule_production"]
    assert move["production"] == "MO-GRILLE"
    assert "Start MO-GRILLE on" in move["text"]
    assert analysis["proposal"]["likely"]["orders"][0]["late_days"] == 2  # day 9 and 3 days of work
    await world.approve(case)
    assert ("reschedule_production", False) in await world.operations()


async def test_what_a_plan_bought_is_not_free_when_the_erp_shows_it(world: World) -> None:
    await world.load(*factory(world))
    await world.approve(await world.email(*LATE_MOTORS))

    world.container.clock.advance(timedelta(hours=1))  # type: ignore[attr-defined]
    await world.load(*factory(world, bought=9))  # the export runs and shows the new purchase
    case = await world.email(*LATE_MOTORS)
    analysis = await world.analysis(case)
    assert (
        "supply already used by other recovery plans is not available here"
        in (analysis["situation"]["assumptions"])
    )
    # The motors belong to MO-1 and MO-1 to ORD-FAN: nothing here is late or free.
    assert all(o["late_days"] == 0 for o in analysis["impact"]["orders"])
    assert "PO-NEW" not in str(analysis["options"])


async def test_more_is_made_from_stock_when_the_planned_production_has_to_wait(
    world: World,
) -> None:
    entities, relations = factory(world, motors=150, second=False)
    # MO-1's own motors are the late ones: they were ordered for its machine and nothing else fits.
    relations = [r for r in relations if r.source[1] != "MO-1" or r.type_key != "REQUIRES"]
    entities.append(EntityRow(type_key="PRODUCT", key="COIL", name="COIL", attributes={}))
    for source, kind, amount in (("MO-1", "REQUIRES", "100"), ("SHIP-M", "CARRIES", "100")):
        relations.append(
            RelationRow(
                type_key=kind,
                source=("PRODUCTION_ORDER" if source == "MO-1" else "SHIPMENT", source),
                target=("PRODUCT", "COIL"),
                attributes={"quantity": {"amount": amount, "unit": "EACH"}},
            )
        )
    await world.load(entities, relations)
    case = await world.email(*LATE_MOTORS)
    analysis = await world.analysis(case)
    plan = operations(analysis)
    assert "Make 100 x FAN in PLANT" in plan["create_production_order"]["text"]
    assert analysis["proposal"]["spend"]["amount"] == "100.00"
    assert analysis["proposal"]["likely"]["late_orders"] == 0
    await world.approve(case)
    assert ("create_production_order", False) in await world.operations()


async def test_a_unit_nobody_can_convert_is_a_gap_and_never_added_up(world: World) -> None:
    entities, relations = factory(world)
    entities = [
        EntityRow(type_key=e.type_key, key=e.key, name=e.name, attributes={
            k: v for k, v in e.attributes.items() if k != "box_contains"})
        for e in entities
    ]  # fmt: skip
    await world.load(entities, relations)
    analysis = await world.analysis(await world.email(*LATE_MOTORS))
    assert any("BOX" in gap and "MOTOR" in gap for gap in analysis["situation"]["gaps"])


async def test_a_production_order_without_components_needs_what_its_recipe_says(
    world: World,
) -> None:
    """A list of production orders rarely names components; the recipe does."""
    entities, relations = factory(world)
    relations = [r for r in relations if r.source[1] != "MO-1" or r.type_key != "REQUIRES"]
    await world.load(entities, relations)
    analysis = await world.analysis(await world.email(*LATE_MOTORS))
    [order] = [o for o in analysis["impact"]["orders"] if o["label"] == "ORD-FAN"]
    assert order["late_days"] == 11
    assert "MO-1 needs what the recipe says" in analysis["situation"]["assumptions"]


async def test_dates_are_told_in_the_companys_own_time_zone(world: World) -> None:
    """What is due at 20:00 in Greenwich is due the next day in Karachi."""
    entities, relations = factory(world)
    admin = replace(world.planner, role=Role.ADMIN)
    await world.container.access.change_policy(admin, {"time_zone": "Asia/Karachi"})
    late = world.container.clock.now().replace(hour=20, minute=0) + timedelta(days=5)
    entities = [
        replace(e, attributes={**e.attributes, "planned_arrival": late.isoformat()})
        if e.key == "SHIP-M" else e
        for e in entities
    ]  # fmt: skip
    await world.load(entities, relations)
    analysis = await world.analysis(await world.email(*LATE_MOTORS))
    # 14 days late, three days of work, and past midnight there.
    told = f"{late + timedelta(days=14 + 3 + 1):%d %b}"
    assert f"MO-1 is ready {told}" in str(analysis["impact"])
