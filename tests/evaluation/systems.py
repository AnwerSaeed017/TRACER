# ruff: noqa: E501 -- one line per table reads better
"""Lists as SAP, Dynamics 365, Oracle and NetSuite name their columns, taken from public documentation.

Not exports of a real company: the names are the documented ones, the figures are those of
``tests/buyers.py``. Each list also has columns that TRACER has no use for, as real exports do; a
proposal that takes one of them is wrong. ``DEVELOPMENT`` may be used to improve the word lists,
``HELD_OUT`` is only measured.

Where the names are from:
    SAP           leanx.eu/en/sap/table/ ekpo, eket, mard, vbap, stpo, afko, afpo, eine, crhd
    Dynamics 365  learn.microsoft.com/en-us/common-data-model/schema/core/operationscommon/entities/supplychain/
                  PurchPurchaseOrderLineV2Entity, SalesOrderLineV2Entity, InventWarehouseOnHandV2Entity,
                  BOMBillOfMaterialsLineV3Entity, ProdProductionOrderHeaderEntity, EcoResReleasedProductV2Entity
    Oracle        docs.oracle.com, tables and views: PO_LINE_LOCATIONS_ALL, DOO_FULFILL_LINES_ALL_V,
                  INV_ONHAND_QUANTITIES_DETAIL, WIE_WORK_ORDERS_B; Purchase Order Line Version 2
    NetSuite      docs.oracle.com/en/cloud/saas/netsuite/ns-online-help: N423495, N2355248, N2355658
    Business Central  learn.microsoft.com, API v2.0, purchaseOrderLine
Where such a table only has an internal number, the name is that of the table it leads to, as a person
who writes the query would have it: EINA-LIFNR, VBEP-EDATU, STKO-BMENG; PO_NUMBER, ITEM_NUMBER,
ORGANIZATION_CODE and WORK_CENTER_CODE at Oracle. Not looked up: "Ship Date", "Expected Receipt Date",
"Units", "Rate", "Location" and "Status" at NetSuite, "ProductName" and the quantities reserved and in
total at Dynamics.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

from tests.buyers import FACTS
from tracer.modules.knowledge.application.table_translation import TableFile

_MORE: Final[Mapping[str, Mapping[str, list[object]]]] = {
    "recipes": {
        "product": ["100-900", "100-900", "100-910"],
        "component": ["100-210", "100-355", "100-355"],
        "quantity": [1, 4, 2],
        "unit": ["EA", "EA", "EA"],
        "makes": [1, 1, 1],
    },
    "production_orders": {
        "number": ["1000411", "1000412", "1000413"],
        "product": ["100-900", "100-900", "100-910"],
        "quantity": [60, 40, 120],
        "made": [0, 0, 20],
        "starts": [date(2026, 11, 10), date(2026, 11, 17), date(2026, 11, 9)],
        "ends": [date(2026, 11, 12), date(2026, 11, 19), date(2026, 11, 13)],
        "site": ["1000", "1000", "2000"],
        "status": ["Released", "Released", "Started"],
        "work_center": ["PRESS-1", "PRESS-1", "PRESS-2"],
    },
}
_ALSO: Final[
    Mapping[str, list[object]]
] = {  # fields that the story of the buyers has no column for
    "product_name": ["<pump>", "<valve>", "<valve>"],
    "received": [0, 0, 0],
    "delivered": [0, 0, 0],
    "promised": [date(2026, 11, 2), date(2026, 11, 2), date(2026, 11, 23)],
    "price_for": [1, 1, 100],
    "value": [Decimal(25100), Decimal(8250), Decimal(20625)],
    "safety_stock": [5, 40, 0],
    "minimum": [20, 100, 50],
    "currency": ["EUR", "EUR", "EUR"],
    "lot": ["L-01", "L-02", "L-03"],
    "line": [10, 20, 10],
}


@dataclass(frozen=True, slots=True)
class List:
    table: str
    fields: Mapping[str, tuple[str, ...]]  # field -> its column, or several that are as good
    file: TableFile


def _list(table: str, said: str, unused: str) -> List:
    """``said``: "number=EBELN line=EBELP". ``unused``: columns after what they hold: a date (d),
    a number (n), a code (c) or a text (t)."""
    fields = {
        f: tuple(names.split(" or ")) for f, names in (p.split("=") for p in said.split(" | "))
    }
    known = {**_MORE.get(table, {}), **FACTS.get(table, {})}
    columns = {
        column: list(known.get(f) or _ALSO[f]) for f, names in fields.items() for column in names
    }
    lines = max(len(next(iter(known.values()))), 2)
    filler: dict[str, list[object]] = {
        "d": [date(2026, 10, 1) + timedelta(days=9 * i) for i in range(lines)],
        "n": [Decimal(7 + 3 * i) for i in range(lines)],
        "c": [*(f"X{17 + i}" for i in range(lines))],
        "t": [*("Yes", "No", "Yes")[:lines]],
    }
    for part in filter(None, unused.split(" | ")):
        kind, _, others = part.partition(": ")
        columns |= {name: filler[kind] for name in others.split(", ")}
    # A system puts them in an order of its own: here that of the alphabet.
    order = sorted(columns)
    cells = zip(*(columns[n] for n in order), strict=False)
    return List(
        table, fields, TableFile(tuple(order), tuple(tuple(map(_cell, c)) for c in cells), 2)
    )


def _cell(value: object) -> str | None:
    return None if value is None else value.isoformat() if isinstance(value, date) else {
        "<piece>": "EA", "<open>": "Open", "<sent>": "Shipped", "<pump>": "Centrifugal pump", "<valve>": "Ball valve",
        "<first>": "Hydra Ltd", "<other>": "Flow GmbH", "<hospital>": "City Hospital", "<school>": "High School", "<builder>": "Builder Inc",
    }.get(str(value), str(value))  # fmt: skip


DEVELOPMENT: Final[Mapping[str, tuple[List, ...]]] = {
    "SAP, field names": (
        _list("purchase_orders", "number=EBELN | line=EBELP | product=MATNR | product_name=TXZ01 | site=WERKS | quantity=MENGE | unit=MEINS | arrives=EINDT | promised=SLFDT | received=WEMNG | price=NETPR | price_for=PEINH | value=NETWR",
              "d: AEDAT, BEDAT, MBDAT | n: BRTWR, PLIFZ, WEBAZ, WAMNG, KTMNG | c: LGORT, EMATN, BPRME, LMEIN, INFNR, BANFN | t: LOEKZ, ELIKZ, EREKZ, WEPOS"),
        _list("sales_orders", "number=VBELN | line=POSNR | product=MATNR | site=WERKS | quantity=KWMENG | unit=VRKME | due=EDATU",
              "d: ERDAT, AEDAT | n: LSMENG, KBMENG, KLMENG, NETWR, NETPR | c: ARKTX, LGORT, PSTYV, MEINS"),
        _list("stock", "product=MATNR | site=WERKS | quantity=LABST",
              "d: ERSDA, DLINL | n: INSME, SPEME, EINME, UMLME, RETME, KLABS | c: LGORT"),
        _list("recipes", "product=MATNR | component=IDNRK | quantity=MENGE | unit=MEINS | makes=BMENG",
              "d: DATUV, ANDAT, AEDAT | n: PREIS, LIFZT | c: STLNR, STLKN, PSWRK, LGORT, POSTP"),
        _list("production_orders", "number=AUFNR | product=MATNR | quantity=PSMNG | made=WEMNG | starts=GSTRP or GSTRS | ends=GLTRP or GLTRS | site=DWERK | work_center=ARBPL",
              "d: FTRMP | n: GASMG, IAMNG | c: PLNUM, STLNR, DAUAT, LGORT, MEINS"),
        _list("supplier_prices", "supplier=LIFNR | product=MATNR | price=NETPR | price_for=PEINH | lead_time=APLFZ | minimum=MINBM | currency=WAERS",
              "d: ERDAT, DATLB, PRDAT | n: NORBM, MAXBM, EFFPR | c: INFNR, EKORG, EKGRP, WERKS"),
    ),
    "SAP, field descriptions": (
        _list("purchase_orders", "number=Purchasing Document Number | line=Item Number of Purchasing Document | product=Material Number | product_name=Short Text | site=Plant | quantity=Purchase Order Quantity | unit=Purchase Order Unit of Measure | arrives=Item Delivery Date | promised=Statistics-Relevant Delivery Date | received=Quantity of Goods Received | price=Net Price in Purchasing Document (in Document Currency) | price_for=Price Unit | value=Net Order Value in PO Currency",
              "d: Purchasing Document Item Change Date, Order date of schedule line | n: Planned Delivery Time in Days, Target Quantity | c: Storage Location, Base Unit of Measure, Number of Purchasing Info Record | t: \"Delivery Completed\" Indicator, Deletion Indicator in Purchasing Document"),
        _list("stock", "product=Material Number | site=Plant | quantity=Valuated Unrestricted-Use Stock",
              "d: Created On | n: Stock in Quality Inspection, Blocked Stock, Blocked Stock Returns, Unrestricted-Use Consignment Stock | c: Storage Location"),
        _list("production_orders", "number=Order Number | product=Material Number for Order | quantity=Order item quantity | made=Quantity of goods received for the order item | starts=Basic Start Date or Scheduled start | ends=Basic finish date or Scheduled finish | site=Plant | work_center=Work center",
              "d: Planned release date | n: Scrap quantity in item | c: Planned order number, Bill of material, Order Type, Base Unit of Measure"),
    ),
    "Dynamics 365": (
        _list("purchase_orders", "number=PurchaseOrderNumber | line=LineNumber | product=ItemNumber | product_name=LineDescription | quantity=OrderedPurchaseQuantity | unit=PurchaseUnitSymbol | arrives=ConfirmedDeliveryDate | promised=RequestedDeliveryDate | site=ReceivingWarehouseId | price=PurchasePrice | status=PurchaseOrderLineStatus | price_for=PurchasePriceQuantity | value=LineAmount",
              "d: RequestedShippingDate, ConfirmedShippingDate | n: LineDiscountAmount, FixedPriceCharges | c: ExternalItemNumber, ReceivingSiteId, ReceivingWarehouseLocationId, BOMId, RouteId | t: IsLineStopped"),
        _list("sales_orders", "number=SalesOrderNumber | product=ItemNumber | quantity=OrderedSalesQuantity | unit=SalesUnitSymbol | due=ConfirmedReceiptDate | site=ShippingWarehouseId | currency=CurrencyCode",
              "d: RequestedShippingDate, ConfirmedShippingDate, DeliveryValidFrom | n: SalesPrice, SalesPriceQuantity, LineAmount | c: ExternalItemNumber, ShippingSiteId, OrderLineReference, PackingUnitSymbol"),
        _list("stock", "product=ItemNumber | product_name=ProductName | site=InventoryWarehouseId | quantity=AvailableOnHandQuantity",
              "n: OnOrderQuantity, ReservedOnHandQuantity, TotalAvailableQuantity | c: InventorySiteId, ProductColorId"),
        _list("production_orders", "number=ProductionOrderNumber | product=ItemNumber | quantity=ScheduledQuantity or EstimatedQuantity | starts=ScheduledStartDate | ends=ScheduledEndDate | site=ProductionWarehouseId | status=ProductionOrderStatus",
              "d: DeliveryDate, ReleasedDate, EndedDate | c: SourceBOMId, SourceRouteId, ProductionSiteId, ProductionPoolId, DemandSalesOrderNumber"),
    ),
}  # fmt: skip

HELD_OUT: Final[Mapping[str, tuple[List, ...]]] = {
    "Oracle": (
        _list("purchase_orders", "number=PO_NUMBER | line=LINE_NUM | product=ITEM_NUMBER | product_name=ITEM_DESCRIPTION | supplier_name=VENDOR_NAME | quantity=QUANTITY | received=QUANTITY_RECEIVED | unit=UOM_CODE | arrives=PROMISED_DATE | site=SHIP_TO_ORGANIZATION_CODE | status=SCHEDULE_STATUS | value=AMOUNT",
              "d: NEED_BY_DATE, CREATION_DATE, LAST_UPDATE_DATE | n: QUANTITY_BILLED, QUANTITY_CANCELLED | c: PO_HEADER_ID, PO_LINE_ID, LINE_LOCATION_ID"),
        _list("sales_orders", "number=ORDER_NUMBER | product=ITEM_NUMBER | quantity=ORDERED_QTY | delivered=SHIPPED_QTY | unit=ORDERED_UOM | due=SCHEDULE_ARRIVAL_DATE | site=FULFILL_ORG_CODE",
              "d: SCHEDULE_SHIP_DATE, CREATION_DATE | n: RESERVED_QTY, UNIT_LIST_PRICE | c: FULFILL_LINE_ID, HEADER_ID, LINE_ID"),
        _list("stock", "product=ITEM_NUMBER | site=ORGANIZATION_CODE | quantity=PRIMARY_TRANSACTION_QUANTITY | lot=LOT_NUMBER",
              "d: DATE_RECEIVED, CREATION_DATE | c: LOCATOR_ID, SUBINVENTORY_CODE"),
        _list("production_orders", "number=WORK_ORDER_NUMBER | product=ITEM_NUMBER | quantity=PLANNED_START_QUANTITY | made=COMPLETED_QUANTITY | starts=PLANNED_START_DATE | ends=PLANNED_COMPLETION_DATE | site=ORGANIZATION_CODE | work_center=WORK_CENTER_CODE",
              "d: RELEASED_DATE, CREATION_DATE | n: SCRAPPED_QUANTITY, REJECTED_QUANTITY | c: WORK_ORDER_ID, WORK_DEFINITION_ID, UOM_CODE"),
    ),
    "NetSuite": (
        _list("purchase_orders", "number=PO Number | supplier_name=Vendor | product=Item | product_name=Description | quantity=Quantity | received=Quantity Received | unit=Units | arrives=Expected Receipt Date | site=Location | status=Status | price=Rate | value=Amount",
              "d: Date | n: Quantity Billed, Tax Amount | c: External ID, Tax Code | t: Closed, Billable"),
        _list("sales_orders", "number=Order Number | customer_name=Customer Name | product=Item Name | quantity=Quantity Ordered | delivered=Quantity Fulfilled | due=Ship Date | site=Location",
              "d: Date | n: Quantity Open, Quantity Committed, Amount | c: Memo"),
        _list("stock", "product=Item Name | product_name=Description | site=Location | quantity=Quantity On Hand | safety_stock=Reorder Point",
              "n: Quantity On Order, Quantity Committed, Quantity To Order, Preferred Stock Level | t: Preferred Vendor"),
    ),
    "Business Central, API": (
        _list("purchase_orders", "line=sequence | product=lineObjectNumber | product_name=description | quantity=quantity | received=receivedQuantity | unit=unitOfMeasureCode | arrives=expectedReceiptDate | price=directUnitCost | value=netAmount",
              "n: discountAmount, amountIncludingTax, invoicedQuantity | c: documentId, itemId, accountId, locationId"),
    ),
}  # fmt: skip
