"""The same small business, as twelve invented companies around the world would export it.

The facts are the same everywhere (scaled into the local currency), so the answer must be the same
too. Only the writing differs: column names, digits, separators, order of day and month, words for
units and statuses, encodings and file types, as the usual systems of each country write them.
"""

import csv
import io
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import openpyxl

type Value = str | int | Decimal | date | None

PIECE, OPEN, SENT = "<piece>", "<open>", "<sent>"  # each company has its own words for these

# Table -> field -> the values, line by line.
FACTS: Mapping[str, Mapping[str, Sequence[Value]]] = {
    "products": {
        "code": ["100-210", "100-355"],
        "name": ["<pump>", "<valve>"],
        "unit": [PIECE, PIECE],
    },
    "sites": {
        "code": ["1000", "2000"],
        "name": ["<main>", "<second>"],
        "transfer_cost": [None, Decimal("4.50")],
        "transfer_days": [None, 2],
    },
    "suppliers": {"code": ["70011", "70025"], "name": ["<first>", "<other>"]},
    "stock": {
        "product": ["100-210", "100-210", "100-355"],
        "product_name": ["<pump>", "<pump>", "<valve>"],
        "site": ["1000", "2000", "1000"],
        "quantity": [30, 60, 1250],
        "unit": [PIECE, PIECE, PIECE],
        "safety_stock": [0, 10, 0],
    },
    "purchase_orders": {
        "number": ["4500012345", "4500012345", "4500012388"],
        "line": ["10", "20", "10"],
        "supplier": ["70011", "70011", "70011"],
        "supplier_name": ["<first>", "<first>", "<first>"],
        "product": ["100-210", "100-355", "100-355"],
        "quantity": [200, 1000, 2500],
        "unit": [PIECE, PIECE, PIECE],
        "arrives": [date(2026, 11, 9), date(2026, 11, 9), date(2026, 11, 23)],
        "site": ["1000", "1000", "1000"],
        "status": [SENT, SENT, OPEN],
        "price": [Decimal("125.50"), Decimal("8.25"), Decimal("8.25")],
    },
    "sales_orders": {
        "number": ["80001", "80002", "80003"],
        "customer": ["9001", "9002", "9003"],
        "customer_name": ["<hospital>", "<school>", "<builder>"],
        "product": ["100-210", "100-210", "100-355"],
        "quantity": [150, 40, 1200],
        "unit": [PIECE, PIECE, PIECE],
        "due": [date(2026, 11, 12), date(2026, 11, 25), date(2026, 11, 13)],
        "site": ["1000", "1000", "1000"],
        "penalty": [Decimal(1500), Decimal(300), Decimal(200)],
    },
    "supplier_prices": {
        "supplier": ["70025", "70025"],
        "product": ["100-210", "100-355"],
        "price": [Decimal("132.00"), Decimal("9.10")],
        "lead_time": [3, 5],
        "available": [500, 4000],
        "minimum": [20, 100],
    },
}
_MONEY = {"transfer_cost", "price", "penalty"}


def plain(value: Decimal | int, grouping: str = "", decimal: str = ".") -> str:
    """1250.5 -> 1,250.50"""
    whole, _, rest = f"{value:.2f}".partition(".")
    groups = f"{int(whole):,}".replace(",", grouping)
    return groups + (decimal + rest if isinstance(value, Decimal) else "")


def lakh(value: Decimal | int) -> str:
    """1250000 -> 12,50,000.00"""
    whole, _, rest = f"{value:.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    pairs: list[str] = []
    while head:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([*pairs, tail]) + (f".{rest}" if isinstance(value, Decimal) else "")


