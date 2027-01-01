"""One worked example for people who have no data here yet: an invented company, one late delivery.

Nothing about the answers is prepared. The same planner, checker and views as for a real case work
on a small network that is made in memory, so what a visitor changes really changes the plan. It
belongs to no company and touches no database. There are few possible questions, and the answers of
a day are kept: asking all of them over and over costs one calculation each.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any, Final
from uuid import NAMESPACE_URL, uuid5

from tracer.modules.governance.domain.policy import Policy
from tracer.modules.orchestration.application.actions import actions_for
from tracer.modules.orchestration.application.assembly import Situation
from tracer.modules.orchestration.application.views import (
    impact_view,
    limits_view,
    option_view,
    scenarios_of,
)
from tracer.modules.reasoning.domain.network import (
    Disruption,
    InboundShipment,
    Lot,
    Network,
    Offer,
    Order,
    Site,
    SourceKind,
)
from tracer.modules.reasoning.domain.recovery import (
    Limits,
    RecoveryPlanner,
    do_nothing,
    find_options,
)
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import DisruptionKind
from tracer.shared.clock import Clock
from tracer.shared.identifiers import EvidenceId, TenantId
from tracer.shared.money import Money

CURRENCY: Final = "EUR"


def _id(name: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"tracer/example/{name}"))


BEARING, HAMBURG, BREMEN = _id("bearing"), _id("hamburg"), _id("bremen")
DELIVERY, NEAR, FAR, SUPPLIER = _id("PO-1048"), _id("near"), _id("far"), _id("delta")
HOSPITAL, PUMPS, WORKS = _id("SO-311"), _id("SO-314"), _id("SO-320")


@dataclass(frozen=True, slots=True)
class Question:
    """What a visitor can change."""

    delay_days: int = 7
    in_stock: int = 60
    max_spend: int | None = None
    transfers: bool = True
    other_supplier: bool = True


class WorkedExample:
    def __init__(self, planner: RecoveryPlanner, clock: Clock) -> None:
        self._planner = planner
        self._clock = clock
        self._answers: Callable[[Question, datetime], dict[str, Any]] = lru_cache(maxsize=512)(
            self._answer
        )

    def answer(self, question: Question) -> dict[str, Any]:
        """An analysis as the web app shows it for a case, and the email it began with."""
        today = self._clock.now().replace(hour=6, minute=0, second=0, microsecond=0)
        return self._answers(question, today)

    def _answer(self, question: Question, now: datetime) -> dict[str, Any]:
        situation = _situation(question, now)
        limits = Limits(
            max_spend=None if question.max_spend is None else _eur(question.max_spend),
        )
        scenarios = scenarios_of(situation)
        network, disruption = situation.network, situation.disruption
        options = find_options(self._planner, network, disruption, scenarios, limits)
        baseline = do_nothing(network, disruption, scenarios)
        seen = impact_view(situation, baseline)
        seen["situation"]["named"] = [{"id": DELIVERY, "type": "SHIPMENT", "label": "PO-1048"}]
        return {
            "email": email(question, now),
            "situation": seen["situation"],
            "impact": seen["impact"],
            "options": {
                "computed_at": now.isoformat(),
                "because": None,
                "limits": limits_view(limits),
                "items": [
                    option_view(
                        o, actions_for(o, situation), situation, baseline, recommended=i == 0
                    )
                    for i, o in enumerate(options)
                ],
            },
        }


def email(question: Question, now: datetime) -> str:
    return (
        "Hello,\n\nwe had a problem with a machine. Your 400 ball bearings, order PO-1048, will "
        f"arrive {question.delay_days} days later than planned.\n\nSorry for the trouble\nAiko"
    )


def _eur(amount: int | str) -> Money:
    return Money.of(amount, CURRENCY)


def _situation(question: Question, now: datetime) -> Situation:
    def day(days: int) -> datetime:
        return now + timedelta(days=days)

    def order(
        key: str, label: str, customer: str, site: str, due: int, need: int, late: int
    ) -> Order:
        return Order(
            id=key, label=label, customer=customer, site_id=site, due_at=day(due),
            needs={BEARING: Decimal(need)}, penalty_per_day=_eur(late),
        )  # fmt: skip

    network = Network(
        now=now,
        currency=CURRENCY,
        products={BEARING: "ball bearing 6204"},
        units={BEARING: "EACH"},
        sites=(
            Site(id=HAMBURG, label="Hamburg"),
            Site(
                id=BREMEN, label="Bremen", transfer_days=1,
                transfer_cost_per_unit=_eur(2) if question.transfers else None,
            ),
        ),
        lots=(
            Lot(id=NEAR, label="stock in Hamburg", product_id=BEARING, site_id=HAMBURG,
                quantity=Decimal(question.in_stock)),
            Lot(id=FAR, label="stock in Bremen", product_id=BEARING, site_id=BREMEN,
                quantity=Decimal(150)),
        ),
        shipments=(
            InboundShipment(
                id=DELIVERY, label="PO-1048", site_id=HAMBURG, arrives_at=day(3),
                carries={BEARING: Decimal(400)}, expedite_cost=_eur(900), expedite_days_saved=4,
            ),
        ),
        orders=(
            order(HOSPITAL, "SO-311", "City Hospital", HAMBURG, 4, 120, 400),
            order(PUMPS, "SO-314", "Lakeside Pumps", HAMBURG, 6, 160, 150),
            order(WORKS, "SO-320", "Harbour Works", BREMEN, 9, 110, 200),
        ),
        offers=(
            Offer(supplier_id=SUPPLIER, label="Delta Bearings", product_id=BEARING,
                  unit_price=_eur(6), lead_time_days=4, available=Decimal(200),
                  minimum_order=Decimal(50)),
        ) if question.other_supplier else (),
    )  # fmt: skip
    disruption = Disruption({DELIVERY: question.delay_days})
    case = DisruptionCase.detect(
        tenant_id=TenantId.parse(_id("company")),
        kind=DisruptionKind.SHIPMENT_DELAY,
        summary=f"PO-1048 is {question.delay_days} days late",
        evidence_ids=[EvidenceId.parse(_id("email"))],
        clock=_Stopped(now),
    )
    return Situation(
        case=case,
        policy=Policy(currency=CURRENCY),
        policy_version=0,
        network=network,
        disruption=disruption,
        capacity={(SourceKind.SHIPMENT, DELIVERY, BEARING): Decimal(400)},
        lasts_until=day(3 + question.delay_days),
        broken=frozenset(),
        keys={i: i for i in (BEARING, HAMBURG, BREMEN, DELIVERY, NEAR, FAR, SUPPLIER, HOSPITAL,
                             PUMPS, WORKS)},
        named=(),
        all_found=True,
        parties={},
        late={DELIVERY: True},
        assumptions=(),
        gaps=(),
        data_as_of=None,
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class _Stopped:
    at: datetime

    def now(self) -> datetime:
        return self.at
