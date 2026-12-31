"""Northwind Industrial (fictional): imports pumps, valves and motors, makes fans, two warehouses.

Dates are relative to the moment it is loaded, so the demo never goes stale. The numbers are
small enough to check a plan by hand:

    PORT-KHI is on the way of SHIP-501 (pumps, day 4), SHIP-502 (valves, day 6) and SHIP-504
    (pumps, day 15). SHIP-503 (valves) takes another port. ORD-101 and ORD-102 need more pumps
    than Karachi has; Lahore has 60 (10 are safety stock); a second supplier sells at least 50.
    ORD-105 waits for the pumps of SHIP-504, which has not left the main supplier yet.
    MO-201 makes 40 fans in Lahore from 80 bearings: 12 are there, SHIP-505 brings 6 boxes of 12 on
    day 4. ORD-106 waits for all 40 fans. A supplier nearby sells bearings by the box.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from tracer.modules.knowledge.application.master_data import EntityRow, RelationRow

SOURCE_SYSTEM = "erp"


def rows(now: datetime) -> tuple[list[EntityRow], list[RelationRow]]:
    def day(days: float) -> str:
        return (now + timedelta(days=days)).isoformat()

    def usd(amount: int) -> dict[str, str]:
        return {"amount": str(amount), "currency": "USD"}

    def each(amount: int) -> dict[str, str]:
        return {"amount": str(amount), "unit": "EACH"}

    def boxes(amount: int) -> dict[str, str]:
        return {"amount": str(amount), "unit": "BOX"}

    entities: list[EntityRow] = []
    relations: list[RelationRow] = []
    type_of: dict[str, str] = {}

    def entity(kind: str, key: str, name: str, *aliases: str, **attributes: Any) -> None:
        type_of[key] = kind
        entities.append(
            EntityRow(type_key=kind, key=key, name=name, attributes=attributes, aliases=aliases)
        )

    def relation(kind: str, source: str, target: str, **attributes: Any) -> None:
        relations.append(
            RelationRow(
                type_key=kind,
                source=(type_of[source], source),
                target=(type_of[target], target),
                attributes=attributes,
            )
        )

    entity("WAREHOUSE", "WH-KHI", "Karachi warehouse", country="PK", city="Karachi",
           transfer_cost_per_unit=usd(4), transfer_days=2)  # fmt: skip
    entity("WAREHOUSE", "WH-LHE", "Lahore warehouse", country="PK", city="Lahore",
           transfer_cost_per_unit=usd(4), transfer_days=2)  # fmt: skip
    entity("PORT", "PORT-KHI", "Port of Karachi", "Karachi port", country="PK")
    entity("PORT", "PORT-QAS", "Port Qasim", "Qasim port", country="PK")
    entity("CARRIER", "CAR-01", "BlueLine Shipping")
    entity("CARRIER", "CAR-02", "Indus Freight")
    entity("SUPPLIER", "SUP-001", "Shenzhen Flow Systems", "Shenzhen Flow", country="CN")
    entity("SUPPLIER", "SUP-002", "Ankara Valve Works", country="TR")
    entity("SUPPLIER", "SUP-003", "Milano Pompe", country="IT")
    entity("PRODUCT", "SKU-P9", "Centrifugal pump P9", unit_of_measure="EACH")
    entity("PRODUCT", "SKU-V2", "Gate valve V2", unit_of_measure="EACH")
    entity("PRODUCT", "SKU-M5", "Electric motor M5", unit_of_measure="EACH")

    offers: Mapping[tuple[str, str], tuple[int, int, int, int]] = {
        ("SUP-001", "SKU-P9"): (80, 30, 500, 100),
        ("SUP-003", "SKU-P9"): (96, 9, 300, 50),
        ("SUP-001", "SKU-V2"): (18, 30, 800, 100),
        ("SUP-002", "SKU-V2"): (22, 12, 400, 40),
        ("SUP-003", "SKU-M5"): (140, 8, 60, 10),
    }
    for (supplier, product), (price, days, available, least) in offers.items():
        relation("SUPPLIES", supplier, product, unit_price=usd(price), lead_time_days=days,
                 available_quantity=each(available), minimum_order=each(least))  # fmt: skip

    shipments = (
        # key, supplier, port, carrier, product, quantity, arrives, status, expedite (cost, days)
        ("SHIP-501", "SUP-001", "PORT-KHI", "CAR-01", "SKU-P9", 120, 4, "in_transit", (1800, 5)),
        ("SHIP-502", "SUP-001", "PORT-KHI", "CAR-01", "SKU-V2", 200, 6, "in_transit", None),
        ("SHIP-503", "SUP-002", "PORT-QAS", "CAR-02", "SKU-V2", 80, 5, "in_transit", None),
        ("SHIP-504", "SUP-001", "PORT-KHI", "CAR-01", "SKU-P9", 100, 15, "planned", None),
    )
    for key, supplier, port, carrier, product, quantity, arrives, status, expedite in shipments:
        extra = (
            {"expedite_cost": usd(expedite[0]), "expedite_days_saved": expedite[1]}
            if expedite
            else {}
        )
        entity("SHIPMENT", key, key, status=status, planned_arrival=day(arrives),
               expected_arrival=day(arrives), **extra)  # fmt: skip
        relation("SENT_BY", key, supplier)
        relation("PASSES_THROUGH", key, port)
        relation("TRANSPORTED_BY", key, carrier)
        relation("DESTINED_FOR", key, "WH-KHI")
        relation("CARRIES", key, product, quantity=each(quantity))

    lots = (
        ("LOT-A1", "SKU-P9", "WH-KHI", 30, 0),
        ("LOT-A2", "SKU-P9", "WH-LHE", 60, 10),
        ("LOT-B1", "SKU-V2", "WH-KHI", 60, 0),
        ("LOT-C1", "SKU-M5", "WH-KHI", 40, 5),
    )
    for key, product, site, quantity, safety in lots:
        entity("INVENTORY_LOT", key, key)
        relation("STORED_AT", key, site)
        relation("LOT_OF", key, product, quantity=each(quantity), safety_stock=each(safety))

    orders = (
        ("ORD-101", "CUS-01", "City General Hospital", 6, 500, {"SKU-P9": 60}),
        ("ORD-102", "CUS-02", "Meridian Water Authority", 9, 250, {"SKU-P9": 40, "SKU-V2": 50}),
        ("ORD-103", "CUS-03", "Delta Refinery", 14, 100, {"SKU-V2": 100}),
        ("ORD-104", "CUS-01", "City General Hospital", 10, 200, {"SKU-M5": 20}),
        ("ORD-105", "CUS-03", "Delta Refinery", 30, 600, {"SKU-P9": 150}),
    )
    for key, customer, name, due, penalty, needs in orders:
        if customer not in type_of:
            entity("CUSTOMER", customer, name, country="PK")
        entity("CUSTOMER_ORDER", key, key, status="open", promised_date=day(due),
               late_penalty_per_day=usd(penalty))  # fmt: skip
        relation("PLACED_BY", key, customer)
        relation("FULFILLED_FROM", key, "WH-KHI")
        for product, quantity in needs.items():
            relation("REQUIRES", key, product, quantity=each(quantity))
    entity("SUPPLIER", "SUP-004", "Izmir Bearings", country="TR")
    entity("SUPPLIER", "SUP-005", "Ravi Trading", country="PK")
    entity("PRODUCT", "SKU-B7", "Bearing B7", unit_of_measure="EACH", box_contains=each(12))
    entity("PRODUCT", "SKU-F3", "Cooling fan F3", unit_of_measure="EACH")
    relation("MADE_FROM", "SKU-F3", "SKU-B7", quantity=each(2))
    relation("MADE_AT", "SKU-F3", "WH-LHE", days=3, cost_per_unit=usd(25),
             available_quantity=each(20))  # fmt: skip
    relation("SUPPLIES", "SUP-005", "SKU-B7", unit_price=usd(168), sold_in=boxes(1),
             lead_time_days=2, available_quantity=boxes(10))  # fmt: skip
    entity("INVENTORY_LOT", "LOT-D1", "LOT-D1")
    relation("STORED_AT", "LOT-D1", "WH-LHE")
    relation("LOT_OF", "LOT-D1", "SKU-B7", quantity=boxes(1))
    entity("SHIPMENT", "SHIP-505", "SHIP-505", status="planned", planned_arrival=day(4),
           expected_arrival=day(4), purchase_value=usd(792), cancellation_fee=usd(100))  # fmt: skip
    relation("SENT_BY", "SHIP-505", "SUP-004")
    relation("DESTINED_FOR", "SHIP-505", "WH-LHE")
    relation("CARRIES", "SHIP-505", "SKU-B7", quantity=boxes(6))
    entity("PRODUCTION_ORDER", "MO-201", "MO-201", status="planned", planned_start=day(5),
           planned_finish=day(8))  # fmt: skip
    relation("MADE_AT", "MO-201", "WH-LHE")
    relation("PRODUCES", "MO-201", "SKU-F3", quantity=each(40))
    relation("REQUIRES", "MO-201", "SKU-B7", quantity=each(80))
    entity("CUSTOMER", "CUS-04", "Punjab Textile Mills", country="PK")
    entity("CUSTOMER_ORDER", "ORD-106", "ORD-106", status="open", promised_date=day(10),
           late_penalty_per_day=usd(400))  # fmt: skip
    relation("PLACED_BY", "ORD-106", "CUS-04")
    relation("FULFILLED_FROM", "ORD-106", "WH-LHE")
    relation("REQUIRES", "ORD-106", "SKU-F3", quantity=each(40))
    entity("ALLOCATION", "ALC-1", "ALC-1", status="reserved")
    relation("ALLOCATES", "ALC-1", "LOT-A1", quantity=each(10))
    relation("FOR_ORDER", "ALC-1", "ORD-102")
    return entities, relations
