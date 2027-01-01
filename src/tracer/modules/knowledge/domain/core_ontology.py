"""TRACER core ontology: the vocabulary every tenant shares.

Ontology as code: reviewed like code, published by ``tracer ontology publish-core`` (a no-op
when unchanged). A change here becomes the next core version and must pass the compatibility
check: add and deprecate, never remove or redefine.

Shape of the supply chain it describes:

    SUPPLIER --SUPPLIES--> PRODUCT <--REQUIRES-- CUSTOMER_ORDER --PLACED_BY--> CUSTOMER
       ^                      ^                        ^
    SENT_BY                CARRIES                FOR_ORDER
       |                      |                        |
    SHIPMENT ----------------+                    ALLOCATION --ALLOCATES--> INVENTORY_LOT
       |--TRANSPORTED_BY--> CARRIER
       |--PASSES_THROUGH--> PORT              INVENTORY_LOT --LOT_OF--> PRODUCT
       '--DESTINED_FOR---> FACILITY           INVENTORY_LOT --STORED_AT--> WAREHOUSE
    FACILITY (abstract: WAREHOUSE | FACTORY) --PART_OF--> FACILITY   (business hierarchy)
    DISRUPTION --AFFECTS--> SUPPLIER | SHIPMENT | PRODUCT | PORT | CARRIER | FACILITY

What is made here:

    PRODUCTION_ORDER --REQUIRES--> PRODUCT (component)     planned already, like an order
          |--PRODUCES--> PRODUCT (what comes out)          and like a shipment
          '--MADE_AT---> WAREHOUSE <--MADE_AT-- PRODUCT    what could be made there, how fast,
    PRODUCT --MADE_FROM--> PRODUCT (component)             and out of what (the recipe)

``ALLOCATION`` is a reified n-ary fact (order + lot + quantity) instead of a hyperedge.
``FACILITY`` is abstract: only its subtypes have instances.

Version 2 (compatible: additions only) adds ``DISRUPTION`` / ``AFFECTS``, ``FULFILLED_FROM`` and
the optional attributes planning needs: what lateness costs, what an expedite or a transfer
costs and saves, and what a supplier can still deliver.

Version 3 (additions only) adds production, what a box or a pallet of a product contains, the
packs a supplier sells in, what cancelling a purchase costs, and quantities in any unit.
"""

from decimal import Decimal
from typing import Any, Final

from tracer.modules.knowledge.domain.attributes import AttributeDefinition, AttributeType
from tracer.modules.knowledge.domain.ontology import (
    CORE_PACKAGE_KEY,
    EntityTypeDefinition,
    PackageContent,
    PackageScope,
    RelationTypeDefinition,
)


def _a(name: str, kind: AttributeType, **options: Any) -> AttributeDefinition:
    return AttributeDefinition(name=name, type=kind, **options)


_AMOUNTRY = _a("country", AttributeType.STRING, max_length=2, description="ISO 3166-1 alpha-2")
_ZERO = Decimal(0)

