"""Eight situations a buyer knows, a hundred times each: what does a plan save, and when not?

    uv run python -m tests.evaluation scenarios        a minute, no model, no database

Everybody gets the same facts and the same estimate, and decides at once:

    nothing       what the ERP would do by itself: goods go to whoever is due first
    first come    the same goods again, in the order in which the orders came in
    spreadsheet   somebody careful with a spreadsheet, as a rule: gives goods to whoever costs most,
                  then goes through the late orders, the most expensive first, and buys, moves or
                  expedites wherever that costs less than the delay it prevents
    tracer        the option it recommends

Then something else happens than was estimated: a delay is rarely as long as the supplier said, and
a new supplier is sometimes late as well. Neither the draw nor ``happened``, which adds up what it
came to, uses TRACER's own scenarios or its checker; if everything comes as estimated, both have to
say the same. The situations are invented, and the spreadsheet is a rule and not a person: this says
which kind of case is worth it, not what a company will save.

Twenty variations were too few: with them one situation looked like a loss, with a hundred it is a
clear gain.
"""

import math
import random
import statistics
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from tests.networks import PUMP, lot, network, offer, order, production, shipment, usd
from tracer.modules.reasoning.adapters.cp_sat_planner import CpSatPlanner
from tracer.modules.reasoning.domain.deduction import evaluate, net
from tracer.modules.reasoning.domain.network import (
    Consumer,
    Cut,
    Disruption,
    Flow,
    Move,
    Network,
    Order,
    Production,
    SourceKind,
)
from tracer.modules.reasoning.domain.recovery import DEFAULT_SCENARIOS, Limits, find_options

VARIATIONS: Final = 100
ONE: Final = timedelta(days=1)

type Case = tuple[Network, Disruption]


@dataclass(frozen=True)
class Decision:
    flows: tuple[Flow, ...]
    expedited: frozenset[str] = frozenset()
    cancelled: frozenset[Cut] = frozenset()
    moves: frozenset[Move] = frozenset()


@dataclass(frozen=True)
class Truth:
    """What nobody knew when deciding."""

    delays: Mapping[str, int]
    slips: Mapping[str, int] = field(default_factory=dict)  # supplier -> days later than promised


# ------------------------------------------------------------------------ situations


def enough_in_stock(r: random.Random) -> Case:
    """The delivery is late, and nobody needs it before it comes: leave it alone."""
    orders = [order(f"o{i}", r.randint(5, 30), r.randint(2, 12), 100) for i in range(4)]
    held = sum(int(o.needs[PUMP]) for o in orders)
    return network(
        orders=tuple(orders),
        lots=(lot("here", held + r.randint(0, 40)),),
        shipments=(shipment("s", 200, 3, expedite_cost=usd(500), expedite_days_saved=5),),
        offers=(offer("alt", 9, 3),),
    ), Disruption({"s": r.randint(5, 10)})


def too_few_for_all(r: random.Random) -> Case:
    """Three orders want the last goods, and the newest is the one that hurts most."""
    penalties = (r.randint(50, 150), r.randint(50, 150), r.randint(400, 900))
    orders = tuple(
        order(f"o{i}", r.randint(40, 80), 3 + i + r.random(), p) for i, p in enumerate(penalties)
    )
    return network(
        orders=orders, lots=(lot("here", 100),), shipments=(shipment("s", 250, 2),)
    ), Disruption({"s": r.randint(5, 14)})


def needed_elsewhere_later(r: random.Random) -> Case:
    """The other site has goods now, and an order of its own that will need them."""
    due = r.randint(5, 9)
    return network(
        orders=(
            order("here", r.randint(40, 70), 4, r.randint(100, 300)),
            order_at("south", "there", r.randint(40, 70), due, r.randint(200, 500)),
        ),
        lots=(lot("far", r.randint(60, 90), site="south"),),
        shipments=(shipment("s", 80, 3),),
        offers=(offer("alt", r.randint(4, 12), r.randint(3, 8), minimum=20),),
    ), Disruption({"s": r.randint(5, 14)})