@dataclass(frozen=True, kw_only=True)
class Buyer:
    country: str
    company: str
    currency: str
    rate: Decimal  # of one unit of the story's money
    time_zone: str
    words: Mapping[str, str]  # piece, open, sent and the names
    heads: Mapping[str, Mapping[str, str]]  # table -> field -> column
    write_number: Callable[[Decimal | int], str] = plain
    write_date: Callable[[date], str] = field(default=lambda d: f"{d:%d/%m/%Y}")
    separator: str = ","
    encoding: str = "utf-8"
    workbook: bool = False
    title: str = ""  # a line above the table

    def file(self, table: str) -> bytes:
        heads = self.heads[table]
        rows = [list(heads.values())]
        lines = zip(*(self._column(table, name) for name in heads), strict=True)
        if self.workbook:
            book = openpyxl.Workbook()
            sheet = book.active
            assert sheet is not None
            for row in [*([[self.title]] if self.title else []), *rows, *lines]:
                sheet.append(list(row))
            stored = io.BytesIO()
            book.save(stored)
            return stored.getvalue()
        text = io.StringIO()
        writer = csv.writer(text, delimiter=self.separator)
        if self.title:
            writer.writerow([self.title])
        writer.writerows(rows)
        writer.writerows([self._written(v) for v in line] for line in lines)
        return text.getvalue().encode(self.encoding)

    def money(self, amount: str) -> str:
        return str(Decimal(amount) * self.rate)

    def _column(self, table: str, name: str) -> list[object]:
        if name == "currency":
            return [self.currency] * len(next(iter(FACTS[table].values())))
        return [
            v * self.rate
            if name in _MONEY and isinstance(v, Decimal)
            else self.words.get(v, v)
            if isinstance(v, str)
            else v
            for v in FACTS[table][name]
        ]

    def _written(self, value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, date):
            return self.write_date(value)
        return self.write_number(value) if isinstance(value, Decimal | int) else str(value)


def _names(pump: str, valve: str, main: str, second: str, first: str, other: str) -> dict[str, str]:
    return {
        "<pump>": pump, "<valve>": valve, "<main>": main, "<second>": second,
        "<first>": first, "<other>": other,
    }  # fmt: skip


def _customers(hospital: str, school: str, builder: str) -> dict[str, str]:
    return {"<hospital>": hospital, "<school>": school, "<builder>": builder}


_MONTHS = "JanFebMarAprMayJunJulAugSepOctNovDec"

PAKISTAN = Buyer(
    country="Pakistan",
    company="Ravi Pumps & Fittings, Lahore",
    currency="PKR",
    rate=Decimal(280),
    time_zone="Asia/Karachi",
    write_number=lakh,
    write_date=lambda d: f"{d.day}-{_MONTHS[d.month * 3 - 3 : d.month * 3]}-{d:%y}",
    title="Ravi Pumps & Fittings (Pvt) Ltd",
    words={
        PIECE: "Nos", OPEN: "Pending", SENT: "In Transit",
        **_names("Water pump 2 HP", "Brass valve 1 inch", "Lahore", "Karachi",
                 "Shenzhen Hydro Co", "Gujranwala Motors"),
        **_customers("Shalimar Hospital", "City School", "Indus Builders"),
    },
    heads={
        "products": {"code": "Item Code", "name": "Item Name", "unit": "UOM"},
        "sites": {"code": "Godown Code", "name": "Godown", "transfer_cost": "Freight per Unit",
                  "transfer_days": "Transit Days"},
        "suppliers": {"code": "Vendor Code", "name": "Vendor Name"},
        "stock": {"product": "Item Code", "product_name": "Item Name", "site": "Godown",
                  "quantity": "Closing Balance", "unit": "UOM", "safety_stock": "Reorder Level"},
        "purchase_orders": {"number": "PO No.", "line": "Sr. No.", "supplier": "Vendor Code",
                            "supplier_name": "Vendor Name", "product": "Item Code",
                            "quantity": "Order Qty", "unit": "UOM", "arrives": "Expected Date",
                            "site": "Godown", "status": "Status", "price": "Rate"},
        "sales_orders": {"number": "SO No.", "customer": "Party Code",
                         "customer_name": "Party Name", "product": "Item Code",
                         "quantity": "Order Qty", "unit": "UOM", "due": "Delivery Date",
                         "site": "Godown", "penalty": "Late Penalty/Day"},
        "supplier_prices": {"supplier": "Vendor Code", "product": "Item Code", "price": "Rate",
                            "lead_time": "Lead Time (Days)", "available": "Available Qty",
                            "minimum": "Min Order Qty"},
    },
)  # fmt: skip

