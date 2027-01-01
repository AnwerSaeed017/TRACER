"""From a verified option to what must be done in the ERP and WMS, in business keys.

An option says where each order's goods come from. Actions are only the *differences* to what
these systems already have: stock already reserved for an order is not reserved again, stock
taken from another order is released first, and an order that keeps what it would get anyway is
left alone unless the plan takes goods from the same lot.

Goods go to an order or to a production order; the payload says which with ``order`` or
``production``. A new production takes its components from the stock where it is made, so only what
has to be brought there or bought for it is an action of its own.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final
from uuid import UUID

from tracer.modules.decisioning.application.supply_holds import Hold
from tracer.modules.decisioning.domain.values import ActionKind, PlannedAction
from tracer.modules.execution.application.plan_executor import ActionRequest
from tracer.modules.execution.domain.values import TargetSystem
from tracer.modules.orchestration.application.assembly import Situation
from tracer.modules.reasoning.domain.deduction import net
from tracer.modules.reasoning.domain.network import Network, Production, SourceKind
from tracer.modules.reasoning.domain.recovery import Option, Strategy
from tracer.shared.identifiers import ProductId
from tracer.shared.quantity import EACH, Quantity, UnitOfMeasure, unit_of_measure

ZERO: Final = Decimal(0)


@dataclass(frozen=True, slots=True)
class Operation:
    kind: ActionKind
    target: TargetSystem
    reversible: bool


OPERATIONS: Final[Mapping[str, Operation]] = {
    "release_stock": Operation(ActionKind.REALLOCATE_INVENTORY, TargetSystem.WMS, True),
    "reserve_stock": Operation(ActionKind.REALLOCATE_INVENTORY, TargetSystem.WMS, True),
    "transfer_stock": Operation(ActionKind.REALLOCATE_INVENTORY, TargetSystem.WMS, True),
    "allocate_inbound": Operation(ActionKind.REALLOCATE_INVENTORY, TargetSystem.ERP, True),
    "release_inbound": Operation(ActionKind.REALLOCATE_INVENTORY, TargetSystem.ERP, True),
    "expedite_shipment": Operation(ActionKind.EXPEDITE_SHIPMENT, TargetSystem.ERP, False),
    "create_purchase_order": Operation(ActionKind.SWITCH_SUPPLIER, TargetSystem.ERP, False),
    "create_production_order": Operation(ActionKind.PRODUCE, TargetSystem.ERP, False),
    "reschedule_production": Operation(ActionKind.RESCHEDULE_PRODUCTION, TargetSystem.ERP, True),
    "cancel_purchase": Operation(ActionKind.CANCEL_PURCHASE, TargetSystem.ERP, False),
    "notify_customer": Operation(ActionKind.NOTIFY_CUSTOMER, TargetSystem.ERP, False),
}


def actions_for(option: Option, situation: Situation) -> tuple[PlannedAction, ...]:
    network, keys = situation.network, situation.keys
    lots = {lot.id: lot for lot in network.lots}
    sites = {s.id: s for s in network.sites}
    orders = network.consumers
    new = {p.id: p for p in network.productions if not p.planned}
    offers = {(o.supplier_id, o.product_id): o for o in network.offers}
    labels = {s.id: s.label for s in network.shipments}
    labels |= {lot.id: lot.label for lot in network.lots}
    labels |= {o.supplier_id: o.label for o in network.offers}
    labels |= {p.id: p.label for p in network.productions}
    starts = {p.id: p.starts_at for p in network.productions}
    found: list[PlannedAction] = []

    def to(consumer: str) -> dict[str, str]:
        kind = "production" if isinstance(orders[consumer], Production) else "order"
        return {} if consumer in new else {kind: keys[consumer]}

    def goods(operation: str, text: str, product: str, amount: Decimal, **where: str) -> None:
        unit = unit_of_measure(network.units.get(product, EACH.code))
        found.append(
            PlannedAction(
                OPERATIONS[operation].kind,
                text.replace("{q}", quantity_text(amount, unit, network.products[product])),
                ProductId(UUID(product)),
                Quantity(amount, unit),
                (("operation", operation), ("product", keys[product]), *where.items()),
            )
        )

    if option.strategy is not Strategy.DO_NOTHING:
        reserved: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for r in network.reservations:
            if r.order_id in orders:
                reserved[r.lot_id, r.order_id] += r.quantity
        wanted: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        bought: dict[tuple[str, str, str | None], Decimal] = defaultdict(Decimal)
        made: dict[str, Decimal] = defaultdict(Decimal)
        default = {(f.order_id, f.product_id, f.source_id): f.quantity
                   for f in net(network, situation.disruption)}  # fmt: skip
        inbound = []
        contested = {
            f.source_id for f in option.flows
            if f.quantity > default.get((f.order_id, f.product_id, f.source_id), ZERO)
        }  # fmt: skip
        for flow in option.flows:
            if flow.source is SourceKind.LOT:
                wanted[flow.source_id, flow.order_id] += flow.quantity
            elif flow.source is SourceKind.OFFER:
                site = orders[flow.order_id].site_id
                bought[flow.source_id, flow.product_id, site] += flow.quantity
            elif flow.source is SourceKind.PRODUCTION and flow.source_id in new:
                made[flow.source_id] += flow.quantity
            elif default.get((flow.order_id, flow.product_id, flow.source_id)) != flow.quantity:
                inbound.append(flow)

        for (lot_id, order_id), before in sorted(reserved.items()):
            if (less := before - wanted[lot_id, order_id]) > ZERO:
                order = orders[order_id]
                goods(
                    "release_stock", f"Release {{q}} in {labels[lot_id]} from {order.label}",
                    lots[lot_id].product_id, less, lot=keys[lot_id], **to(order_id),
                )  # fmt: skip
        # What an earlier plan arranged and the import may not show yet, unless it is still used.
        now_from = {(f.order_id, f.product_id, f.source_id): f.quantity for f in option.flows}
        for hold in sorted(situation.broken, key=lambda h: (h.order_id, h.source)):
            use = (hold.order_id, hold.product_id, hold.source_id)
            less = hold.quantity - now_from.get(use, ZERO)
            if less <= ZERO or hold.order_id not in orders or hold.source_id not in keys:
                continue
            order, held_in = orders[hold.order_id], labels[hold.source_id]
            if hold.kind in (SourceKind.SHIPMENT, SourceKind.PRODUCTION):
                where = {hold.kind.replace("production", "from_production"): keys[hold.source_id]}
                goods(
                    "release_inbound", f"Release {{q}} arriving with {held_in} from {order.label}",
                    hold.product_id, less, **where, **to(hold.order_id),
                )  # fmt: skip
            elif hold.kind == SourceKind.LOT and (hold.source_id, hold.order_id) not in reserved:
                goods(
                    "release_stock", f"Release {{q}} in {held_in} from {order.label}",
                    hold.product_id, less, lot=keys[hold.source_id], **to(hold.order_id),
                )  # fmt: skip
        for (lot_id, order_id), total in sorted(wanted.items()):
            lot, order = lots[lot_id], orders[order_id]
            as_usual = default.get((order_id, lot.product_id, lot_id)) == total
            if (more := total - reserved[lot_id, order_id]) <= ZERO or (
                as_usual and lot_id not in contested
            ):
                continue
            if order.site_id is None or order.site_id == lot.site_id:
                if order_id in new:
                    continue  # its production order takes them
                goods(
                    "reserve_stock", f"Reserve {{q}} in {lot.label} for {order.label}",
                    lot.product_id, more, lot=keys[lot_id], **to(order_id),
                )  # fmt: skip
            else:
                source, target = sites[lot.site_id], sites[order.site_id]
                goods(
                    "transfer_stock",
                    f"Transfer {{q}} from {source.label} to {target.label} for {order.label}",
                    lot.product_id, more, lot=keys[lot_id], **to(order_id),
                    from_site=keys[source.id], to_site=keys[target.id],
                )  # fmt: skip
        for flow in inbound:
            order, made_here = orders[flow.order_id], flow.source is SourceKind.PRODUCTION
            comes = "made by" if made_here else "arriving with"
            where = {"from_production" if made_here else "shipment": keys[flow.source_id]}
            goods(
                "allocate_inbound",
                f"Allocate {{q}} {comes} {labels[flow.source_id]} to {order.label}",
                flow.product_id, flow.quantity, **where, **to(flow.order_id),
            )  # fmt: skip
        for (supplier, product, site), wanted_there in sorted(bought.items(), key=str):
            size = offers[supplier, product].order_size(wanted_there)
            rest = f" ({number_text(size - wanted_there)} of it for stock)"
            goods(
                "create_purchase_order",
                f"Buy {{q}} from {labels[supplier]}"
                + (f" for {sites[site].label}" if site else "")
                + (rest if size > wanted_there else ""),
                product, size, supplier=keys[supplier], **({"to_site": keys[site]} if site else {}),
            )  # fmt: skip
        found += [
            PlannedAction(
                ActionKind.RESCHEDULE_PRODUCTION,
                f"Start {labels[m.production_id]} on {m.starts_at:%d %b %Y} instead of "
                f"{starts[m.production_id]:%d %b %Y}: something urgent needs its machine first",
                parameters=(
                    ("operation", "reschedule_production"),
                    ("production", keys[m.production_id]),
                    ("starts_at", m.starts_at.isoformat()),
                ),
            )
            for m in sorted(option.moves)
        ]
        for production, total in sorted(made.items()):
            p = new[production]
            goods(
                "create_production_order",
                "Make {q}" + (f" in {sites[p.site_id].label}" if p.site_id else ""),
                p.product_id, total, **({"to_site": keys[p.site_id]} if p.site_id else {}),
            )  # fmt: skip
        whole = _cancelled_as_a_whole(option, situation)
        found += [
            PlannedAction(
                OPERATIONS[operation].kind,
                f"{verb} {labels[s]}",
                parameters=(("operation", operation), ("shipment", keys[s])),
            )
            for operation, verb, which in (
                ("expedite_shipment", "Expedite", option.expedited),
                ("cancel_purchase", "Cancel the purchase that comes with", whole),
            )
            for s in sorted(which)
        ]
        for cut in sorted(option.cancelled):
            if cut.shipment_id not in whole:
                goods(
                    "cancel_purchase",
                    f"Cancel {{q}} of the purchase that comes with {labels[cut.shipment_id]}",
                    cut.product_id, cut.quantity, shipment=keys[cut.shipment_id],
                )  # fmt: skip
    for late in option.likely.late_orders:
        when = f"{late.complete_at:%d %b %Y}" if late.complete_at else "not known yet"
        found.append(
            PlannedAction(
                ActionKind.NOTIFY_CUSTOMER,
                f"Tell {late.customer} that {late.label} will be late; new date: {when}",
                parameters=(
                    ("operation", "notify_customer"),
                    ("order", keys[late.order_id]),
                    ("new_date", late.complete_at.date().isoformat() if late.complete_at else ""),
                ),
            )
        )
    return tuple(found)


def request_for(index: int, action: PlannedAction) -> ActionRequest:
    """The connector call for one approved action: nothing in it that was not approved."""
    payload = dict(action.parameters)
    name = payload.pop("operation")
    operation = OPERATIONS[name]
    if action.quantity is not None:
        payload["quantity"] = f"{action.quantity.amount.normalize():f}"
        payload["unit"] = action.quantity.unit.code
    return ActionRequest(
        index=index,
        target=operation.target,
        operation=name,
        payload=payload,
        reversible=operation.reversible,
    )


def holds_for(option: Option, network: Network) -> list[Hold]:
    holds = [
        Hold(f.source.value, f.source_id, f.product_id, f.order_id, f.quantity)
        for f in option.flows
    ]
    # Nobody else may count on what is going to be cancelled.
    holds += [
        Hold(SourceKind.SHIPMENT.value, c.shipment_id, c.product_id, c.shipment_id, c.quantity)
        for c in sorted(option.cancelled)
    ]
    # Nor may another plan move what this one moved: also the part of it that is for nobody.
    given: dict[str, Decimal] = defaultdict(Decimal)
    for f in option.flows:
        if f.source is SourceKind.PRODUCTION:
            given[f.source_id] += f.quantity
    later = {m.production_id for m in option.moves}
    holds += [
        Hold(SourceKind.PRODUCTION.value, p.id, p.product_id, p.id, rest)
        for p in network.productions
        if p.id in later and (rest := p.quantity - given[p.id]) > ZERO
    ]
    return holds


def _cancelled_as_a_whole(option: Option, situation: Situation) -> set[str]:
    """Purchases of which nothing is left, also nothing another plan counts on."""
    cut = {(c.shipment_id, c.product_id): c.quantity for c in option.cancelled}
    whole = {shipment for shipment, _ in cut}
    for (kind, source, product), quantity in situation.capacity.items():
        if kind == SourceKind.SHIPMENT and quantity and cut.get((source, product)) != quantity:
            whole.discard(source)
    return whole


def number_text(amount: Decimal) -> str:
    return f"{amount.normalize():f}"


def quantity_text(amount: Decimal, unit: UnitOfMeasure, product: str) -> str:
    """40 x Pump P9, 2.5 KG of Steel sheet"""
    return f"{number_text(amount)} {'x' if unit is EACH else f'{unit} of'} {product}"