def buy_and_call_off(r: random.Random) -> Case:
    """Somebody else delivers sooner, from a minimum on, and the late order can be called off."""
    needs = [r.randint(20, 50) for _ in range(3)]
    price = r.randint(8, 12)
    return network(
        orders=tuple(order(f"o{i}", n, 5 + i, r.randint(80, 250)) for i, n in enumerate(needs)),
        shipments=(
            shipment("s", 200, 4, cancel_fee=usd(r.choice([50, 200, 600])),
                     line_values={PUMP: usd(200 * price)}),
        ),
        offers=(
            offer("alt", price + r.randint(1, 5), r.randint(3, 6), minimum=r.choice([50, 150])),
        ),
    ), Disruption({"s": r.randint(7, 21)})  # fmt: skip


def late_part_busy_machine(r: random.Random) -> Case:
    """A part is late, and when it comes the machine is busy with work that is not urgent."""
    sets = [r.randint(10, 30) for _ in range(3)]
    due = [4, 9, 16]
    urgent = r.randint(300, 700)
    return network(
        orders=tuple(
            order(f"o{i}", {"set": n}, d, urgent if i == 0 else 60)
            for i, (n, d) in enumerate(zip(sets, due, strict=True))
        ),
        productions=tuple(
            production(f"p{i}", "set", n, {"motor" if i == 0 else "valve": n},
                       starts=s, days=r.randint(2, 4), uses="line")
            for i, (n, s) in enumerate(zip(sets, (1, 5, 10), strict=True))
        ),
        lots=(lot("valves", 100, product="valve"),),
        shipments=(
            shipment("s", sets[0], 1, product="motor",
                     expedite_cost=usd(r.randint(200, 900)), expedite_days_saved=3),
        ),
        offers=(offer("alt", r.randint(10, 40), r.randint(3, 8), product="motor"),),
    ), Disruption({"s": r.randint(4, 9)})  # fmt: skip


def two_at_once(r: random.Random) -> Case:
    """Two deliveries fail within a day, and the same stock could rescue either."""
    orders = tuple(
        order(f"o{i}", r.randint(20, 60), 3 + r.randint(0, 6), r.choice([80, 150, 400]))
        for i in range(8)
    )
    return network(
        orders=orders,
        lots=(lot("here", 60), lot("far", 90, site="south")),
        shipments=(
            shipment("s1", 150, 3, expedite_cost=usd(700), expedite_days_saved=4),
            shipment("s2", 150, 4),
        ),
        offers=(
            offer("alt", r.randint(5, 9), 4, available=100),
            offer("dear", 15, 2, available=60),
        ),
    ), Disruption({"s1": r.randint(5, 12), "s2": r.randint(5, 20)})


def blocked_batch(r: random.Random) -> Case:
    """Goods in stock must not be used until they are inspected."""
    orders = tuple(
        order(f"o{i}", r.randint(10, 40), 1 + r.randint(0, 9), r.choice([60, 120, 350]))
        for i in range(6)
    )
    return network(
        orders=orders,
        lots=(lot("bad", 200), lot("good", r.randint(20, 60)), lot("far", 70, site="south")),
        shipments=(
            shipment("s", 120, r.randint(6, 12), expedite_cost=usd(400), expedite_days_saved=4),
        ),
        offers=(offer("alt", r.randint(4, 9), r.randint(2, 5), minimum=25),),
    ), Disruption(unusable_lots=frozenset({"bad"}))  # fmt: skip


def fast_or_certain(r: random.Random) -> Case:
    """Hurrying the late shipment is cheap, and still depends on how late it is. Buying is dear."""
    return network(
        orders=tuple(
            order(f"o{i}", r.randint(20, 50), 7 + i, r.randint(150, 400)) for i in range(3)
        ),
        shipments=(
            shipment("s", 200, 5, expedite_cost=usd(r.randint(150, 400)), expedite_days_saved=6),
        ),
        offers=(offer("alt", r.randint(5, 14), r.randint(3, 6)),),
    ), Disruption({"s": r.randint(6, 12)})