GERMANY = Buyer(
    country="Germany",
    company="Brückner Armaturen GmbH, Bochum",
    currency="EUR",
    rate=Decimal(1),
    time_zone="Europe/Berlin",
    write_number=lambda v: plain(v, ".", ","),
    write_date=lambda d: f"{d:%d.%m.%Y}",
    separator=";",
    encoding="cp1252",
    words={
        PIECE: "ST", OPEN: "offen", SENT: "unterwegs",
        **_names("Kreiselpumpe 1,5 kW", "Kugelhahn DN25", "Werk Bochum", "Lager Süd",
                 "Hydra Osteuropa s.r.o.", "Pumpen-Müller KG"),
        **_customers("Klinikum Ruhr", "Schulamt Köln", "Hochbau Weiß"),
    },
    heads={
        "products": {"code": "Material", "name": "Materialkurztext", "unit": "Basismengeneinheit"},
        "sites": {"code": "Werk", "name": "Bezeichnung", "transfer_cost": "Umlagerungskosten",
                  "transfer_days": "Transportdauer in Tagen"},
        "suppliers": {"code": "Kreditor", "name": "Name 1"},
        "stock": {"product": "Material", "product_name": "Materialkurztext", "site": "Werk",
                  "quantity": "Frei verwendbar", "unit": "Basismengeneinheit",
                  "safety_stock": "Sicherheitsbestand"},
        "purchase_orders": {"number": "Einkaufsbeleg", "line": "Position", "supplier": "Lieferant",
                            "supplier_name": "Name Lieferant", "product": "Material",
                            "quantity": "Bestellmenge", "unit": "BME", "arrives": "Lieferdatum",
                            "site": "Werk", "status": "Status", "price": "Nettopreis",
                            "currency": "Währung"},
        "sales_orders": {"number": "Verkaufsbeleg", "customer": "Auftraggeber",
                         "customer_name": "Name Auftraggeber", "product": "Material",
                         "quantity": "Auftragsmenge", "unit": "VME", "due": "Wunschlieferdatum",
                         "site": "Werk", "penalty": "Vertragsstrafe pro Tag",
                         "currency": "Währung"},
        "supplier_prices": {"supplier": "Lieferant", "product": "Material", "price": "Nettopreis",
                            "currency": "Währung", "lead_time": "Planlieferzeit",
                            "available": "Verfügbare Menge", "minimum": "Mindestbestellmenge"},
    },
)  # fmt: skip

BRAZIL = Buyer(
    country="Brazil",
    company="Hidráulica Paulista Ltda, Campinas",
    currency="BRL",
    rate=Decimal("5.5"),
    time_zone="America/Sao_Paulo",
    write_number=lambda v: plain(v, ".", ","),
    separator=";",
    encoding="cp1252",
    words={
        PIECE: "UN", OPEN: "Em aberto", SENT: "Em trânsito",
        **_names("Bomba centrífuga", "Válvula de latão", "Campinas", "Santos",
                 "Bombas do Sul SA", "Distribuidora São José"),
        **_customers("Hospital Santa Clara", "Escola Municipal", "Construtora Horizonte"),
    },
    heads={
        "products": {"code": "Código do Produto", "name": "Descrição", "unit": "Unidade"},
        "sites": {"code": "Código do Armazém", "name": "Nome",
                  "transfer_cost": "Custo de transferência",
                  "transfer_days": "Dias de transferência"},
        "suppliers": {"code": "Código do Fornecedor", "name": "Razão Social"},
        "stock": {"product": "Produto", "product_name": "Descrição", "site": "Armazém",
                  "quantity": "Saldo em estoque", "unit": "Unidade",
                  "safety_stock": "Estoque de segurança"},
        "purchase_orders": {"number": "Pedido de Compra", "line": "Item", "supplier": "Fornecedor",
                            "supplier_name": "Nome do Fornecedor", "product": "Produto",
                            "quantity": "Quantidade", "unit": "UM", "arrives": "Data de Entrega",
                            "site": "Armazém", "status": "Situação", "price": "Preço Unitário"},
        "sales_orders": {"number": "Pedido", "customer": "Cliente", "customer_name": "Nome Cliente",
                         "product": "Produto", "quantity": "Quantidade", "unit": "UM",
                         "due": "Data Prometida", "site": "Armazém",
                         "penalty": "Multa por dia"},
        "supplier_prices": {"supplier": "Fornecedor", "product": "Produto",
                            "price": "Preço Unitário", "lead_time": "Prazo de Entrega (dias)",
                            "available": "Quantidade Disponível", "minimum": "Pedido Mínimo"},
    },
)  # fmt: skip

