"""The catalogue abduction chooses from: possible causes, and what each would make us see.

The numbers are *expert-set starting assumptions*, not measurements. They are kept as odds a
person can read ("a strike notice is about 12 times more likely if the cause is a strike"), they
are versioned, and the evaluation set measures whether the resulting diagnoses are any good.

Adding a cause or a signal is a line of data here. A signal that no cause explains, or a cause
that no signal supports, is refused at import by a test.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

CATALOGUE_VERSION: Final = 1
UNKNOWN: Final = "unknown"


@dataclass(frozen=True, slots=True)
class Cause:
    key: str
    label: str
    prior: Mapping[str, float]  # disruption kind -> relative weight; "" is any other kind


@dataclass(frozen=True, slots=True)
class Signal:
    key: str
    question: str  # what a person would check; shown as the next best question
    keywords: tuple[str, ...]  # the deterministic reader's phrases
    # How much more likely the signal is under each cause than otherwise. Not listed: 1.
    odds: Mapping[str, float]
    # Chance of seeing it when the cause is none of those listed.
    base_rate: float = 0.05
    structural: bool = False  # read from the graph, not from text


CAUSES: Final = (
    Cause("port_congestion", "Congestion at the port", {"port_congestion": 6, "": 1}),
    Cause(
        "severe_weather",
        "Severe weather on the route",
        {"shipment_delay": 1.5, "port_congestion": 1.5, "": 1},
    ),
    Cause("customs_hold", "Held by customs", {"shipment_delay": 2, "port_congestion": 1, "": 0.5}),
    Cause("labour_dispute", "Strike or labour dispute", {"port_congestion": 1.5, "": 1}),
    Cause(
        "carrier_failure",
        "The carrier failed (capacity, breakdown)",
        {"shipment_delay": 2.5, "capacity_shortage": 2, "": 0.5},
    ),
    Cause(
        "supplier_production",
        "Production problem at the supplier",
        {"supplier_failure": 4, "capacity_shortage": 3, "": 0.7},
    ),
    Cause("supplier_insolvency", "The supplier is insolvent", {"supplier_failure": 1.5, "": 0.1}),
    Cause("quality_defect", "Goods failed a quality check", {"quality_issue": 8, "": 0.2}),
)

SIGNALS: Final = (
    Signal(
        "congestion_reported",
        "Does the port or carrier report congestion or a vessel queue?",
        ("congestion", "backlog", "vessel queue", "berth", "waiting to dock", "yard is full"),
        {"port_congestion": 12, "labour_dispute": 3, "severe_weather": 2},
    ),
    Signal(
        "weather_reported",
        "Was there severe weather on the route or at the port?",
        ("storm", "typhoon", "cyclone", "hurricane", "flood", "monsoon", "heavy snow", "fog"),
        {"severe_weather": 14, "port_congestion": 1.5},
    ),
    Signal(
        "customs_mentioned",
        "Is the shipment held for customs or missing documents?",
        ("customs", "clearance", "inspection hold", "missing certificate", "import licence"),
        {"customs_hold": 14},
    ),
    Signal(
        "strike_mentioned",
        "Is there a strike, walkout or union action?",
        ("strike", "walkout", "industrial action", "union", "work stoppage"),
        {"labour_dispute": 16, "port_congestion": 1.5},
    ),
    Signal(
        "carrier_problem",
        "Did the carrier roll, cancel or break down?",
        ("rolled", "blank sailing", "vessel breakdown", "engine", "truck broke", "no capacity",
         "cancelled sailing", "driver shortage"),
        {"carrier_failure": 12},
    ),
    Signal(
        "production_problem",
        "Has the supplier stopped or slowed production?",
        ("production", "machine failure", "raw material", "factory", "plant shutdown", "fire"),
        {"supplier_production": 10, "supplier_insolvency": 2},
    ),
    Signal(
        "insolvency_mentioned",
        "Is the supplier insolvent or not paying its own suppliers?",
        ("insolvency", "insolvent", "bankruptcy", "administration", "receivership",
         "ceased trading"),
        {"supplier_insolvency": 25},
        base_rate=0.01,
    ),
    Signal(
        "defect_reported",
        "Did a quality check fail?",
        ("defect", "contamination", "failed inspection", "out of specification", "recall",
         "quality hold"),
        {"quality_defect": 16},
        base_rate=0.03,
    ),
    Signal(
        "late_share_port",
        "Are the late shipments the ones that pass the same port?",
        (),
        {"port_congestion": 5, "labour_dispute": 4, "severe_weather": 3, "customs_hold": 2},
        base_rate=0.1,
        structural=True,
    ),
    Signal(
        "late_share_carrier",
        "Are the late shipments the ones moved by the same carrier?",
        (),
        {"carrier_failure": 6},
        base_rate=0.1,
        structural=True,
    ),
    Signal(
        "late_share_supplier",
        "Are the late shipments the ones sent by the same supplier?",
        (),
        {"supplier_production": 5, "supplier_insolvency": 5, "quality_defect": 2},
        base_rate=0.1,
        structural=True,
    ),
)  # fmt: skip