SITUATIONS: Final[Mapping[str, Callable[[random.Random], Case]]] = {
    "enough in stock: leave it alone": enough_in_stock,
    "too few goods for three orders": too_few_for_all,
    "the other site needs its stock later": needed_elsewhere_later,
    "buy elsewhere, call off the late order": buy_and_call_off,
    "a late part and a busy machine": late_part_busy_machine,
    "two deliveries fail, one stock": two_at_once,
    "a blocked batch": blocked_batch,
    "cheap but risky, or dear but certain": fast_or_certain,
}


def order_at(site: str, name: str, need: int, due: float, penalty: int) -> Order:
    made = order(name, need, due, penalty)
    return Order(
        id=made.id, label=made.label, customer=made.customer, site_id=site, due_at=made.due_at,
        needs=made.needs, penalty_per_day=made.penalty_per_day,
    )  # fmt: skip


# -------------------------------------------------------------------------- deciding


class Shelf:
    """What is left of every source, and when it could be at a consumer, as estimated."""

    def __init__(self, world: Network, disruption: Disruption) -> None:
        self.world = world
        self.left: dict[tuple[SourceKind, str], Decimal] = {}
        self.bought: dict[tuple[str, str, str | None], Decimal] = defaultdict(Decimal)
        self.goods: list[tuple[SourceKind, str, str, str | None, datetime]] = []
        for item in world.lots:
            if item.id not in disruption.unusable_lots:
                self._add(SourceKind.LOT, item.id, item.product_id, item.site_id, world.now,
                          item.quantity)  # fmt: skip
        for s in world.shipments:
            comes = s.arrives_at + disruption.delay_days.get(s.id, 0) * ONE
            for product, quantity in s.carries.items():
                self._add(SourceKind.SHIPMENT, s.id, product, s.site_id, comes, quantity)
        for o in world.offers:
            self.left[SourceKind.OFFER, f"{o.supplier_id}/{o.product_id}"] = o.available
        self.goods.sort(key=lambda g: g[4])

    def _add(self, kind: SourceKind, name: str, product: str, site: str | None, at: datetime,
             quantity: Decimal) -> None:  # fmt: skip
        self.left[kind, name] = quantity
        self.goods.append((kind, name, product, site, at))

    def serve(self, to: Consumer) -> list[Flow]:
        """The earliest goods at its own site."""
        flows = []
        for product, need in to.needs.items():
            for kind, name, what, site, _ in self.goods:
                took = min(need, self.left[kind, name])
                if what == product and site == to.site_id and took > 0:
                    self.left[kind, name] -= took
                    need -= took
                    flows.append(Flow(to.id, product, kind, name, took))
        return flows


def consumers_of(world: Network) -> list[Consumer]:
    bought = [o for o in world.orders if all(p not in MADE for p in o.needs)]
    return [*bought, *world.productions]


MADE: Final = {"set"}


def first_come(world: Network, disruption: Disruption) -> Decision:
    shelf = Shelf(world, disruption)
    made = [f for f in net(world, disruption) if f.source is SourceKind.PRODUCTION]
    return Decision((*(f for c in consumers_of(world) for f in shelf.serve(c)), *made))


def spreadsheet(world: Network, disruption: Disruption) -> Decision:
    """Who gets what is made: as planned before, or as the ERP would do it now. Goods: to whoever is
    due first, or to whoever costs most. And, if a late part misses its turn on the machine, the
    same with the jobs in its way put behind it. The best of these."""
    tries = [
        _by_hand(
            world, disruption, [f for f in given if f.source is SourceKind.PRODUCTION], dearest
        )
        for given in (net(world, disruption), net(world, Disruption()))
        for dearest in (False, True)
    ]
    tries += [_make_way(world, disruption, d) for d in tries]
    estimate = Truth(disruption.delay_days)
    return min(tries, key=lambda d: happened(world, d, estimate)["cost"])