JAPAN = Buyer(
    country="Japan",
    company="北浜ポンプ工業, Osaka",
    currency="JPY",
    rate=Decimal(150),
    time_zone="Asia/Tokyo",
    write_number=lambda v: plain(int(v) if v == int(v) else v, ","),
    write_date=lambda d: f"{d:%Y/%m/%d}",
    encoding="cp932",
    words={
        PIECE: "個", OPEN: "未出荷", SENT: "輸送中",
        **_names("給水ポンプ", "真鍮バルブ", "大阪倉庫", "名古屋倉庫", "上海ポンプ", "関西機械"),
        **_customers("市民病院", "第一小学校", "山田建設"),
    },
    heads={
        "products": {"code": "品目コード", "name": "品名", "unit": "単位"},
        "sites": {"code": "倉庫コード", "name": "倉庫名", "transfer_cost": "移動費単価",
                  "transfer_days": "移動日数"},
        "suppliers": {"code": "仕入先コード", "name": "仕入先名"},
        "stock": {"product": "品目コード", "product_name": "品名", "site": "倉庫コード",
                  "quantity": "在庫数", "unit": "単位", "safety_stock": "安全在庫"},
        "purchase_orders": {"number": "発注番号", "line": "明細番号", "supplier": "仕入先コード",
                            "supplier_name": "仕入先名", "product": "品目コード",
                            "quantity": "発注数量", "unit": "単位", "arrives": "入荷予定日",
                            "site": "倉庫コード", "status": "状態", "price": "単価"},
        "sales_orders": {"number": "受注番号", "customer": "得意先コード",
                         "customer_name": "得意先名", "product": "品目コード",
                         "quantity": "受注数量", "unit": "単位", "due": "納期",
                         "site": "倉庫コード", "penalty": "遅延損害金/日"},
        "supplier_prices": {"supplier": "仕入先コード", "product": "品目コード", "price": "単価",
                            "lead_time": "リードタイム", "available": "供給可能数",
                            "minimum": "最小発注数"},
    },
)  # fmt: skip

UNITED_STATES = Buyer(
    country="United States",
    company="Prairie Flow Supply, Omaha",
    currency="USD",
    rate=Decimal(1),
    time_zone="America/Chicago",
    write_number=lambda v: plain(v, ","),
    write_date=lambda d: f"{d.month}/{d.day}/{d.year}",
    words={
        PIECE: "EA", OPEN: "Open", SENT: "Shipped",
        **_names("Pump, centrifugal", "Valve, brass 1in", "Omaha DC", "Tulsa DC",
                 "Pacific Pump Works", "Midwest Hydraulics"),
        **_customers("Bryan County Hospital", "Lincoln Schools", "Platte Contractors"),
    },
    heads={
        "products": {"code": "Item Number", "name": "Description", "unit": "Base UoM"},
        "sites": {"code": "Location ID", "name": "Location Name",
                  "transfer_cost": "Transfer Cost / Unit", "transfer_days": "Transfer Days"},
        "suppliers": {"code": "Vendor ID", "name": "Vendor Name"},
        "stock": {"product": "Item Number", "product_name": "Description", "site": "Location ID",
                  "quantity": "Qty On Hand", "unit": "UoM", "safety_stock": "Safety Stock"},
        "purchase_orders": {"number": "PO Number", "line": "Line #", "supplier": "Vendor ID",
                            "supplier_name": "Vendor Name", "product": "Item Number",
                            "quantity": "Qty Ordered", "unit": "UoM",
                            "arrives": "Expected Receipt Date", "site": "Ship-To Location",
                            "status": "Line Status", "price": "Unit Cost"},
        "sales_orders": {"number": "Sales Order", "customer": "Customer ID",
                         "customer_name": "Customer Name", "product": "Item Number",
                         "quantity": "Qty Ordered", "unit": "UoM", "due": "Promise Date",
                         "site": "Ship-From Location", "penalty": "LD per Day"},
        "supplier_prices": {"supplier": "Vendor ID", "product": "Item Number",
                            "price": "Unit Price", "lead_time": "Lead Time Days",
                            "available": "Qty Available", "minimum": "MOQ"},
    },
)  # fmt: skip

