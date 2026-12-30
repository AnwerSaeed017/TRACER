"""Counterfactuals: the same world, one thing different.

Pearl's three steps on the network model:
    1. abduction   keep everything that was observed (stock, orders, the actual delay)
    2. action      change exactly one thing (remove one delay, choose another plan)
    3. prediction  derive the consequences again with the same rules (``net`` / ``evaluate``)

``attribute`` answers "would this order have been late anyway?" (the but-for test): a dependency
path from a disruption to an order shows it *could* be affected, never that it was.
Two parts can each be sufficient to make an order late (both of its components are delayed): then
removing either one alone changes nothing. Such orders are reported as *jointly* caused instead
of blaming nobody.
"""

from dataclasses import dataclass

from tracer.modules.reasoning.domain.deduction import Outcome, evaluate, net
from tracer.modules.reasoning.domain.network import NO_DISRUPTION, Disruption, Network


@dataclass(frozen=True, slots=True, kw_only=True)
class Attribution:
    order_id: str
    late_days: int  # as things are
    late_days_without: int  # had there been no disruption
    causes: tuple[str, ...]  # shipments whose delay alone makes a difference

    @property
    def caused_by_disruption(self) -> bool:
        return self.late_days > self.late_days_without

    @property
    def joint(self) -> bool:
        """Caused by the disruption as a whole, but by no single delay on its own."""
        return self.caused_by_disruption and not self.causes


def attribute(network: Network, disruption: Disruption) -> tuple[Attribution, ...]:
    """For every order that will be late: is it because of this disruption, and which part?"""
    actual = evaluate(network, disruption, net(network, disruption))
    without = _late(evaluate(network, NO_DISRUPTION, net(network, NO_DISRUPTION)))
    one_removed = {}
    for shipment in disruption.delay_days:
        less = Disruption(
            {s: d for s, d in disruption.delay_days.items() if s != shipment},
            disruption.unusable_lots,
            disruption.unavailable_suppliers,
        )
        one_removed[shipment] = _late(evaluate(network, less, net(network, less)))
    return tuple(
        Attribution(
            order_id=order.order_id,
            late_days=order.late_days,
            late_days_without=without[order.order_id],
            causes=tuple(
                s for s, late in one_removed.items() if late[order.order_id] < order.late_days
            ),
        )
        for order in actual.late_orders
    )


def _late(outcome: Outcome) -> dict[str, int]:
    return {o.order_id: o.late_days for o in outcome.orders}