def _make_way(world: Network, disruption: Disruption, d: Decision) -> Decision:
    late = {s.id: s.arrives_at + disruption.delay_days.get(s.id, 0) * ONE for s in world.shipments}
    wait = {p.id: p.starts_at for p in world.productions}
    for f in d.flows:
        if (
            f.order_id in wait
            and f.source is SourceKind.SHIPMENT
            and f.source_id not in d.expedited
        ):
            wait[f.order_id] = max(wait[f.order_id], late[f.source_id])
    moves, free = set(), world.now
    for p in sorted(world.productions, key=lambda p: (wait[p.id], p.starts_at)):
        begins = max(wait[p.id], free)
        if begins > p.starts_at and wait[p.id] == p.starts_at:
            moves.add(Move(p.id, begins))
        free = begins + p.takes
    return Decision(d.flows, d.expedited, d.cancelled, frozenset(moves))


def _by_hand(world: Network, disruption: Disruption, made: list[Flow], dearest: bool) -> Decision:
    serves: dict[str, int] = defaultdict(int)
    orders = {o.id: o for o in world.orders}
    for f in made:
        serves[f.source_id] += int(orders[f.order_id].penalty_per_day.amount)

    def hurts(c: Consumer) -> int:
        return serves[c.id] if isinstance(c, Production) else int(c.penalty_per_day.amount)

    def due(c: Consumer) -> datetime:
        return c.starts_at if isinstance(c, Production) else c.due_at

    everybody = sorted(consumers_of(world), key=lambda c: (-hurts(c) if dearest else 0, due(c)))
    shelf = Shelf(world, disruption)
    given = {c.id: shelf.serve(c) for c in everybody}
    expedited: set[str] = set()
    for c in sorted(everybody, key=lambda c: -hurts(c)):
        _rescue(world, disruption, shelf, c, hurts(c), due(c), given, expedited)
    return Decision((*(f for some in given.values() for f in some), *made), frozenset(expedited))