TURKEY = Buyer(
    country="Turkey",
    company="Ege Tesisat A.Ş., İzmir",
    currency="TRY",
    rate=Decimal(40),
    time_zone="Europe/Istanbul",
    write_number=lambda v: plain(v, ".", ","),
    write_date=lambda d: f"{d:%d.%m.%Y}",
    separator=";",
    encoding="cp1254",
    words={
        PIECE: "ADET", OPEN: "Açık", SENT: "Yolda",
        **_names("Santrifüj pompa", "Pirinç vana", "İzmir Depo", "Ankara Depo",
                 "Çin Pompa Ltd", "Işık Makine"),
        **_customers("Şifa Hastanesi", "Atatürk Okulu", "Doğuş İnşaat"),
    },
    heads={
        "products": {"code": "Malzeme Kodu", "name": "Malzeme Açıklaması", "unit": "Birim"},
        "sites": {"code": "Ambar Kodu", "name": "Ambar Adı", "transfer_cost": "Birim Nakliye",
                  "transfer_days": "Nakliye Günü"},
        "suppliers": {"code": "Cari Kodu", "name": "Cari Unvanı"},
        "stock": {"product": "Malzeme Kodu", "product_name": "Malzeme Açıklaması", "site": "Ambar",
                  "quantity": "Fiili Stok", "unit": "Birim", "safety_stock": "Emniyet Stoku"},
        "purchase_orders": {"number": "Satınalma Sipariş No", "line": "Satır No",
                            "supplier": "Tedarikçi Kodu", "supplier_name": "Tedarikçi Adı",
                            "product": "Malzeme Kodu", "quantity": "Miktar", "unit": "Birim",
                            "arrives": "Teslim Tarihi", "site": "Ambar", "status": "Durum",
                            "price": "Birim Fiyat"},
        "sales_orders": {"number": "Sipariş No", "customer": "Müşteri Kodu",
                         "customer_name": "Müşteri Adı", "product": "Malzeme Kodu",
                         "quantity": "Miktar", "unit": "Birim", "due": "Termin Tarihi",
                         "site": "Ambar", "penalty": "Günlük Ceza"},
        "supplier_prices": {"supplier": "Tedarikçi Kodu", "product": "Malzeme Kodu",
                            "price": "Birim Fiyat", "lead_time": "Temin Süresi",
                            "available": "Mevcut Miktar", "minimum": "Minimum Sipariş"},
    },
)  # fmt: skip

INDONESIA = Buyer(
    country="Indonesia",
    company="PT Tirta Nusantara, Surabaya",
    currency="IDR",
    rate=Decimal(16000),
    time_zone="Asia/Jakarta",
    write_number=lambda v: plain(v, ".", ","),
    separator=";",
    words={
        PIECE: "BH", OPEN: "Belum dikirim", SENT: "Dalam perjalanan",
        **_names("Pompa air", "Katup kuningan", "Gudang Surabaya", "Gudang Jakarta",
                 "PT Pompa Jaya", "CV Mesin Abadi"),
        **_customers("RS Harapan", "Sekolah Merdeka", "PT Bangun Karya"),
    },
    heads={
        "products": {"code": "Kode Barang", "name": "Nama Barang", "unit": "Satuan"},
        "sites": {"code": "Kode Gudang", "name": "Nama Gudang", "transfer_cost": "Biaya Transfer",
                  "transfer_days": "Lama Transfer (hari)"},
        "suppliers": {"code": "Kode Pemasok", "name": "Nama Pemasok"},
        "stock": {"product": "Kode Barang", "product_name": "Nama Barang", "site": "Gudang",
                  "quantity": "Stok Akhir", "unit": "Satuan", "safety_stock": "Stok Minimum"},
        "purchase_orders": {"number": "No. PO", "line": "Baris", "supplier": "Kode Pemasok",
                            "supplier_name": "Nama Pemasok", "product": "Kode Barang",
                            "quantity": "Jumlah", "unit": "Satuan", "arrives": "Tanggal Tiba",
                            "site": "Gudang", "status": "Status", "price": "Harga Satuan"},
        "sales_orders": {"number": "No. SO", "customer": "Kode Pelanggan",
                         "customer_name": "Nama Pelanggan", "product": "Kode Barang",
                         "quantity": "Jumlah", "unit": "Satuan", "due": "Tanggal Kirim",
                         "site": "Gudang", "penalty": "Denda per Hari"},
        "supplier_prices": {"supplier": "Kode Pemasok", "product": "Kode Barang",
                            "price": "Harga Satuan", "lead_time": "Waktu Tunggu (hari)",
                            "available": "Jumlah Tersedia", "minimum": "Minimum Order"},
    },
)  # fmt: skip


