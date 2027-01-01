"""Recovery planning as a constraint program (Google OR-Tools CP-SAT).

Why CP-SAT and not a plain flow problem: expediting is a fixed charge, a purchase has a minimum
size and comes in packs, and an order is as late as its *last* delivery. Those need yes/no
decisions.

Decisions are taken now and hold in every scenario; only the lateness differs per scenario:

    x[order, product, source]   quantity, and used[...]: whether any is taken
    fast[shipment]              pay to expedite it. Normal and expedited goods share one capacity:
                                it is the same shipment.
    drop[shipment]              cancel some of it and pay the fee; cut[shipment, product] says how
                                much: nobody may count on that, and as much is bought instead
    late[order, scenario]    >= lateness of every source it uses; the horizon if anything is short
    begin[production]           when a planned production begins: as planned, or later
    ready[production, scenario] >= every component's arrival + the time it takes to make it

A production is a consumer (``x`` for its components) and a source (``x`` for whoever gets the
product); what it gives needs its share of every component. No machine works on more at once than
it can. What misses its time gets the best place here, and by the rule in ``machines.py`` the first
one, so the model promises too much now and then. ``evaluate`` says what a plan is
really worth, and a plan worth less than promised is not called the best there is.

A disruption at a large company touches hundreds of orders, but mostly many small problems at
once: ``independent_parts`` takes them apart, each is solved to the end, and parts where nothing is
late are not solved at all. Only a spending limit ties them together.

Amounts are scaled to integers exactly (no floats, no rounding), quantities per product: pumps
stay whole when the oil is measured in tenths of a litre. Only where that would not fit into 64
bits (rupiah, by the gram) are costs rounded up a little for the search; what a plan costs is
always computed again, exactly, by ``evaluate``. Each strategy is solved twice:
first its goal, then, without giving any of that up, the smallest expected cost and the fewest
changes to what would happen anyway, so equal plans always resolve the same way.
"""

import math
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Final

from ortools.sat.python import cp_model

from tracer.modules.reasoning.domain.deduction import DAY, late_by, net
from tracer.modules.reasoning.domain.machines import calendars
from tracer.modules.reasoning.domain.network import (
    CENT,
    Consumer,
    Cut,
    Disruption,
    Flow,
    InboundShipment,
    Lot,
    Move,
    Network,
    Offer,
    Order,
    Production,
    SourceKind,
    arrival,
    making_order,
)
from tracer.modules.reasoning.domain.recovery import (
    Limits,
    Option,
    Scenario,
    Solution,
    Strategy,
    assess,
    do_nothing,
)

DEFAULT_TIME_LIMIT_SECONDS: Final = 15.0
MIN_SECONDS: Final = 1.0
TIDY_STEPS: Final = 0.5
FINE_PRICE: Final = Decimal("0.0001")  # of one piece, when only the whole line has a price
LARGEST: Final = 2**61  # the solver adds up costs in 64 bits
_SOLVED: Final = (cp_model.OPTIMAL, cp_model.FEASIBLE)


class CpSatPlanner:
    def __init__(self, time_limit_seconds: float = DEFAULT_TIME_LIMIT_SECONDS) -> None:
        self._time_limit = time_limit_seconds

    def solve(
        self,
        network: Network,
        disruption: Disruption,
        scenarios: Sequence[Scenario],
        limits: Limits,
        strategy: Strategy,
    ) -> Solution | None:
        whole = limits.max_spend is not None and strategy is not Strategy.NO_SPEND
        parts = [network] if whole else independent_parts(network, disruption)
        end = time.monotonic() + self._time_limit
        flows: list[Flow] = []
        fast: set[str] = set()
        dropped: set[Cut] = set()
        moves: set[Move] = set()
        proven = True
        for part in parts:  # smallest first: the largest gets the time the others leave
            baseline = do_nothing(part, disruption, scenarios)
            if baseline.worst_total.amount == 0:
                flows += baseline.flows
                continue
            seconds = max(end - time.monotonic(), MIN_SECONDS)
            solved = self._solve_part(part, disruption, scenarios, limits, strategy, seconds)
            if solved is None:
                return None
            flows += solved.flows
            fast |= solved.expedited
            dropped |= solved.cancelled
            moves |= solved.moves
            proven = proven and solved.proven_optimal
        return Solution(tuple(flows), frozenset(fast), frozenset(dropped), frozenset(moves), proven)

    def _solve_part(
        self,
        network: Network,
        disruption: Disruption,
        scenarios: Sequence[Scenario],
        limits: Limits,
        strategy: Strategy,
        seconds: float,
    ) -> Solution | None:
        built = _Model(network, disruption, scenarios, limits)
        model = built.model
        if strategy is Strategy.NO_SPEND:
            model.add(built.spend == 0)
        goal = built.worst if strategy is Strategy.CAUTIOUS else built.expected
        model.minimize(goal)
        baseline = net(network, disruption)
        built.start_from(Solution(baseline))  # always possible, so there is always an answer
        solver = _solver(seconds)
        status = solver.solve(model)
        if status not in _SOLVED:
            return None
        proven = status == cp_model.OPTIMAL
        first = built.read(solver)
        built.start_from(first)
        # Same goal value, then cheapest in expectation, then least change.
        model.add(goal <= round(solver.objective_value))
        model.minimize(built.expected * (len(built.used) + 1) + built.changes(baseline))
        tidy = _solver(seconds)
        # Not worth much waiting. Counted in the solver's own steps: the same on every machine.
        tidy.parameters.max_deterministic_time = TIDY_STEPS
        tidied = tidy.solve(model) in _SOLVED
        best = built.read(tidy) if tidied else first
        if network.work_centers:
            real = assess(network, disruption, scenarios, strategy, *best[:4])
            proven = proven and built.promises(tidy if tidied else solver, real)
        return best._replace(proven_optimal=proven)