def _rescue(
    world: Network, disruption: Disruption, shelf: Shelf, c: Consumer, hurts: int, due: datetime,
    given: dict[str, list[Flow]], expedited: set[str],
) -> None:  # fmt: skip
    """For one order that would be late: the cheapest single way that costs less than the delay."""
    ships = {s.id: s for s in world.shipments}
    sites = {s.id: s for s in world.sites}
    for product, need in c.needs.items():
        late = [
            f for f in given[c.id] if f.product_id == product and f.source is SourceKind.SHIPMENT
        ]
        arrives = {
            s: ships[s].arrives_at + disruption.delay_days.get(s, 0) * ONE
            - (ships[s].expedite_days_saved * ONE if s in expedited else timedelta())
            for s in {f.source_id for f in late}
        }  # fmt: skip
        short = need - sum(f.quantity for f in given[c.id] if f.product_id == product)
        never = [world.now + world.horizon_days * ONE] if short > 0 else []
        last = max([*arrives.values(), *never], default=world.now)
        now_late = max(0, math.ceil((last - due) / ONE))
        if not now_late:
            continue
        missing = short + sum(f.quantity for f in late if arrives[f.source_id] > due)
        ways: list[tuple[float, str, str, datetime]] = []
        for item in world.lots:
            move = sites[item.site_id].transfer_cost_per_unit
            if (
                item.product_id == product and item.site_id != c.site_id and move is not None
                and shelf.left.get((SourceKind.LOT, item.id), Decimal(0)) >= missing
            ):  # fmt: skip
                comes = world.now + sites[item.site_id].transfer_days * ONE
                ways.append((float(move.amount * missing), "move", item.id, comes))
        for o in world.offers:
            if o.product_id != product:
                continue
            has = shelf.bought[o.supplier_id, product, c.site_id]  # one purchase, a little larger
            size, before = o.order_size(has + missing), o.order_size(has) if has else Decimal(0)
            if size - before <= shelf.left[SourceKind.OFFER, f"{o.supplier_id}/{product}"]:
                comes = world.now + o.lead_time_days * ONE
                more = float(o.cost(size).amount) - (float(o.cost(before).amount) if has else 0)
                ways.append((more, "buy", o.supplier_id, comes))
        for s, at in arrives.items():
            price = ships[s].expedite_cost
            if price is not None and s not in expedited and len(arrives) == 1 and short <= 0:
                comes = max(ships[s].arrives_at, at - ships[s].expedite_days_saved * ONE)
                ways.append((float(price.amount), "expedite", s, comes))

        def total(way: tuple[float, str, str, datetime]) -> float:
            return way[0] + hurts * max(0, math.ceil((way[3] - due) / ONE))

        if not ways or total(way := min(ways, key=total)) >= hurts * now_late:
            continue
        _, kind, name, _ = way
        if kind == "expedite":
            expedited.add(name)
            continue
        source = SourceKind.LOT if kind == "move" else SourceKind.OFFER
        if kind == "move":
            shelf.left[source, name] -= missing
        else:
            o = next(o for o in world.offers if (o.supplier_id, o.product_id) == (name, product))
            has = shelf.bought[name, product, c.site_id]
            size, before = o.order_size(has + missing), o.order_size(has) if has else Decimal(0)
            shelf.left[source, f"{name}/{product}"] -= size - before
            shelf.bought[name, product, c.site_id] += missing
        for f in late:
            if arrives[f.source_id] > due:
                given[c.id].remove(f)
                shelf.left[f.source, f.source_id] += f.quantity
        given[c.id].append(Flow(c.id, product, source, name, missing))


# ---------------------------------------------------------------------- what happened