def _arabic(value: str) -> str:
    return value.translate(
        {ord(str(i)): chr(0x0660 + i) for i in range(10)} | {ord("."): "٫", ord(","): "٬"}
    )


EGYPT = Buyer(
    country="Egypt",
    company="النيل للمضخات, Cairo",
    currency="EGP",
    rate=Decimal(50),
    time_zone="Africa/Cairo",
    write_number=lambda v: _arabic(plain(v, ",")),
    write_date=lambda d: _arabic(f"{d:%d/%m/%Y}"),
    words={
        PIECE: "قطعة", OPEN: "مفتوح", SENT: "في الطريق",
        **_names("مضخة مياه", "صمام نحاس", "مخزن القاهرة", "مخزن الإسكندرية",
                 "شركة الخليج للمضخات", "الدلتا للتوريدات"),
        **_customers("مستشفى السلام", "مدرسة النور", "شركة البناء الحديث"),
    },
    heads={
        "products": {"code": "كود الصنف", "name": "اسم الصنف", "unit": "الوحدة"},
        "sites": {"code": "كود المخزن", "name": "اسم المخزن", "transfer_cost": "تكلفة النقل",
                  "transfer_days": "أيام النقل"},
        "suppliers": {"code": "كود المورد", "name": "اسم المورد"},
        "stock": {"product": "كود الصنف", "product_name": "اسم الصنف", "site": "المخزن",
                  "quantity": "الرصيد", "unit": "الوحدة", "safety_stock": "حد الأمان"},
        "purchase_orders": {"number": "رقم أمر الشراء", "line": "رقم السطر", "supplier": "كود المورد",
                            "supplier_name": "اسم المورد", "product": "كود الصنف",
                            "quantity": "الكمية", "unit": "الوحدة", "arrives": "تاريخ الوصول",
                            "site": "المخزن", "status": "الحالة", "price": "سعر الوحدة"},
        "sales_orders": {"number": "رقم أمر البيع", "customer": "كود العميل",
                         "customer_name": "اسم العميل", "product": "كود الصنف",
                         "quantity": "الكمية", "unit": "الوحدة", "due": "تاريخ التسليم",
                         "site": "المخزن", "penalty": "غرامة التأخير"},
        "supplier_prices": {"supplier": "كود المورد", "product": "كود الصنف",
                            "price": "سعر الوحدة", "lead_time": "مدة التوريد",
                            "available": "الكمية المتاحة", "minimum": "الحد الأدنى للطلب"},
    },
)  # fmt: skip

