"""Recovery planning as a constraint program (Google OR-Tools CP-SAT).

Why CP-SAT and not a plain flow problem: expediting is a fixed charge, a purchase has a minimum
size, and an order is as late as its *last* delivery. Those need yes/no decisions.

Decisions are taken now and hold in every scenario; only the lateness differs per scenario:

    x[order, product, source]   quantity, and used[...]: whether any is taken
    fast[shipment]              pay to expedite it. Normal and expedited goods share one capacity:
                                it is the same shipment.
    late[order, scenario]    >= lateness of every source it uses; the horizon if anything is short

Amounts are scaled to integers exactly (no floats, no rounding). Each strategy is solved twice:
first its goal, then, without giving any of that up, the smallest expected cost and the fewest
changes to what would happen anyway, so equal plans always resolve the same way.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Final

from ortools.sat.python import cp_model

from tracer.modules.reasoning.domain.deduction import late_by, net
from tracer.modules.reasoning.domain.network import (
    Disruption,
    Flow,
    Network,
    Order,
    SourceKind,
    arrival,
)
from tracer.modules.reasoning.domain.recovery import Limits, Scenario, Strategy, do_nothing

DEFAULT_TIME_LIMIT_SECONDS: Final = 5.0
TIDY_STEPS: Final = 0.5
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
    ) -> tuple[tuple[Flow, ...], frozenset[str], bool] | None:
        built = _Model(network, disruption, scenarios, limits)
        model = built.model
        if strategy is Strategy.NO_SPEND:
            model.add(built.spend == 0)
        goal = built.worst if strategy is Strategy.CAUTIOUS else built.expected
        model.minimize(goal)
        solver = self._solver()
        status = solver.solve(model)
        if status not in _SOLVED:
            return None
        proven = status == cp_model.OPTIMAL
        first = built.read(solver)
        # Same goal value, then cheapest in expectation, then least change.
        model.add(goal <= round(solver.objective_value))
        model.minimize(built.expected * (len(built.used) + 1) + built.changes)
        tidy = self._solver()
        # Not worth much waiting. Counted in the solver's own steps: the same on every machine.
        tidy.parameters.max_deterministic_time = TIDY_STEPS
        return (*(built.read(tidy) if tidy.solve(model) in _SOLVED else first), proven)

    def _solver(self) -> cp_model.CpSolver:
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = self._time_limit
        solver.parameters.num_workers = 1  # one worker and a fixed seed: same input, same plan
        solver.parameters.random_seed = 7
        return solver


def _digits(values: Iterable[Decimal]) -> int:
    """How many decimal places are needed to write every value exactly."""
    exponents = (v.normalize().as_tuple().exponent for v in values)
    return max((-e for e in exponents if isinstance(e, int) and e < 0), default=0)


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
        self._offers = [
            o
            for o in network.offers
            if o.supplier_id not in limits.excluded_suppliers | disruption.unavailable_suppliers
        ]
        quantities = [q for o in network.orders for q in o.needs.values()]
        quantities += [q for s in network.shipments for q in s.carries.values()]
        quantities += [lot.quantity for lot in network.lots]
        quantities += [r.quantity for r in network.reservations]
        quantities += [q for o in self._offers for q in (o.available, o.minimum_order)]
        amounts = [o.penalty_per_day.amount for o in network.orders]
        amounts += [o.unit_price.amount for o in self._offers]
        amounts += [s.expedite_cost.amount for s in network.shipments if s.expedite_cost]
        amounts += [
            s.transfer_cost_per_unit.amount for s in network.sites if s.transfer_cost_per_unit
        ]
        if limits.max_spend is not None:
            amounts.append(limits.max_spend.amount)
        self._per_unit = 10 ** _digits(quantities)
        self._per_money = 10 ** _digits(amounts)

        self.used: dict[tuple[str, str, SourceKind, str], cp_model.IntVar] = {}
        self._x: dict[tuple[str, str, SourceKind, str], cp_model.IntVar] = {}
        self._late = {
            (o.id, i): self.model.new_int_var(0, network.horizon_days * 10, "")
            for o in network.orders
            for i in range(len(scenarios))
        }
        self._taken: dict[tuple[SourceKind, str, str], list[cp_model.IntVar]] = defaultdict(list)
        self._disruptions = [disruption.later(s.extra_days) for s in scenarios]
        self._spend: list[cp_model.LinearExprT] = []
        self._fast = {
            s.id: self.model.new_bool_var("")
            for s in network.shipments
            if s.expedite_cost is not None and disruption.delay_days.get(s.id)
        }
        for order in network.orders:
            self._serve(order, disruption)
        self._respect_capacity(disruption)
        for shipment in network.shipments:
            if shipment.id in self._fast and shipment.expedite_cost is not None:
                self._spend.append(
                    self._fast[shipment.id] * self._money(shipment.expedite_cost.amount)
                )

        self.spend = cp_model.LinearExpr.sum(self._spend)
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
        self.expected = self.spend * 100 + cp_model.LinearExpr.sum(
            [p * s.percent for p, s in zip(penalties, scenarios, strict=True)]
        )
        self.worst = self.model.new_int_var(0, 2**60, "")
        for penalty in penalties:
            self.model.add(self.worst >= self.spend + penalty)

        baseline = net(network, disruption)
        usual = {(f.order_id, f.product_id, f.source, f.source_id) for f in baseline}
        self.changes = cp_model.LinearExpr.sum(
            [u for key, u in self.used.items() if key not in usual]
        )
        self._protect(limits, disruption, scenarios)

    # -------------------------------------------------------------- constraints

    def _serve(self, order: Order, disruption: Disruption) -> None:
        network = self._network
        sites = {s.id: s for s in network.sites}
        incomplete = self.model.new_bool_var("")
        for (order_id, _), late in self._late.items():
            if order_id == order.id:
                self.model.add(late >= network.horizon_days * incomplete)
        for product, need in order.needs.items():
            wanted = self._units(need)
            parts: list[cp_model.IntVar] = []
            for lot in network.lots:
                if lot.product_id != product or lot.id in disruption.unusable_lots:
                    continue
                site, days = sites[lot.site_id], 0
                away = order.site_id is not None and lot.site_id != order.site_id
                if away and site.transfer_cost_per_unit is None:
                    continue
                x = self._source(order, product, SourceKind.LOT, lot.id, wanted)
                if away and site.transfer_cost_per_unit is not None:
                    days = site.transfer_days
                    self._spend.append(x * self._price(site.transfer_cost_per_unit.amount))
                self._arrives_in(order, product, SourceKind.LOT, lot.id, days)
                parts.append(x)
            for shipment in network.shipments:
                if product not in shipment.carries or (
                    order.site_id and shipment.site_id and shipment.site_id != order.site_id
                ):
                    continue
                parts.append(self._source(order, product, SourceKind.SHIPMENT, shipment.id, wanted))
                used = self.used[order.id, product, SourceKind.SHIPMENT, shipment.id]
                for i, version in enumerate(self._disruptions):
                    normal, fast = (
                        late_by(order.due_at, arrival(network, version, shipment, expedited=e))
                        for e in (False, True)
                    )
                    late = self._late[order.id, i]
                    if shipment.id in self._fast:
                        saved = (normal - fast) * self._fast[shipment.id]
                        self.model.add(late >= normal * used - saved)
                    else:
                        self.model.add(late >= normal * used)
            for offer in self._offers:
                if offer.product_id == product:
                    x = self._source(order, product, SourceKind.OFFER, offer.supplier_id, wanted)
                    self._spend.append(x * self._price(offer.unit_price.amount))
                    self._arrives_in(
                        order, product, SourceKind.OFFER, offer.supplier_id, offer.lead_time_days
                    )
                    parts.append(x)
            short = self.model.new_int_var(0, wanted, "")
            self.model.add(cp_model.LinearExpr.sum(parts) + short == wanted)
            self.model.add(short <= wanted * incomplete)

    def _source(
        self, order: Order, product: str, kind: SourceKind, source: str, wanted: int
    ) -> cp_model.IntVar:
        key = (order.id, product, kind, source)
        x, used = self.model.new_int_var(0, wanted, ""), self.model.new_bool_var("")
        self.model.add(x <= wanted * used)
        self.model.add(x >= used)
        self._x[key], self.used[key] = x, used
        self._taken[kind, source, product].append(x)
        return x

    def _arrives_in(
        self, order: Order, product: str, kind: SourceKind, source: str, days: int
    ) -> None:
        late = late_by(order.due_at, self._network.now + timedelta(days=days))
        used = self.used[order.id, product, kind, source]
        for i in range(len(self._disruptions)):
            self.model.add(self._late[order.id, i] >= late * used)

    def _respect_capacity(self, disruption: Disruption) -> None:
        network = self._network
        known = {o.id for o in network.orders}
        capacity: dict[tuple[SourceKind, str, str], int] = {}
        for lot in network.lots:
            elsewhere = sum(
                (r.quantity for r in network.reservations
                 if r.lot_id == lot.id and r.order_id not in known),
                Decimal(0),
            )  # fmt: skip
            capacity[SourceKind.LOT, lot.id, lot.product_id] = self._units(lot.quantity - elsewhere)
        for shipment in network.shipments:
            for product, quantity in shipment.carries.items():
                capacity[SourceKind.SHIPMENT, shipment.id, product] = self._units(quantity)
        for key, taken in self._taken.items():
            if key in capacity:
                self.model.add(cp_model.LinearExpr.sum(taken) <= capacity[key])
        for offer in self._offers:
            total = cp_model.LinearExpr.sum(
                self._taken.get((SourceKind.OFFER, offer.supplier_id, offer.product_id), [])
            )
            buy = self.model.new_bool_var("")
            self.model.add(total <= self._units(offer.available) * buy)
            self.model.add(total >= self._units(offer.minimum_order) * buy)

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

    # ------------------------------------------------------------------ scaling

    def _units(self, quantity: Decimal) -> int:
        return int(quantity * self._per_unit)

    def _money(self, amount: Decimal) -> int:
        return int(amount * self._per_money * self._per_unit)

    def _price(self, per_unit: Decimal) -> int:
        """The cost of one *scaled* unit, in the same scale as ``_money``."""
        return int(per_unit * self._per_money)

    def read(self, solver: cp_model.CpSolver) -> tuple[tuple[Flow, ...], frozenset[str]]:
        flows = tuple(
            Flow(*key, Decimal(solver.value(x)) / self._per_unit)
            for key, x in self._x.items()
            if solver.value(x) > 0
        )
        used = {f.source_id for f in flows if f.source is SourceKind.SHIPMENT}
        fast = frozenset(s for s, v in self._fast.items() if solver.value(v) and s in used)
        return flows, fast