def _solver(seconds: float) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_workers = 1  # one worker and a fixed seed: same input, same plan
    solver.parameters.random_seed = 7
    # Fixed charges and "as late as the last delivery" have a weak relaxation without it.
    solver.parameters.linearization_level = 2
    return solver


def independent_parts(network: Network, disruption: Disruption) -> list[Network]:
    """The network split where no decision about one part changes another, smallest first.

    Products belong together if one order needs both, if one is made from the other, or if one
    shipment that could be expedited or cancelled carries both. Any other shipment has its own
    quantity of each product, so it does not count.
    """
    leader = {p: p for c in network.consumers.values() for p in c.needs}
    leader |= {p.product_id: p.product_id for p in network.productions}

    def find(product: str) -> str:
        while leader[product] != product:
            leader[product] = leader[leader[product]]
            product = leader[product]
        return product

    def join(products: Iterable[str]) -> None:
        needed = [p for p in products if p in leader]
        for other in needed[1:]:
            leader[find(other)] = find(needed[0])

    consumers = network.consumers
    lots = {lot.id: lot for lot in network.lots}
    on: dict[str, str] = {}  # work center -> something made there
    for order in network.orders:
        join(order.needs)
    for production in network.productions:
        join([production.product_id, *production.needs])
        if production.uses is not None:  # whoever is late here may wait for the other there
            join([on.setdefault(production.uses, production.product_id), production.product_id])
    for shipment in network.shipments:
        one_decision = shipment.expedite_cost is not None or shipment.can_be_cancelled
        if one_decision and disruption.delay_days.get(shipment.id):
            join(shipment.carries)
    for r in network.reservations:
        if r.order_id in consumers and r.lot_id in lots:
            join([lots[r.lot_id].product_id, *consumers[r.order_id].needs])
    # Every row goes to its part once: O(rows), however many parts there are.
    part_of = {product: find(product) for product in leader}
    orders, stock, offers, made, inbound, reserved, promised = (_by_part() for _ in range(7))
    for order in network.orders:
        if order.needs:
            orders[part_of[next(iter(order.needs))]].append(order)
    for rows, parts in (
        (network.lots, stock),
        (network.offers, offers),
        (network.productions, made),
        (network.promised, promised),
    ):
        for row in rows:
            if row.product_id in part_of:
                parts[part_of[row.product_id]].append(row)
    for shipment in network.shipments:
        carries: dict[str, dict[str, Decimal]] = defaultdict(dict)
        for product, quantity in shipment.carries.items():
            if product in part_of:
                carries[part_of[product]][product] = quantity
        for key, goods in carries.items():
            rest = replace(shipment, carries=goods)
            if len(goods) < len(shipment.carries) and not shipment.in_parts:
                rest = replace(rest, cancel_fee=None)  # nobody replaces what nobody needs
            inbound[key].append(rest)
    for r in network.reservations:
        if r.lot_id in lots and lots[r.lot_id].product_id in part_of:
            reserved[part_of[lots[r.lot_id].product_id]].append(r)
    return [
        replace(
            network,
            lots=tuple(stock[key]),
            reservations=tuple(reserved[key]),
            shipments=tuple(inbound[key]),
            orders=tuple(orders[key]),
            offers=tuple(offers[key]),
            productions=tuple(made[key]),
            promised=tuple(promised[key]),
        )
        for key in sorted(dict.fromkeys(part_of.values()), key=lambda k: len(orders[k]))
    ]