_TYPES: Final = (
    EntityTypeDefinition(
        "SUPPLIER",
        "Supplier",
        "An organisation the tenant buys from.",
        attributes=(
            _AMOUNTRY,
            _a("risk_score", AttributeType.DECIMAL, minimum=_ZERO, maximum=Decimal(1)),
        ),
    ),
    EntityTypeDefinition(
        "PRODUCT",
        "Product",
        "Something bought, stored or sold (a SKU).",
        attributes=(
            _a("unit_of_measure", AttributeType.STRING, max_length=16),
            # How much is in a package is a fact about the product, not about packages.
            _a("box_contains", AttributeType.QUANTITY, minimum=_ZERO, exclusive_minimum=True),
            _a("pallet_contains", AttributeType.QUANTITY, minimum=_ZERO, exclusive_minimum=True),
        ),
    ),
    EntityTypeDefinition("CARRIER", "Carrier", "A company that transports goods."),
    EntityTypeDefinition(
        "CUSTOMER", "Customer", "An organisation the tenant sells to.", attributes=(_AMOUNTRY,)
    ),
    EntityTypeDefinition(
        "FACILITY",
        "Facility",
        "A physical site. Abstract: use a subtype.",
        abstract=True,
        attributes=(_AMOUNTRY, _a("city", AttributeType.STRING, max_length=100)),
    ),
    EntityTypeDefinition(
        "WAREHOUSE",
        "Warehouse",
        "A site where inventory is stored.",
        parent="FACILITY",
        attributes=(
            _a(
                "storage_condition",
                AttributeType.ENUM,
                values=("ambient", "chilled", "frozen", "hazardous"),
            ),
            _a("transfer_cost_per_unit", AttributeType.MONEY, minimum=_ZERO),
            _a("transfer_days", AttributeType.INTEGER, minimum=_ZERO),
        ),
    ),
    EntityTypeDefinition(
        "FACTORY", "Factory", "A site where goods are produced.", parent="FACILITY"
    ),
    EntityTypeDefinition("PORT", "Port", "A sea, air or inland port.", attributes=(_AMOUNTRY,)),
    EntityTypeDefinition(
        "SHIPMENT",
        "Shipment",
        "Goods in transit.",
        attributes=(
            _a(
                "status",
                AttributeType.ENUM,
                values=("planned", "in_transit", "delayed", "delivered", "cancelled"),
            ),
            _a("expected_arrival", AttributeType.DATETIME),
            _a("planned_arrival", AttributeType.DATETIME, description="before any disruption"),
            _a("expedite_cost", AttributeType.MONEY, minimum=_ZERO),
            _a("expedite_days_saved", AttributeType.INTEGER, minimum=_ZERO),
            _a(
                "purchase_value",
                AttributeType.MONEY,
                minimum=_ZERO,
                description="what its goods cost, not to be paid if it is cancelled",
            ),
            _a(
                "cancellation_fee",
                AttributeType.MONEY,
                minimum=_ZERO,
                description="only while the purchase can still be cancelled",
            ),
        ),
    ),
    EntityTypeDefinition(
        "CUSTOMER_ORDER",
        "Customer order",
        "Demand from a customer.",
        attributes=(
            _a("status", AttributeType.ENUM, values=("open", "allocated", "shipped", "cancelled")),
            _a("promised_date", AttributeType.DATETIME),
            _a("late_penalty_per_day", AttributeType.MONEY, minimum=_ZERO),
            _a("delivered_at", AttributeType.DATETIME),  # what a plan's promise is compared with
        ),
    ),
    EntityTypeDefinition(
        "PRODUCTION_ORDER",
        "Production order",
        "A quantity of a product that is going to be made here.",
        attributes=(
            _a("status", AttributeType.ENUM, values=("planned", "started", "done", "cancelled")),
            _a("planned_start", AttributeType.DATETIME),
            _a("planned_finish", AttributeType.DATETIME),
        ),
    ),
    EntityTypeDefinition(
        "WORK_CENTER",
        "Work center",
        "A machine or a line, with the people who work there.",
        attributes=(
            _a(
                "parallel",
                AttributeType.INTEGER,
                minimum=Decimal(1),
                description="productions it works on at the same time; without it: one",
            ),
        ),
    ),
    EntityTypeDefinition(
        "INVENTORY_LOT", "Inventory lot", "A quantity of one product held together."
    ),
    EntityTypeDefinition(
        "ALLOCATION",
        "Allocation",
        "Inventory reserved for an order (a reified relationship: order + lot + quantity).",
        attributes=(_a("status", AttributeType.ENUM, values=("reserved", "picked", "released")),),
    ),
    EntityTypeDefinition(
        "DISRUPTION",
        "Disruption",
        "An operational incident (one disruption case).",
        attributes=(_a("kind", AttributeType.STRING, max_length=40),),
    ),
)

# A quantity carried, required or allocated is strictly positive.
_AMOUNT = _a(
    "quantity",
    AttributeType.QUANTITY,
    required=True,
    minimum=_ZERO,
    exclusive_minimum=True,
)


def _optional_amount(name: str, **options: Any) -> AttributeDefinition:
    return _a(name, AttributeType.QUANTITY, minimum=_ZERO, **options)