def happened(world: Network, decision: Decision, truth: Truth) -> dict[str, float]:
    """What the decision came to. Written for this test alone, day by day and order by order."""
    ships = {s.id: s for s in world.shipments}
    lots = {item.id: item for item in world.lots}
    sites = {s.id: s for s in world.sites}
    offers = {(o.supplier_id, o.product_id): o for o in world.offers}
    who: dict[str, Consumer] = {o.id: o for o in world.orders}
    who |= {p.id: p for p in world.productions}
    spend = 0.0
    used: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    bought: dict[tuple[str, str, str | None], Decimal] = defaultdict(Decimal)
    comes: dict[str, list[datetime]] = defaultdict(list)
    from_production: list[Flow] = []
    got: dict[tuple[str, str], Decimal] = defaultdict(Decimal)

    def moved(site: str | None, to: Consumer, quantity: Decimal) -> timedelta:
        nonlocal spend
        if site is None or site == to.site_id:
            return timedelta()
        price = sites[site].transfer_cost_per_unit
        assert price is not None, "goods were moved that cannot be moved"
        spend += float(price.amount * quantity)
        return sites[site].transfer_days * ONE

    for f in decision.flows:
        to = who[f.order_id]
        got[f.order_id, f.product_id] += f.quantity
        used[f.source_id, f.product_id] += f.quantity
        if f.source is SourceKind.LOT:
            comes[to.id].append(world.now + moved(lots[f.source_id].site_id, to, f.quantity))
        elif f.source is SourceKind.SHIPMENT:
            s = ships[f.source_id]
            at = s.arrives_at + truth.delays.get(s.id, 0) * ONE
            if s.id in decision.expedited:
                at = max(s.arrives_at, at - s.expedite_days_saved * ONE)
            comes[to.id].append(at + moved(s.site_id, to, f.quantity))
        elif f.source is SourceKind.OFFER:
            o = offers[f.source_id, f.product_id]
            bought[f.source_id, f.product_id, to.site_id] += f.quantity
            days = o.lead_time_days + truth.slips.get(o.supplier_id, 0)
            comes[to.id].append(world.now + days * ONE)
        else:
            from_production.append(f)
    there = {(item.id, item.product_id): item.quantity for item in world.lots}
    there |= {(s.id, p): q for s in world.shipments for p, q in s.carries.items()}
    there |= {key: o.available for key, o in offers.items()}
    for (supplier, product, _), quantity in bought.items():
        o = offers[supplier, product]
        used[supplier, product] += o.order_size(quantity) - quantity
        spend += float(o.cost(o.order_size(quantity)).amount)
    for name in decision.expedited:
        price = ships[name].expedite_cost
        assert price is not None
        spend += float(price.amount)
    for cut in decision.cancelled:
        used[cut.shipment_id, cut.product_id] += cut.quantity
        spend -= float(ships[cut.shipment_id].worth(cut.product_id, cut.quantity).amount)
    for name in {c.shipment_id for c in decision.cancelled}:
        fee = ships[name].cancel_fee
        assert fee is not None
        spend += float(fee.amount)

    impossible = sum(q > there[key] for key, q in used.items() if key in there)

    # One machine. Whoever has its parts on the planned day keeps its place, a late one takes the
    # first gap that is long enough.
    later = {m.production_id: m.starts_at for m in decision.moves}
    begins = {p.id: later.get(p.id, p.starts_at) for p in world.productions}
    ready = {p.id: begins[p.id] + p.takes for p in world.productions}
    waits = [p for p in world.productions if max(comes[p.id], default=world.now) > begins[p.id]]
    taken = [(begins[p.id], ready[p.id]) for p in world.productions if p not in waits]
    for p in sorted(waits, key=lambda p: max(comes[p.id])):
        has = max(comes[p.id])
        at = min(
            at
            for at in (has, *(end for _, end in taken if end > has))
            if all(at + p.takes <= start or at >= end for start, end in taken)
        )
        ready[p.id] = at + p.takes
        taken.append((at, ready[p.id]))
    unfinished = {
        p.id for p in world.productions if any(got[p.id, c] < q for c, q in p.needs.items())
    }
    for f in from_production:
        if f.source_id in unfinished:
            got[f.order_id, f.product_id] -= f.quantity
        comes[f.order_id].append(ready[f.source_id])

    penalty = late_orders = late_days = 0.0
    late = set()
    for order_ in world.orders:
        whole = all(got[order_.id, p] >= q for p, q in order_.needs.items())
        over = max(comes[order_.id], default=world.now) - order_.due_at
        days = max(0, math.ceil(over / ONE)) if whole else world.horizon_days
        if days:
            late.add(order_.id)
            late_orders += 1
            late_days += days
            penalty += days * float(order_.penalty_per_day.amount)
    return {"cost": spend + penalty, "spend": spend, "late_orders": late_orders,
            "late_days": late_days, "impossible": impossible, "late": late}  # type: ignore[dict-item]  # fmt: skip


def draw(r: random.Random, world: Network, disruption: Disruption) -> Truth:
    return Truth(
        {
            s: max(0, round(days * r.lognormvariate(0.05, 0.35)))
            for s, days in disruption.delay_days.items()
        },
        {o.supplier_id: r.choice([0, 0, 0, 0, 0, 0, 0, 1, 2, 4]) for o in world.offers},
    )  # fmt: skip


# -------------------------------------------------------------------------- measuring


