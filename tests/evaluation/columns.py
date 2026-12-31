"""Column names of systems and languages the word lists were not written against.

Only measured, never used to improve the lists. The facts are those of ``tests/buyers.py``; what
counts is whether each column gets the right field without anybody's help.
"""

from collections.abc import Mapping

from tests.buyers import FACTS, GERMANY, PAKISTAN, UNITED_STATES, Buyer

_FIELDS: Mapping[str, tuple[str, ...]] = {table: tuple(columns) for table, columns in FACTS.items()}


type Heads = Mapping[str, Mapping[str, str]]


def _heads(**tables: str) -> dict[str, dict[str, str]]:
    """Names in the order of the fields in ``FACTS``; "-" where a system has no such column."""
    return {
        table: {
            field: name.strip()
            for field, name in zip(_FIELDS[table], names.split("|"), strict=True)
            if name.strip() != "-"
        }
        for table, names in tables.items()
    }


# company -> (whose way of writing numbers and dates, column names)
HELD_OUT: Mapping[str, tuple[Buyer, Heads]] = {
    "SAP, technical names": (GERMANY, _heads(
        products="MATNR|MAKTX|MEINS",
        suppliers="LIFNR|NAME1",
        stock="MATNR|MAKTX|WERKS|LABST|MEINS|EISBE",
        purchase_orders="EBELN|EBELP|LIFNR|NAME1|MATNR|MENGE|MEINS|EINDT|WERKS|-|NETPR",
        sales_orders="VBELN|KUNNR|-|MATNR|KWMENG|VRKME|EDATU|WERKS|-",
    )),
    "Odoo export": (UNITED_STATES, _heads(
        products="Internal Reference|Name|Unit of Measure",
        suppliers="Reference|Display Name",
        stock="Product/Internal Reference|Product/Name|Location|Quantity|Unit of Measure|-",
        purchase_orders="Order Reference|-|Vendor/Reference|Vendor|Order Lines/Product|Order Lines/Quantity|Order Lines/Unit of Measure|Expected Arrival|Deliver To|Status|Order Lines/Unit Price",
        sales_orders="Order Reference|Customer/Reference|Customer|Order Lines/Product|Order Lines/Quantity|Order Lines/Unit of Measure|Delivery Date|Warehouse|-",
        supplier_prices="Vendor|Product Template|Price|Delivery Lead Time|-|Quantity",
    )),
    "ERPNext export": (PAKISTAN, _heads(
        products="Item Code|Item Name|Default Unit of Measure",
        sites="ID|Warehouse Name|-|-",
        suppliers="ID|Supplier Name",
        stock="Item Code|Item Name|Warehouse|Actual Qty|Stock UOM|-",
        purchase_orders="ID|-|Supplier|Supplier Name|Item Code (Items)|Quantity (Items)|UOM (Items)|Required By (Items)|Warehouse (Items)|Status|Rate (Items)",
        sales_orders="ID|Customer|Customer Name|Item Code (Items)|Quantity (Items)|UOM (Items)|Delivery Date (Items)|Delivery Warehouse (Items)|-",
    )),
    "Business Central": (UNITED_STATES, _heads(
        products="No.|Description|Base Unit of Measure",
        suppliers="No.|Name",
        stock="Item No.|Description|Location Code|Inventory|Unit of Measure Code|Safety Stock Quantity",
        purchase_orders="Document No.|Line No.|Buy-from Vendor No.|Buy-from Vendor Name|No.|Quantity|Unit of Measure Code|Expected Receipt Date|Location Code|Status|Direct Unit Cost",
        sales_orders="Document No.|Sell-to Customer No.|Sell-to Customer Name|No.|Quantity|Unit of Measure Code|Shipment Date|Location Code|-",
        supplier_prices="Vendor No.|Item No.|Direct Unit Cost|Lead Time Calculation|-|Minimum Quantity",
    )),
    "Italy": (GERMANY, _heads(
        products="Codice articolo|Descrizione articolo|Unità di misura",
        sites="Codice magazzino|Descrizione magazzino|Costo trasferimento|Giorni trasferimento",
        suppliers="Codice fornitore|Ragione sociale",
        stock="Codice articolo|Descrizione|Magazzino|Giacenza|U.M.|Scorta minima",
        purchase_orders="Numero ordine|Riga|Codice fornitore|Fornitore|Codice articolo|Quantità ordinata|U.M.|Data consegna prevista|Magazzino|Stato|Prezzo unitario",
        sales_orders="Numero ordine|Codice cliente|Cliente|Codice articolo|Quantità|U.M.|Data consegna|Magazzino|Penale giornaliera",
        supplier_prices="Fornitore|Codice articolo|Prezzo|Tempo di consegna (gg)|Quantità disponibile|Lotto minimo",
    )),
    "Netherlands": (GERMANY, _heads(
        products="Artikelcode|Omschrijving|Eenheid",
        sites="Magazijncode|Magazijn|Verplaatsingskosten|Verplaatsingsdagen",
        suppliers="Leverancierscode|Naam leverancier",
        stock="Artikelcode|Omschrijving|Magazijn|Voorraad|Eenheid|Veiligheidsvoorraad",
        purchase_orders="Inkoopordernummer|Regel|Leverancierscode|Leverancier|Artikelcode|Besteld aantal|Eenheid|Verwachte leverdatum|Magazijn|Status|Stuksprijs",
        sales_orders="Verkoopordernummer|Klantnummer|Klantnaam|Artikelcode|Aantal|Eenheid|Leverdatum|Magazijn|Boete per dag",
        supplier_prices="Leverancier|Artikelcode|Prijs|Levertijd (dagen)|Beschikbaar aantal|Minimale bestelhoeveelheid",
    )),
    "Russia, 1C": (GERMANY, _heads(
        products="Артикул|Номенклатура|Ед. изм.",
        suppliers="Код|Поставщик",
        stock="Артикул|Номенклатура|Склад|Остаток|Ед. изм.|Минимальный остаток",
        purchase_orders="Номер заказа поставщику|№ строки|Код поставщика|Поставщик|Артикул|Количество|Ед. изм.|Дата поступления|Склад|Состояние|Цена",
        sales_orders="Номер заказа покупателя|Код клиента|Клиент|Артикул|Количество|Ед. изм.|Дата отгрузки|Склад|Пеня в день",
        supplier_prices="Поставщик|Артикул|Цена|Срок поставки (дней)|Доступное количество|Минимальный заказ",
    )),
    "Spain": (GERMANY, _heads(
        products="Cód. artículo|Descripción artículo|Ud. medida",
        sites="Cód. almacén|Descripción almacén|Coste traslado|Días traslado",
        suppliers="Cód. proveedor|Nombre comercial",
        stock="Cód. artículo|Descripción|Cód. almacén|Stock actual|Ud. medida|Stock mínimo",
        purchase_orders="Nº pedido|Nº línea|Cód. proveedor|Proveedor|Cód. artículo|Uds. pedidas|Ud. medida|F. recepción prevista|Cód. almacén|Estado|Precio compra",
        sales_orders="Nº pedido|Cód. cliente|Cliente|Cód. artículo|Uds. pedidas|Ud. medida|F. entrega|Cód. almacén|Penalización/día",
        supplier_prices="Cód. proveedor|Cód. artículo|Precio compra|Plazo de entrega|Uds. disponibles|Pedido mínimo",
    )),
    "India, Tally": (PAKISTAN, _heads(
        products="Name of Item|Description|Base Units",
        suppliers="Ledger Code|Name of Ledger",
        stock="Name of Item|-|Godown Name|Closing Quantity|Units|Minimum Level",
        purchase_orders="Voucher No.|Sl No.|Supplier Code|Party's Name|Name of Item|Balance Quantity|Units|Due on|Godown Name|-|Rate",
        sales_orders="Voucher No.|-|Buyer's Name|Name of Item|Balance Quantity|Units|Due on|Godown Name|-",
    )),
    "South Korea": (UNITED_STATES, _heads(
        products="품목코드|품목명|단위",
        suppliers="거래처코드|거래처명",
        stock="품목코드|품목명|창고|재고수량|단위|안전재고",
        purchase_orders="발주번호|순번|거래처코드|거래처명|품목코드|발주수량|단위|입고예정일|창고|상태|단가",
        sales_orders="수주번호|고객코드|고객명|품목코드|수주수량|단위|납기일|창고|지체상금",
    )),
    "Vietnam": (GERMANY, _heads(
        products="Mã hàng|Tên hàng|Đơn vị tính",
        suppliers="Mã nhà cung cấp|Tên nhà cung cấp",
        stock="Mã hàng|Tên hàng|Mã kho|Số lượng tồn|Đơn vị tính|Tồn tối thiểu",
        purchase_orders="Số đơn mua hàng|Dòng|Mã nhà cung cấp|Tên nhà cung cấp|Mã hàng|Số lượng|ĐVT|Ngày nhận dự kiến|Mã kho|Trạng thái|Đơn giá",
        sales_orders="Số đơn hàng|Mã khách hàng|Tên khách hàng|Mã hàng|Số lượng|ĐVT|Ngày giao hàng|Mã kho|Phạt mỗi ngày",
    )),
}  # fmt: skip