CHINA = Buyer(
    country="China",
    company="宁波海源水暖, Ningbo",
    currency="CNY",
    rate=Decimal(7),
    time_zone="Asia/Shanghai",
    workbook=True,
    title="宁波海源水暖有限公司",
    words={
        PIECE: "件", OPEN: "未发货", SENT: "运输中",
        **_names("离心泵", "黄铜阀门", "宁波仓", "杭州仓", "台州泵业", "永康机电"),
        **_customers("人民医院", "实验小学", "东方建筑"),
    },
    heads={
        "products": {"code": "物料编码", "name": "物料名称", "unit": "计量单位"},
        "sites": {"code": "仓库编码", "name": "仓库名称", "transfer_cost": "调拨单价",
                  "transfer_days": "调拨天数"},
        "suppliers": {"code": "供应商编码", "name": "供应商名称"},
        "stock": {"product": "物料编码", "product_name": "物料名称", "site": "仓库编码",
                  "quantity": "库存数量", "unit": "计量单位", "safety_stock": "安全库存"},
        "purchase_orders": {"number": "采购订单号", "line": "行号", "supplier": "供应商编码",
                            "supplier_name": "供应商名称", "product": "物料编码",
                            "quantity": "采购数量", "unit": "计量单位", "arrives": "预计到货日期",
                            "site": "仓库编码", "status": "状态", "price": "单价"},
        "sales_orders": {"number": "销售订单号", "customer": "客户编码",
                         "customer_name": "客户名称", "product": "物料编码",
                         "quantity": "订单数量", "unit": "计量单位", "due": "交货日期",
                         "site": "仓库编码", "penalty": "每日违约金"},
        "supplier_prices": {"supplier": "供应商编码", "product": "物料编码", "price": "单价",
                            "lead_time": "交货周期", "available": "可供数量",
                            "minimum": "最小起订量"},
    },
)  # fmt: skip

MOROCCO = Buyer(
    country="Morocco",
    company="Atlas Pompes SARL, Casablanca",
    currency="MAD",
    rate=Decimal(10),
    time_zone="Africa/Casablanca",
    write_number=lambda v: plain(v, "\u00a0", ","),
    separator=";",
    words={
        PIECE: "Pièce", OPEN: "En attente", SENT: "Expédié",
        **_names("Pompe centrifuge", "Vanne laiton", "Casablanca", "Tanger",
                 "Pompes d'Europe SA", "Fès Équipement"),
        **_customers("Hôpital Ibn Sina", "École Al Amal", "Bâtisseurs du Nord"),
    },
    heads={
        "products": {"code": "Référence", "name": "Désignation", "unit": "Unité"},
        "sites": {"code": "Code dépôt", "name": "Intitulé dépôt",
                  "transfer_cost": "Coût de transfert", "transfer_days": "Délai de transfert"},
        "suppliers": {"code": "Code fournisseur", "name": "Raison sociale"},
        "stock": {"product": "Référence", "product_name": "Désignation", "site": "Dépôt",
                  "quantity": "Stock réel", "unit": "Unité", "safety_stock": "Stock de sécurité"},
        "purchase_orders": {"number": "N° commande", "line": "Ligne",
                            "supplier": "Code fournisseur", "supplier_name": "Fournisseur",
                            "product": "Référence article", "quantity": "Qté commandée",
                            "unit": "Unité", "arrives": "Date de livraison prévue",
                            "site": "Dépôt", "status": "Statut", "price": "Prix unitaire HT"},
        "sales_orders": {"number": "N° commande", "customer": "Code client",
                         "customer_name": "Client", "product": "Référence article",
                         "quantity": "Qté commandée", "unit": "Unité",
                         "due": "Date de livraison promise", "site": "Dépôt",
                         "penalty": "Pénalité par jour"},
        "supplier_prices": {"supplier": "Code fournisseur", "product": "Référence article",
                            "price": "Prix d'achat", "lead_time": "Délai (jours)",
                            "available": "Quantité disponible", "minimum": "Qté minimum"},
    },
)  # fmt: skip