_RELATIONS: Final = (
    RelationTypeDefinition(
        "SUPPLIES",
        "supplies",
        frozenset({"SUPPLIER"}),
        frozenset({"PRODUCT"}),
        attributes=(
            _a("lead_time_days", AttributeType.INTEGER, minimum=_ZERO),
            _a("unit_price", AttributeType.MONEY),
            _optional_amount("available_quantity"),
            _optional_amount("minimum_order"),
            _optional_amount(
                "sold_in",
                exclusive_minimum=True,
                description="only in multiples of this; unit_price is for one",
            ),
        ),
    ),
    RelationTypeDefinition("SENT_BY", "sent by", frozenset({"SHIPMENT"}), frozenset({"SUPPLIER"})),
    RelationTypeDefinition(
        "CARRIES",
        "carries",
        frozenset({"SHIPMENT"}),
        frozenset({"PRODUCT"}),
        attributes=(
            _AMOUNT,
            _a(
                "value",
                AttributeType.MONEY,
                minimum=_ZERO,
                description="what these goods cost; known for all: part of it can be cancelled",
            ),
            _optional_amount(
                "sold_in",
                exclusive_minimum=True,
                description="cancelled only in multiples of this; without it: of the unit stated",
            ),
        ),
    ),
    RelationTypeDefinition(
        "TRANSPORTED_BY", "transported by", frozenset({"SHIPMENT"}), frozenset({"CARRIER"})
    ),
    RelationTypeDefinition(
        "PASSES_THROUGH", "passes through", frozenset({"SHIPMENT"}), frozenset({"PORT"})
    ),
    RelationTypeDefinition(
        "DESTINED_FOR", "destined for", frozenset({"SHIPMENT"}), frozenset({"FACILITY"})
    ),
    RelationTypeDefinition(
        "PLACED_BY", "placed by", frozenset({"CUSTOMER_ORDER"}), frozenset({"CUSTOMER"})
    ),
    RelationTypeDefinition(
        "REQUIRES",
        "requires",
        frozenset({"CUSTOMER_ORDER", "PRODUCTION_ORDER"}),
        frozenset({"PRODUCT"}),
        attributes=(_AMOUNT, _a("need_by", AttributeType.DATETIME)),
    ),
    RelationTypeDefinition(
        "LOT_OF",
        "lot of",
        frozenset({"INVENTORY_LOT"}),
        frozenset({"PRODUCT"}),
        # Zero is a fact worth knowing: refused, yesterday's stock would stay.
        attributes=(
            _optional_amount("quantity", required=True),
            _optional_amount("safety_stock"),
        ),
    ),
    RelationTypeDefinition(
        "STORED_AT", "stored at", frozenset({"INVENTORY_LOT"}), frozenset({"WAREHOUSE"})
    ),
    RelationTypeDefinition(
        "ALLOCATES",
        "allocates",
        frozenset({"ALLOCATION"}),
        frozenset({"INVENTORY_LOT"}),
        attributes=(_AMOUNT,),
    ),
    RelationTypeDefinition(
        "FOR_ORDER",
        "for order",
        frozenset({"ALLOCATION"}),
        frozenset({"CUSTOMER_ORDER", "PRODUCTION_ORDER"}),
    ),
    RelationTypeDefinition(
        "PART_OF",
        "part of",
        frozenset({"FACILITY"}),
        frozenset({"FACILITY"}),
        description="Business hierarchy between sites (instance level, not type inheritance).",
    ),
    RelationTypeDefinition(
        "FULFILLED_FROM",
        "fulfilled from",
        frozenset({"CUSTOMER_ORDER"}),
        frozenset({"WAREHOUSE"}),
        description="The site that ships the order; stock elsewhere needs a transfer first.",
    ),
    RelationTypeDefinition(
        "PRODUCES",
        "produces",
        frozenset({"PRODUCTION_ORDER"}),
        frozenset({"PRODUCT"}),
        attributes=(_AMOUNT,),
    ),
    RelationTypeDefinition(
        "MADE_FROM",
        "made from",
        frozenset({"PRODUCT"}),
        frozenset({"PRODUCT"}),
        attributes=(_AMOUNT, _optional_amount("makes", exclusive_minimum=True)),
        description="The recipe: this quantity of the component makes ``makes`` (or one).",
    ),
    RelationTypeDefinition(
        "MADE_AT",
        "made at",
        frozenset({"PRODUCT", "PRODUCTION_ORDER"}),
        frozenset({"WAREHOUSE"}),
        attributes=(
            _a("days", AttributeType.INTEGER, minimum=_ZERO),
            _a("cost_per_unit", AttributeType.MONEY, minimum=_ZERO),
            _optional_amount("available_quantity", description="that can be made besides the plan"),
        ),
        description="Takes its components from the stock there and puts the product there.",
    ),
    RelationTypeDefinition(
        "OCCUPIES",
        "occupies",
        frozenset({"PRODUCT", "PRODUCTION_ORDER"}),
        frozenset({"WORK_CENTER"}),
        description="While it is made, nothing else can use this place. The narrowest one, if "
        "there are several.",
    ),
    RelationTypeDefinition(
        "AFFECTS",
        "affects",
        frozenset({"DISRUPTION"}),
        frozenset({"SUPPLIER", "SHIPMENT", "PRODUCT", "PORT", "CARRIER", "FACILITY"}),
        description="Reported by a source; a dependency path is not a cause (see abduction).",
    ),
)

CORE_ONTOLOGY: Final = PackageContent(
    key=CORE_PACKAGE_KEY,
    scope=PackageScope.CORE,
    namespace=None,
    tenant_id=None,
    entity_types=_TYPES,
    relation_types=_RELATIONS,
    description="TRACER core supply-chain vocabulary.",
)