def _by_part() -> dict[str, list[Any]]:
    return defaultdict(list)


def _digits(values: Iterable[Decimal]) -> int:
    """How many decimal places are needed to write every value exactly."""
    exponents = (v.normalize().as_tuple().exponent for v in values)
    return max((-e for e in exponents if isinstance(e, int) and e < 0), default=0)


def _scale(values: Iterable[Decimal]) -> int:
    return int(10 ** _digits(values))


class _Model:
    def __init__(
        self,
        network: Network,
        disruption: Disruption,
        scenarios: Sequence[Scenario],
        limits: Limits,
    ) -> None:
        self.model = cp_model.CpModel()
        self._network = network
        self._versions = [s.of(disruption) for s in scenarios]
        self._offers = [
            o
            for o in network.offers
            if o.supplier_id not in limits.excluded_suppliers | disruption.unavailable_suppliers
        ]
        self._productions = making_order(network.productions)
        self._sites = {s.id: s for s in network.sites}
        # What could serve a product, so that no order looks at the goods of another product.
        self._lots_of: dict[str, list[Lot]] = defaultdict(list)
        self._shipments_of: dict[str, list[InboundShipment]] = defaultdict(list)
        self._productions_of: dict[str, list[Production]] = defaultdict(list)
        self._offers_of: dict[str, list[Offer]] = defaultdict(list)
        for lot in network.lots:
            if lot.id not in disruption.unusable_lots:
                self._lots_of[lot.product_id].append(lot)
        for shipment in network.shipments:
            for product in shipment.carries:
                self._shipments_of[product].append(shipment)
        for production in self._productions:
            self._productions_of[production.product_id].append(production)
        for offer in self._offers:
            self._offers_of[offer.product_id].append(offer)
        self._per_unit = self._quantity_scales()
        self._wanted: dict[str, Decimal] = defaultdict(Decimal)
        for c in network.consumers.values():
            for product, need in c.needs.items():
                self._wanted[product] += c.most_of(product) if isinstance(c, Production) else need
        for s in network.shipments:
            if s.can_be_cancelled:
                for product, quantity in s.carries.items():
                    self._wanted[product] = max(self._wanted[product], quantity)
        self._cost_scale = self._largest_scale(limits)

        self.used: dict[tuple[str, str, SourceKind, str], cp_model.IntVar] = {}
        self._x: dict[tuple[str, str, SourceKind, str], cp_model.IntVar] = {}
        self._late = {
            (o.id, i): self.model.new_int_var(0, network.horizon_days * 10, "")
            for o in network.orders
            for i in range(len(scenarios))
        }
        self._taken: dict[tuple[SourceKind, str, str], list[cp_model.IntVar]] = defaultdict(list)
        self._bought: dict[tuple[str, str, str | None], list[cp_model.IntVar]] = defaultdict(list)
        self._spend: list[cp_model.LinearExprT] = []
        self._saved: list[cp_model.LinearExprT] = []
        delayed = [s for s in network.shipments if disruption.delay_days.get(s.id)]
        self._fast = {
            s.id: self.model.new_bool_var("") for s in delayed if s.expedite_cost is not None
        }
        self._drop = {s.id: self.model.new_bool_var("") for s in delayed if s.can_be_cancelled}
        self._cut = {
            (s.id, product): self._part(s, product)
            for s in delayed
            if s.can_be_cancelled
            for product in s.carries
        }
        self._ready = self._ready_times()
        self._reasons: dict[tuple[str, int], list[cp_model.IntVar]] = defaultdict(list)
        self._planned = {
            m.id: self._begins(m) for m in self._productions if m.planned and m.uses and m.takes
        }
        for production in self._productions:
            self._make(production)
        self._share_machines()
        for order in network.orders:
            self._serve(order)
        self._respect_capacity()
        self._buy()
        for shipment in network.shipments:
            if shipment.id in self._fast and shipment.expedite_cost is not None:
                self._spend.append(
                    self._fast[shipment.id] * self._money(shipment.expedite_cost.amount)
                )
            if shipment.id in self._drop and shipment.cancel_fee is not None:
                drop = self._drop[shipment.id]
                self._spend.append(drop * self._money(shipment.cancel_fee.amount))
                if shipment.in_parts:
                    for product, quantity in shipment.carries.items():
                        each = shipment.line_values[product].amount / quantity
                        price = int(each * self._cost_scale / self._per_unit[product])
                        self._saved.append(self._cut[shipment.id, product] * price)
                elif shipment.value is not None:
                    self._saved.append(drop * self._money(shipment.value.amount))

        self.spend = cp_model.LinearExpr.sum(self._spend)
        cost = self.spend - cp_model.LinearExpr.sum(self._saved)
        if limits.max_spend is not None:
            self.model.add(self.spend <= self._money(limits.max_spend.amount))
        penalties = [
            cp_model.LinearExpr.sum(
                [
                    self._late[o.id, i] * self._money(o.penalty_per_day.amount)
                    for o in network.orders
                ]
            )
            for i in range(len(scenarios))
        ]
        self.expected = cost * 100 + cp_model.LinearExpr.sum(
            [p * s.percent for p, s in zip(penalties, scenarios, strict=True)]
        )
        # For one plan, a longer delay is never cheaper: only a scenario that is the longest in some
        # way can be the worst case.
        days = [(s.extra_days, s.purchase_days) for s in scenarios]
        longest = [
            i
            for i, d in enumerate(days)
            if not any(e != d and e[0] >= d[0] and e[1] >= d[1] for e in days)
        ]
        self.worst = cost + penalties[longest[0]]
        if len({days[i] for i in longest}) > 1:
            most = self.model.new_int_var(0, LARGEST, "")
            for i in longest:
                self.model.add(most >= penalties[i])
            self.worst = cost + most

        self._protect(limits, disruption, scenarios)

    def changes(self, baseline: Iterable[Flow]) -> cp_model.LinearExpr:
        """How many quantities, per order and source, differ from what would happen anyway. Moving
        goods between sources an order already uses is work for someone too. Added only when it is
        minimised: the first, hard search is slower with it."""
        usual = {(f.order_id, f.product_id, f.source, f.source_id): f.quantity for f in baseline}
        changed: list[cp_model.LinearExprT] = [*self._drop.values(), *self._moved.values()]
        for key, x in self._x.items():
            if key not in usual:
                changed.append(self.used[key])
                continue
            differs = self.model.new_bool_var("")
            self.model.add(x == self._units(key[1], usual[key])).only_enforce_if(~differs)
            changed.append(differs)
        return cp_model.LinearExpr.sum(changed)

    def _part(self, shipment: InboundShipment, product: str) -> cp_model.LinearExprT:
        """How much of it is cancelled: nothing without ``drop``, else what the supplier sells."""
        there, drop = self._units(product, shipment.carries[product]), self._drop[shipment.id]
        pack = self._units(product, shipment.packs.get(product, Decimal(1)))
        if not shipment.in_parts or there % pack:
            whole = self.model.new_bool_var("") if shipment.in_parts else drop
            self.model.add(whole <= drop)
            return whole * there
        packs = self.model.new_int_var(0, there // pack, "")
        self.model.add(packs <= there // pack * drop)
        return packs * pack

    # -------------------------------------------------------------- constraints

    def _serve(self, order: Order) -> None:
        incomplete = self.model.new_bool_var("")
        for i in range(len(self._versions)):
            self.model.add(self._late[order.id, i] >= self._network.horizon_days * incomplete)
        for product, need in order.needs.items():
            wanted = self._units(product, need)
            short = self.model.new_int_var(0, wanted, "")
            parts = self._sources(order, product, wanted)
            self.model.add(cp_model.LinearExpr.sum(parts) + short == wanted)
            self.model.add(short <= wanted * incomplete)

    def _make(self, m: Production) -> None:
        """Its components: enough of each for whatever it gives, however little that is."""
        gives = self.model.new_int_var(0, self._units(m.product_id, m.quantity), "")
        self._gives[m.id] = gives
        if not m.planned and m.uses:
            self._runs[m.id] = self.model.new_bool_var("")
            self.model.add(gives <= self._units(m.product_id, m.quantity) * self._runs[m.id])
        if m.cost_per_unit is not None:
            self._spend.append(gives * self._price(m.product_id, m.cost_per_unit.amount))
        for component, need in m.needs.items():
            most = self._units(component, m.most_of(component))
            got = cp_model.LinearExpr.sum(self._sources(m, component, most))
            self.model.add(got <= most)
            # got / need >= gives / batch, without dividing
            self.model.add(
                got * self._units(m.product_id, m.batch) >= gives * self._units(component, need)
            )

    def _sources(self, to: Consumer, product: str, wanted: int) -> list[cp_model.IntVar]:
        """A quantity from everything that could serve this; each also decides how late it is."""
        network, now = self._network, self._network.now
        parts: list[cp_model.IntVar] = []
        from_plans = not isinstance(to, Production) or to.planned
        for lot in self._lots_of[product]:
            site, days = self._sites[lot.site_id], 0
            away = to.site_id is not None and lot.site_id != to.site_id
            if away and site.transfer_cost_per_unit is None:
                continue
            x = self._source(to, product, SourceKind.LOT, lot.id, wanted)
            if away and site.transfer_cost_per_unit is not None:
                days = site.transfer_days
                self._spend.append(x * self._price(product, site.transfer_cost_per_unit.amount))
            self._arrives(to, product, SourceKind.LOT, lot.id, now + days * DAY)
            parts.append(x)
        for shipment in self._shipments_of[product] if from_plans else ():
            if not _reaches(shipment.site_id, to.site_id):
                continue
            parts.append(self._source(to, product, SourceKind.SHIPMENT, shipment.id, wanted))
            used = self.used[to.id, product, SourceKind.SHIPMENT, shipment.id]
            for i, version in enumerate(self._versions):
                normal, fast = (
                    arrival(network, version, shipment, expedited=e) for e in (False, True)
                )
                self._after(to, i, used, normal, self._fast.get(shipment.id), fast)
        for m in self._productions_of[product] if from_plans else ():
            if m.id == to.id or not _reaches(m.site_id, to.site_id):
                continue
            parts.append(self._source(to, product, SourceKind.PRODUCTION, m.id, wanted))
            self._after_production(to, self.used[to.id, product, SourceKind.PRODUCTION, m.id], m)
        for offer in self._offers_of[product]:
            x = self._source(to, product, SourceKind.OFFER, offer.supplier_id, wanted)
            self._bought[offer.supplier_id, product, to.site_id].append(x)
            used = self.used[to.id, product, SourceKind.OFFER, offer.supplier_id]
            for i, version in enumerate(self._versions):
                days = offer.lead_time_days + version.purchase_delay_days
                self._after(to, i, used, now + days * DAY)
            parts.append(x)
        return parts

    def _source(
        self, to: Consumer, product: str, kind: SourceKind, source: str, wanted: int
    ) -> cp_model.IntVar:
        key = (to.id, product, kind, source)
        x, used = self.model.new_int_var(0, wanted, ""), self.model.new_bool_var("")
        self.model.add(x <= wanted * used)
        self.model.add(x >= used)
        self._x[key], self.used[key] = x, used
        self._taken[kind, source, product].append(x)
        return x

    # -------------------------------------------------------------------- time

    def _arrives(
        self, to: Consumer, product: str, kind: SourceKind, source: str, at: datetime
    ) -> None:
        """The same in every scenario."""
        for i in range(len(self._versions)):
            self._after(to, i, self.used[to.id, product, kind, source], at)

    def _after(
        self,
        to: Consumer,
        scenario: int,
        used: cp_model.IntVar,
        at: datetime,
        fast: cp_model.IntVar | None = None,
        at_fast: datetime | None = None,
    ) -> None:
        """If ``used``, ``to`` waits until ``at``, or ``at_fast`` if that is paid for."""
        if isinstance(to, Order):
            late, normal = self._late[to.id, scenario], late_by(to.due_at, at)
            if fast is None or at_fast is None:
                self.model.add(late >= normal * used)
            else:
                self.model.add(
                    late >= normal * used - (normal - late_by(to.due_at, at_fast)) * fast
                )
            return
        ready = self._ready[to.id, scenario]
        if fast is None or at_fast is None:
            self.model.add(ready >= self._ticks(at + to.takes)).only_enforce_if(used)
        else:
            self.model.add(ready >= self._ticks(at + to.takes)).only_enforce_if(used, ~fast)
            self.model.add(ready >= self._ticks(at_fast + to.takes)).only_enforce_if(used)
        if to.planned and to.uses:
            self._late_if(to, scenario, self._ticks(at), used, *([] if fast is None else [~fast]))
            if fast is not None and at_fast is not None:
                self._late_if(to, scenario, self._ticks(at_fast), used)

    def _late_if(
        self, m: Production, scenario: int, at: cp_model.LinearExprT, *given: cp_model.LiteralT
    ) -> None:
        """One reason why it may begin later than planned: a component that comes after that."""
        if m.id not in self._begin or (isinstance(at, int) and at <= self._ticks(m.starts_at)):
            return
        reason = self.model.new_bool_var("")
        for condition in given:
            self.model.add_implication(reason, condition)
        self.model.add(at > self._begin[m.id]).only_enforce_if(reason)
        self._reasons[m.id, scenario].append(reason)

    def _after_production(self, to: Consumer, used: cp_model.IntVar, m: Production) -> None:
        for i in range(len(self._versions)):
            ready = self._ready[m.id, i]
            if isinstance(to, Order):
                late, due = self._late[to.id, i], self._ticks(to.due_at)
                self.model.add(late * self._ticks_of(DAY) >= ready - due).only_enforce_if(used)
                # Known without waiting for the components; helps the solver to see it early.
                earliest = max(self._network.now, m.starts_at) + m.takes
                self.model.add(late >= late_by(to.due_at, earliest) * used)
            else:
                self.model.add(
                    self._ready[to.id, i] >= ready + self._ticks_of(to.takes)
                ).only_enforce_if(used)
                self._late_if(to, i, ready, used)

    def _share_machines(self) -> None:
        on: dict[str, list[Production]] = defaultdict(list)
        for m in self._productions:
            if m.uses and m.takes:
                on[m.uses].append(m)
        network, as_planned = self._network, calendars(self._network)
        lanes = {c.id: c.lanes for c in network.work_centers}
        for center, made_there in on.items():
            if center not in lanes:
                continue
            others = []
            for b in network.bookings:
                if b.work_center_id == center and b.ends > network.now:
                    begins = max(0, self._ticks(b.begins))
                    size = self._ticks(b.ends) - begins
                    others.append(self.model.new_fixed_size_interval_var(begins, size, ""))
            # An ERP that plans more than there is room for keeps its plan: what is in time stays.
            most = max(lanes[center], as_planned[center].most())
            slots = [self._planned[m.id] for m in made_there if m.planned]
            slots += others
            self.model.add_cumulative(slots, [1] * len(slots), most)
            for i in range(len(self._versions)):
                slots = []
                for m in made_there:
                    ready, takes = self._ready[m.id, i], self._ticks_of(m.takes)
                    if m.id in self._begin:
                        begin, late = self._begin[m.id], self.model.new_bool_var("")
                        self.model.add(ready - takes >= begin)
                        self.model.add(ready - takes == begin).only_enforce_if(~late)
                        self.model.add_bool_or(*self._reasons[m.id, i], ~late)
                    if m.planned:
                        slot = self.model.new_interval_var(ready - takes, takes, ready, "")
                    else:
                        slot = self.model.new_optional_interval_var(
                            ready - takes, takes, ready, self._runs[m.id], ""
                        )
                    slots.append(slot)
                slots += others
                self.model.add_cumulative(slots, [1] * len(slots), most)

    def _begins(self, m: Production) -> cp_model.IntervalVar:
        """Its place in the new plan. Never earlier: nobody knows why it was planned that day."""
        planned, takes = self._ticks(m.starts_at), self._ticks_of(m.takes)
        begin = self.model.new_int_var(planned, max(planned, self._end), "")
        moved = self._moved[m.id] = self.model.new_bool_var("")
        self.model.add(begin == planned).only_enforce_if(~moved)
        self._begin[m.id] = begin
        return self.model.new_interval_var(begin, takes, begin + takes, "")

    def _ready_times(self) -> dict[tuple[str, int], cp_model.IntVar]:
        """Production needs moments, not days late. They are counted in the coarsest step that
        hits every moment of this network exactly: usually days, never less than exact."""
        self._gives: dict[str, cp_model.IntVar] = {}
        self._runs: dict[str, cp_model.IntVar] = {}
        self._begin: dict[str, cp_model.IntVar] = {}
        self._moved: dict[str, cp_model.IntVar] = {}
        self._tick = timedelta(days=1)
        if not self._productions:
            return {}
        network = self._network
        moments = [o.due_at for o in network.orders] + [p.starts_at for p in self._productions]
        moments += [max(at, network.now) for b in network.bookings for at in (b.begins, b.ends)]
        for version in self._versions:
            for s in network.shipments:
                moments += [arrival(network, version, s, expedited=e) for e in (False, True)]
        spans = [m - network.now for m in moments] + [p.takes for p in self._productions]
        micro = timedelta(microseconds=1)
        self._tick = math.gcd(DAY // micro, *(s // micro for s in spans)) * micro
        latest = max([*moments, network.now], key=lambda m: m)
        slowest = max([o.lead_time_days for o in self._offers], default=0)
        slowest += max(v.purchase_delay_days for v in self._versions)
        slowest = max([slowest, *(s.transfer_days for s in network.sites)])
        end = self._ticks(latest + slowest * DAY + sum((p.takes for p in self._productions), DAY))
        self._end = end
        return {
            (p.id, i): self.model.new_int_var(
                self._ticks(max(p.starts_at, network.now) + p.takes), end, ""
            )
            for p in self._productions
            for i in range(len(self._versions))
        }

    def _ticks_of(self, span: timedelta) -> int:
        return span // self._tick

    def _ticks(self, at: datetime) -> int:
        return self._ticks_of(at - self._network.now)

    # ---------------------------------------------------------------- supply

    def _respect_capacity(self) -> None:
        network = self._network
        known = network.consumers
        reserved: dict[str, Decimal] = defaultdict(Decimal)
        for r in network.reservations:
            if r.order_id not in known:
                reserved[r.lot_id] += r.quantity
        for lot in network.lots:
            taken = cp_model.LinearExpr.sum(self._taken[SourceKind.LOT, lot.id, lot.product_id])
            self.model.add(taken <= self._units(lot.product_id, lot.quantity - reserved[lot.id]))
        for shipment in network.shipments:
            for product, quantity in shipment.carries.items():
                taken = cp_model.LinearExpr.sum(
                    self._taken[SourceKind.SHIPMENT, shipment.id, product]
                )
                there = self._units(product, quantity)
                self.model.add(taken <= there - self._cut.get((shipment.id, product), 0))
        for m in self._productions:
            taken = cp_model.LinearExpr.sum(self._taken[SourceKind.PRODUCTION, m.id, m.product_id])
            self.model.add(taken == self._gives[m.id])

    def _buy(self) -> None:
        """One purchase per supplier, product and place: at least the minimum, in whole packs."""
        offers = {(o.supplier_id, o.product_id): o for o in self._offers}
        sizes: dict[Offer, list[cp_model.IntVar]] = defaultdict(list)
        instead: dict[str, list[cp_model.LinearExprT]] = defaultdict(list)
        cut: dict[str, list[cp_model.LinearExprT]] = defaultdict(list)
        for (_, product), amount in self._cut.items():
            cut[product].append(amount)
        for (supplier, product, _), parts in self._bought.items():
            offer = offers[supplier, product]
            # Nobody buys more than everybody needs or a cancelled purchase would have brought,
            # rounded up to what is sold.
            most = self._units(
                product, min(offer.available, offer.order_size(self._wanted[product]))
            )
            wanted = cp_model.LinearExpr.sum(parts)
            size, buy = self.model.new_int_var(0, most, ""), self.model.new_bool_var("")
            self.model.add(wanted <= size)
            self.model.add(wanted <= most * buy)
            least = min(self._units(product, offer.minimum_order), most + 1)
            self.model.add(size >= least * buy)
            if offer.pack is None:
                self._spend.append(size * self._price(product, offer.unit_price.amount))
            else:
                pack = self._units(product, offer.pack)
                packs = self.model.new_int_var(0, most // pack, "")
                self.model.add(size == packs * pack)
                self._spend.append(packs * self._money(offer.unit_price.amount))
            sizes[offer].append(size)
            if product in cut:
                instead[product].append(self._whole_packs(offer, wanted, most))
        for offer, all_sizes in sizes.items():
            self.model.add(
                cp_model.LinearExpr.sum(all_sizes) <= self._units(offer.product_id, offer.available)
            )
        for product, amounts in cut.items():
            self.model.add(
                cp_model.LinearExpr.sum(instead[product]) >= cp_model.LinearExpr.sum(amounts)
            )

    def _whole_packs(
        self, offer: Offer, wanted: cp_model.LinearExpr, most: int
    ) -> cp_model.LinearExprT:
        """What is bought to get ``wanted``, with the rest of the last pack. The size of the
        purchase says too much: nothing keeps the solver from buying for nobody."""
        if offer.pack is None:
            return wanted
        pack = self._units(offer.product_id, offer.pack)
        packs = self.model.new_int_var(0, most // pack, "")
        self.model.add(packs * pack <= wanted + pack - 1)
        return packs * pack

    def _protect(
        self, limits: Limits, disruption: Disruption, scenarios: Sequence[Scenario]
    ) -> None:
        if not limits.protected_orders:
            return
        before = do_nothing(self._network, disruption, scenarios)
        for i, (_, outcome) in enumerate(before.outcomes):
            for order in outcome.orders:
                if order.order_id in limits.protected_orders:
                    self.model.add(self._late[order.order_id, i] <= order.late_days)

    def start_from(self, plan: Solution) -> None:
        """A plan to improve on: a hint for the solver, never a constraint."""
        taken = {(f.order_id, f.product_id, f.source, f.source_id): f.quantity for f in plan.flows}
        self.model.clear_hints()  # type: ignore[no-untyped-call]
        for key, x in self._x.items():
            quantity = self._units(key[1], taken.get(key, Decimal(0)))
            self.model.add_hint(x, quantity)
            self.model.add_hint(self.used[key], quantity > 0)
        begins = {m.production_id: m.starts_at for m in plan.moves}
        for m in self._productions:
            if m.id in self._begin:
                self.model.add_hint(self._begin[m.id], self._ticks(begins.get(m.id, m.starts_at)))
                self.model.add_hint(self._moved[m.id], m.id in begins)
        cut = {c.shipment_id for c in plan.cancelled}
        for chosen, where in ((plan.expedited, self._fast), (cut, self._drop)):
            for shipment, variable in where.items():
                self.model.add_hint(variable, shipment in chosen)

    # ------------------------------------------------------------------ scaling

    def _quantity_scales(self) -> dict[str, int]:
        """Per product: into how many steps one unit is divided."""
        network = self._network
        found: dict[str, list[Decimal]] = defaultdict(list)
        for c in network.consumers.values():
            for product, quantity in c.needs.items():
                found[product].append(quantity)
        for s in network.shipments:
            for product, quantity in s.carries.items():
                found[product] += [quantity, s.packs.get(product, quantity)]
        lots = {lot.id: lot.product_id for lot in network.lots}
        for lot in network.lots:
            found[lot.product_id].append(lot.quantity)
        for r in network.reservations:
            if r.lot_id in lots:
                found[lots[r.lot_id]].append(r.quantity)
        for o in self._offers:
            found[o.product_id] += [o.available, o.minimum_order, o.pack or Decimal(0)]
        for p in network.productions:
            found[p.product_id] += [p.quantity, p.batch]
        return {product: _scale(values) for product, values in found.items()}

    def _units(self, product: str, quantity: Decimal) -> int:
        return int((quantity * self._per_unit[product]).to_integral_value(ROUND_CEILING))

    def _largest_scale(self, limits: Limits) -> Decimal:
        """Into how many steps one unit of money is divided: enough for every price to be exact,
        if the sum of everything a plan could cost still fits."""
        network, scenario = self._network, 100
        longest = network.horizon_days * 10
        costs = [o.penalty_per_day.amount * longest for o in network.orders]
        prices = [o.penalty_per_day.amount for o in network.orders]
        for o in self._offers:
            prices.append(o.unit_price.amount)
            costs.append(o.cost(o.order_size(self._wanted[o.product_id])).amount)
        for s in network.shipments:
            once = [m.amount for m in (s.expedite_cost, s.cancel_fee, s.value) if m]
            values = {p: m.amount for p, m in s.line_values.items() if p in s.carries}
            prices += [
                *once,
                *((v / s.carries[p]).quantize(FINE_PRICE, ROUND_FLOOR) for p, v in values.items()),
            ]
            costs += [*once, *values.values()]
        goods = sum(self._wanted.values(), Decimal(0))
        for each in [s.transfer_cost_per_unit for s in network.sites] + [
            p.cost_per_unit for p in network.productions
        ]:
            if each is not None:
                prices.append(each.amount)
                costs.append(each.amount * goods)
        if limits.max_spend is not None:
            prices.append(limits.max_spend.amount)
        sources = Counter([p for s in network.shipments for p in s.carries])
        sources.update(lot.product_id for lot in network.lots)
        sources.update(o.product_id for o in self._offers)
        sources.update(p.product_id for p in network.productions)
        choices = sum(sources[p] for c in network.consumers.values() for p in c.needs)
        scale = Decimal(_scale(prices) * max(self._per_unit.values(), default=1))
        while sum(costs) * scale * scenario * (choices + 1) > LARGEST:
            scale /= 10
        return scale

    def _money(self, amount: Decimal) -> int:
        return int((amount * self._cost_scale).to_integral_value(ROUND_CEILING))

    def _price(self, product: str, per_unit: Decimal) -> int:
        """The cost of one *scaled* unit, in the same scale as ``_money``."""
        return self._money(per_unit / self._per_unit[product])

    def promises(self, solver: cp_model.CpSolver, real: Option) -> bool:
        """Whether the plan is worth what this model says. It rounds in units of its own scale."""
        expected = Decimal(solver.value(self.expected)) / 100 / self._cost_scale
        return real.expected_total.amount <= expected + CENT * (1 + len(self._x))

    def read(self, solver: cp_model.CpSolver) -> Solution:
        flows = tuple(
            Flow(*key, Decimal(solver.value(x)) / self._per_unit[key[1]])
            for key, x in self._x.items()
            if solver.value(x) > 0
        )
        used = {f.source_id for f in flows if f.source is SourceKind.SHIPMENT}
        fast = frozenset(s for s, v in self._fast.items() if solver.value(v) and s in used)
        dropped = frozenset(
            Cut(s, p, Decimal(solver.value(v)) / self._per_unit[p])
            for (s, p), v in self._cut.items()
            if solver.value(v)
        )
        moves = frozenset(
            Move(p, self._network.now + solver.value(self._begin[p]) * self._tick)
            for p, v in self._moved.items()
            if solver.value(v)
        )
        return Solution(flows, fast, dropped, moves)


def _reaches(source: str | None, target: str | None) -> bool:
    return source is None or target is None or source == target