MEXICO = Buyer(
    country="Mexico",
    company="Bombas del Bajío SA de CV, León",
    currency="MXN",
    rate=Decimal(18),
    time_zone="America/Mexico_City",
    write_number=lambda v: plain(v, ","),
    encoding="cp1252",
    words={
        PIECE: "PZA", OPEN: "Pendiente", SENT: "En tránsito",
        **_names("Bomba centrífuga", "Válvula de latón", "León", "Monterrey",
                 "Bombas Asia SA", "Motores del Norte"),
        **_customers("Hospital Ángeles", "Colegio Hidalgo", "Constructora Peña"),
    },
    heads={
        "products": {"code": "Clave", "name": "Descripción", "unit": "Unidad"},
        "sites": {"code": "Clave almacén", "name": "Nombre", "transfer_cost": "Costo de traspaso",
                  "transfer_days": "Días de traspaso"},
        "suppliers": {"code": "Clave proveedor", "name": "Razón social"},
        "stock": {"product": "Artículo", "product_name": "Descripción", "site": "Almacén",
                  "quantity": "Existencia", "unit": "Unidad", "safety_stock": "Stock de seguridad"},
        "purchase_orders": {"number": "Orden de compra", "line": "Partida",
                            "supplier": "Proveedor", "supplier_name": "Nombre proveedor",
                            "product": "Artículo", "quantity": "Cantidad", "unit": "Unidad",
                            "arrives": "Fecha de llegada", "site": "Almacén", "status": "Estatus",
                            "price": "Precio unitario"},
        "sales_orders": {"number": "Pedido", "customer": "Cliente", "customer_name": "Nombre cliente",
                         "product": "Artículo", "quantity": "Cantidad", "unit": "Unidad",
                         "due": "Fecha de entrega", "site": "Almacén",
                         "penalty": "Penalización diaria"},
        "supplier_prices": {"supplier": "Proveedor", "product": "Artículo",
                            "price": "Precio unitario", "lead_time": "Tiempo de entrega",
                            "available": "Cantidad disponible", "minimum": "Pedido mínimo"},
    },
)  # fmt: skip

POLAND = Buyer(
    country="Poland",
    company="Wodnik Sp. z o.o., Łódź",
    currency="PLN",
    rate=Decimal(4),
    time_zone="Europe/Warsaw",
    write_number=lambda v: plain(v, " ", ","),
    write_date=lambda d: f"{d:%Y-%m-%d}",
    separator=";",
    encoding="cp1250",
    words={
        PIECE: "szt.", OPEN: "otwarte", SENT: "w drodze",
        **_names("Pompa odśrodkowa", "Zawór mosiężny", "Łódź", "Gdańsk",
                 "Čerpadla Brno", "Śląskie Maszyny"),
        **_customers("Szpital Miejski", "Szkoła nr 5", "Budownictwo Żuraw"),
    },
    heads={
        "products": {"code": "Kod towaru", "name": "Nazwa towaru", "unit": "Jednostka miary"},
        "sites": {"code": "Kod magazynu", "name": "Nazwa magazynu",
                  "transfer_cost": "Koszt przesunięcia", "transfer_days": "Czas przesunięcia"},
        "suppliers": {"code": "Kod dostawcy", "name": "Nazwa dostawcy"},
        "stock": {"product": "Kod towaru", "product_name": "Nazwa towaru", "site": "Magazyn",
                  "quantity": "Stan magazynowy", "unit": "Jednostka miary",
                  "safety_stock": "Zapas bezpieczeństwa"},
        "purchase_orders": {"number": "Numer zamówienia", "line": "Pozycja",
                            "supplier": "Kod dostawcy", "supplier_name": "Dostawca",
                            "product": "Kod towaru", "quantity": "Ilość", "unit": "J.m.",
                            "arrives": "Termin dostawy", "site": "Magazyn", "status": "Status",
                            "price": "Cena netto"},
        "sales_orders": {"number": "Numer zamówienia", "customer": "Kod klienta",
                         "customer_name": "Klient", "product": "Kod towaru",
                         "quantity": "Ilość", "unit": "J.m.", "due": "Termin realizacji",
                         "site": "Magazyn", "penalty": "Kara za dzień"},
        "supplier_prices": {"supplier": "Kod dostawcy", "product": "Kod towaru",
                            "price": "Cena netto", "lead_time": "Czas dostawy (dni)",
                            "available": "Dostępna ilość", "minimum": "Minimalne zamówienie"},
    },
)  # fmt: skip

BUYERS = (
    PAKISTAN, GERMANY, BRAZIL, JAPAN, UNITED_STATES, TURKEY,
    INDONESIA, EGYPT, CHINA, MOROCCO, MEXICO, POLAND,
)  # fmt: skip