def measure() -> dict[str, Any]:
    """Four situations at a time; 800 cases take about a minute."""
    with ProcessPoolExecutor(4) as pool:
        parts = dict(zip(SITUATIONS, pool.map(_one_situation, SITUATIONS), strict=True))
    everything: dict[str, list[dict[str, float]]] = defaultdict(list)
    for rows, _ in parts.values():
        for way, those in rows.items():
            everything[way] += those
    milliseconds = [ms for _, times in parts.values() for ms in times]
    lost = [
        round(mine["cost"] - theirs["cost"])
        for mine, theirs in zip(everything["tracer"], everything["spreadsheet"], strict=True)
        if mine["cost"] - theirs["cost"] > 0.5
    ]
    return {
        "cases": len(SITUATIONS) * VARIATIONS,
        "average_cost": {
            name: {way: _average(r["cost"] for r in those) for way, those in rows.items()}
            | {"tracer_against_spreadsheet": _score(rows["tracer"], rows["spreadsheet"])}
            for name, (rows, _) in parts.items()
        },
        "all": {
            way: {
                "cost": _average(x["cost"] for x in rows),
                "spend": _average(x["spend"] for x in rows),
                "late_orders": int(sum(x["late_orders"] for x in rows)),
                "late_order_days": int(sum(x["late_days"] for x in rows)),
                "made_late_by_it": int(sum(x["harmed"] for x in rows)),
                "impossible": int(sum(x["impossible"] for x in rows)),
                "both_scorers_agree": int(sum(x["agrees"] for x in rows)),
            }
            for way, rows in everything.items()
        },
        "tracer_against": {
            way: _score(everything["tracer"], rows)
            for way, rows in everything.items()
            if way != "tracer"
        },
        "where_the_spreadsheet_was_cheaper": {
            "cases": len(lost),
            "all_together": sum(lost),
            "median": round(statistics.median(lost)),
            "largest": max(lost),
        },
        "milliseconds": {
            "median": round(statistics.median(milliseconds)),
            "p95": round(statistics.quantiles(milliseconds, n=20)[-1]),
        },
    }


def _one_situation(name: str) -> tuple[dict[str, list[dict[str, float]]], list[float]]:
    """What every way of deciding led to in each variation, and how long TRACER took."""
    planner = CpSatPlanner()
    milliseconds: list[float] = []

    def tracer(world: Network, disruption: Disruption) -> Decision:
        began = time.perf_counter()
        best = find_options(planner, world, disruption, DEFAULT_SCENARIOS, Limits())[0]
        milliseconds.append((time.perf_counter() - began) * 1000)
        return Decision(best.flows, best.expedited, best.cancelled, best.moves)

    ways: dict[str, Callable[[Network, Disruption], Decision]] = {
        "nothing": lambda w, d: Decision(net(w, d)),
        "first come": first_come,
        "spreadsheet": spreadsheet,
        "tracer": tracer,
    }
    r = random.Random(f"tracer/{name}")  # noqa: S311
    rows: dict[str, list[dict[str, float]]] = defaultdict(list)
    for _ in range(VARIATIONS):
        world, disruption = SITUATIONS[name](r)
        truth = draw(r, world, disruption)
        for way, decide in ways.items():
            decision = decide(world, disruption)
            row: dict[str, Any] = happened(world, decision, truth)
            row["agrees"] = _agrees(world, disruption, decision)
            rows[way].append(row)  # nothing is the first of the ways
            row["harmed"] = len(row["late"] - rows["nothing"][-1]["late"])
    return rows, milliseconds


def _agrees(world: Network, disruption: Disruption, d: Decision) -> bool:
    """TRACER's checker and ``happened`` say the same, if everything comes as estimated."""
    theirs = evaluate(world, disruption, d.flows, d.expedited, d.cancelled, d.moves)
    mine = happened(world, d, Truth(disruption.delay_days))
    return not theirs.violations and abs(float(theirs.total_cost.amount) - mine["cost"]) < 0.01


def _average(values: Iterable[float]) -> int:
    return round(statistics.mean(values))


def _score(mine: list[dict[str, float]], theirs: list[dict[str, float]]) -> dict[str, int]:
    gaps = [a["cost"] - b["cost"] for a, b in zip(mine, theirs, strict=True)]
    return {
        "cheaper": sum(g < -0.5 for g in gaps),
        "same": sum(abs(g) <= 0.5 for g in gaps),
        "dearer": sum(g > 0.5 for g in gaps),
    }
