"""Words companies use for columns, units and statuses, in some twenty languages.

Only a head start for the first proposal of a mapping: a person confirms it, and what was confirmed is
saved as the company's own data. A word that is missing here costs somebody one click, once. The words
are compared without case, accents, spaces and punctuation.
"""

from collections.abc import Mapping
from typing import Final


def _spread(rows: Mapping[str, str]) -> Mapping[str, tuple[str, ...]]:
    return {key: tuple(w.strip() for w in words.split(",")) for key, words in rows.items()}


MONTHS: Final[Mapping[str, int]] = {
    name: month
    for month, names in enumerate(
        (
            "jan ene oca gen",
            "feb fev sub",
            "mar",
            "apr abr avr nis",
            "may mai mei mag maj",
            "jun juin giu haz",
            "jul juil lug tem",
            "aug ago agu aou",
            "sep set eyl",
            "oct okt out ott eki",
            "nov kas",
            "dec dez dic des ara",
        ),
        start=1,
    )
    for name in names.split()
}

UNITS: Final = _spread(
    {
        "EACH": "each, ea, pc, pcs, pce, piece, pieces, unit, units, un, uni, und, unid, unidad, "
        "unidades, unidade, nos, no, st, stk, stck, stuck, stuk, szt, adet, ad, buah, bh, pza, pz, "
        "pieza, piezas, peca, pecas, pièce, h87, c62, 個, 个, 件, 台, 本, 枚, قطعة, عدد",
        "PAIR": "pair, pairs, pr, prs, paar, par, pares, paire, cift, pasang, 双, 足",
        "DOZEN": "dozen, doz, dz, dzn, dutzend, docena, duzia, douzaine, duzine, lusin, 打, درجن",
        "BOX": "box, boxes, bx, ctn, ctns, carton, cartons, case, cs, cx, caixa, caja, karton, kar, "
        "kt, koli, kutu, dus, boite, kasten, scatola, 箱, ケース, صندوق, کارٹن",
        "PALLET": "pallet, pallets, plt, pal, palette, pf, palet, pallete, パレット, 托盘",
        "G": "g, gr, gram, grams, gramm, gramo, gramos, grm",
        "KG": "kg, kgs, kgm, kilo, kilogram, kilograms, kilogramm, kilogramo, quilo, کلوگرام, 公斤",
        "TONNE": "t, to, ton, tons, tonne, tonnes, mt, tne, tonelada, toneladas",
        "LB": "lb, lbs, lbr, pound, pounds",
        "OZ": "oz, onz, ounce, ounces",
        "CM": "cm, cmt, centimeter, centimetre",
        "M": "m, mtr, mtrs, meter, metre, meters, metres, metro, metros, lfm, metre, 米, میٹر",
        "IN": "in, inch, inches, inh",
        "FT": "ft, foot, feet",
        "M2": "m2, sqm, qm, mtk, m², squaremeter, 平方米",
        "FT2": "ft2, sqft, ftk",
        "ML": "ml, mlt, milliliter, millilitre",
        "L": "l, lt, ltr, ltrs, liter, litre, liters, litres, litro, litros, 升, リットル, لیٹر",
        "GAL": "gal, gll, gallon, gallons",
    }
)

STATUSES: Final = _spread(
    {
        "planned": "planned, open, pending, toreceive, toreceiveandbill, partiallyreceived, confirmed, ordered, new, released, purchaseorder, tosend, offen, "
        "bestellt, geplant, bestatigt, freigegeben, crtd, rel, abierto, confirmado, pedido, "
        "planificado, aberto, planejado, ouvert, commande, prevu, acik, onaylandi, siparisverildi, "
        "planlandi, terbuka, dikonfirmasi, dipesan, direncanakan, 発注済, 未着, 計画, 已下单, 已确认, "
        "计划, مؤكد, مفتوح",
        "in_transit": "intransit, transit, shipped, dispatched, ontheway, sent, sailed, afloat, "
        "unterwegs, versandt, versendet, entransito, enviado, embarcado, emtransito, expedie, "
        "enroute, yolda, sevkedildi, dikirim, dalamperjalanan, 輸送中, 出荷済, 运输中, 已发货, "
        "فيالطريق",
        "delivered": "delivered, received, closed, complete, completed, done, geliefert, erhalten, "
        "abgeschlossen, entregado, recibido, cerrado, entregue, recebido, livre, recu, teslimalindi, "
        "tamamlandi, diterima, selesai, 納品済, 入荷済, 已收货, 已完成, مستلم",
        "open": "open, confirmed, new, processing, toship, pending, salesorder, offen, bestatigt, "
        "abierto, pendiente, confirmado, aberto, pendente, ouvert, encours, acik, beklemede, "
        "onaylandi, terbuka, diproses, 受注, 未出荷, 未发货, 已确认, مفتوح, معلق",
        "shipped": "shipped, delivered, closed, complete, completed, invoiced, done, geliefert, "
        "erledigt, enviado, entregado, entregue, faturado, livre, facture, teslimedildi, dikirim, "
        "selesai, 出荷済, 納品済, 已发货, 已完成, مكتمل",
        "started": "started, inprogress, wip, running, pcnf, gestartet, inarbeit, iniciado, encurso, "
        "emandamento, enproduccion, encours, uretimde, basladi, berjalan, 製造中, 着手, 生产中",
        "done": "done, finished, closed, complete, completed, teco, dlv, fertig, abgeschlossen, "
        "terminado, concluido, finalizado, termine, bitti, tamamlandi, selesai, 完了, 已完成",
        "cancelled": "cancelled, canceled, void, storniert, cancelado, anulado, annule, iptal, "
        "dibatalkan, batal, キャンセル, 取消, 已取消, ملغى",
    }
)

# What the words in a column's name mean. A name is a combination of a few of these, in any language:
# "Fecha de llegada" and "Eingangsdatum" are DATE and ARRIVAL. A word listed twice has two meanings.
# Up to three letters are whole words, four begin one, longer ones are found inside ("Lieferdatum").
MEANINGS: Final = _spread(
    {
        "CODE": "code, id, no, nr, num, number, key, ref, codigo, clave, numero, nummer, kod, kodu, kode, nomor, "
        "numer, codice, номер, код, コード, 番号, 编码, 编号, 号, كود, رمز, رقم, n",
        "NAME": "name, title, desc, description, bezeichnung, beschreibung, kurztext, nombre, nome, nom, "
        "nazwa, opis, descripcion, descricao, descrizione, designation, intitule, razon social, "
        "razao social, raison sociale, ragione sociale, ad, adi, unvan, isim, aciklama, nama, deskripsi, "
        "naam, omschrijving, наименование, название, 名称, 名, اسم, نام, maktx, txz01, short text",
        "PRODUCT": "product, item, sku, material, article, part no, part number, artikel, stock code, "
        "producto, articulo, produto, prodotto, articolo, reference, urun, malzeme, stok kodu, produk, "
        "barang, towar, produkt, indeks, товар, номенклатура, материал, артикул, 品目, 品番, 品名, 商品, "
        "製品, 物料, 产品, صنف, منتج, matnr, maktx, txz01",
        "COMPONENT": "component, child, raw material, ingredient, komponente, insumo, materia prima, "
        "composant, componente, bilesen, hammadde, komponen, bahan baku, skladnik, surowiec, компонент, "
        "сырье, 部品, 構成品目, 子品目, 组件, 子件, 原料, مكون, idnrk",
        "SUPPLIER": "supplier, vendor, lieferant, kreditor, proveedor, fornecedor, fornitore, fournisseur, "
        "tedarikci, satici, cari, pemasok, dostawca, dostawcy, leverancier, поставщик, party, 仕入先, "
        "供应商, مورد, lifnr",
        "CUSTOMER": "customer, client, sold to, kunde, debitor, auftraggeber, cliente, musteri, cari, "
        "pelanggan, klient, klant, покупатель, клиент, заказчик, party, buyer, 得意先, 顧客, 客户, عميل, "
        "kunnr",
        "SITE": "warehouse, site, plant, location, whs, depot, store, godown, ship to, ship from, lager, "
        "werk, almacen, bodega, planta, centro, deposito, armazem, filial, entrepot, magasin, magazzino, "
        "ambar, depo, gudang, pabrik, magazyn, magazijn, склад, 倉庫, 工場, 拠点, 仓库, 工厂, مخزن, "
        "مستودع, werks, dwerk",
        # Inside a site. Read as one only where nothing better is there.
        "SHELF": "storage location, warehouse location, subinventory, sub inventory, locator, bin, shelf, "
        "lagerort, lagerplatz, ubicacion, emplacement, ubicazione, lgort",
        "ORDER": "order, po, so, mo, wo, voucher, document, bestell, auftrag, beleg, pedido, orden, ordem, "
        "commande, ordine, siparis, emri, pesanan, spk, zamowien, zlecen, заказ, 発注, 受注, 注文, 伝票, "
        "製造指図, 订单, 工单, أمر, طلب, ebeln, vbeln, aufnr",
        "PURCHASE": "purchase, purchasing, buying, po, einkauf, bestell, compra, achat, acquisto, satinalma, pembelian, "
        "zakup, inkoop, закуп, поставщику, 発注, 采购, شراء, ebeln",
        "SALE": "sales, so, verkauf, kundenauftrag, auftrag, venta, venda, vente, vendita, satis, "
        "penjualan, sprzedaz, verkoop, продаж, покупателя, 受注, 销售, بيع, vbeln",
        "PRODUCTION": "production, manufactur, work order, mo, wo, fertigung, produktion, produccion, "
        "producao, fabricacion, fabrication, produzione, uretim, is emri, produksi, spk, produkcj, "
        "zlecen, productie, производств, 製造, 生产, 工单, إنتاج, aufnr",
        "LINE": "line, item, sr, position, pos, posicion, linea, linha, ligne, partida, riga, satir, kalem, "
        "baris, pozycja, regel, строка, 明細, 行, سطر, بند, ebelp, posnr",
        "QUANTITY": "quantity, qty, menge, cantidad, quantidade, qtd, qtde, quantite, qte, quantita, "
        "miktar, jumlah, kuantitas, ilosc, aantal, hoeveelheid, количество, кол во, 数量, 数, كمية, "
        "مقدار, kwmeng, psmng",
        "STOCK": "stock, on hand, balance, inventory, bestand, vorrat, frei verwendbar, existencia, saldo, "
        "estoque, giacenza, stok, zapas, stan magazynowy, voorraad, остаток, запас, 在庫, 库存, رصيد, "
        "مخزون, labst",
        "SAFETY": "safety, reorder, sicherheit, mindestbestand, seguridad, seguranca, securite, sicurezza, "
        "emniyet, pengaman, bezpieczenstwa, veiligheid, страховой, 安全, أمان, eisbe",
        "MINIMUM": "minimum, moq, min, mindest, minimo, minima, minimal, asgari, минимал, 最小, 最低, "
        "حد الأدنى, bstmi, minbm",
        "AVAILABLE": "available, capacity, lieferbar, verfugbar, kapazitat, disponible, disponivel, "
        "disponibile, capacidad, capacidade, capacite, mevcut, kapasite, tersedia, kapasitas, dostepna, "
        "dostepne, beschikbaar, доступн, 供給可能, 生産能力, 可供, 产能, متاح",
        "UNIT": "unit, uom, einheit, me, bme, vme, unidad, unidade, um, unitaria, unitario, unite, unitaire, "
        "unita, birim, satuan, jednostka, j m, jm, eenheid, единица, ед изм, 単位, 单位, 単価, 单价, وحدة, "
        "اکائی, meins, vrkme",
        "DATE": "date, datum, termin, fecha, data, tarih, tanggal, дата, срок, 日期, 日, 期, 納期, تاريخ, "
        "eindt, vdatu, edatu",
        "ARRIVAL": "arrival, eta, receipt, eingang, llegada, chegada, arrivee, arrivo, varis, tiba, "
        "kedatangan, przyjazd, aankomst, прибыти, поступлени, 入荷, 到货, 到着, وصول, eindt",
        "DELIVERY": "deliver, shipment, liefer, entrega, livraison, consegna, teslim, termin "
        "tarihi, kirim, dostaw, realizacji, levering, поставк, отгрузк, доставк, 納期, 納入, 出荷, 交货, "
        "تسليم, توريد, vdatu",
        "DISPATCH": "ship date, shipping date, shipping, dispatch, goods issue, versand, despacho, expedition, "
        "spedizione, sevk tarihi, pengiriman",
        "EXPECTED": "expected, scheduled, confirmed, prevista, previsto, prevue, estimated, beklenen, oczekiwan, "
        "verwacht, ожидаем, 予定, 预计, متوقع",
        "DUE": "due, promise, promised, required, need by, requested, wunsch, prometida, compromiso, "
        "promise, promesse, jatuh tempo, obiecan, требуем, 希望, 要求, موعد",
        "ORIGINAL": "original, statistic, initial, ursprung, inicial, ilk tarih, awal, pierwotn, 当初, 原, "
        "slfdt",
        "RECEIVED": "received, geliefert, wareneingang, recibid, recebid, recu, ricevut, gelen, "
        "teslim alinan, diterima, przyjet, ontvangen, получено, 入荷済, 受入, 已收, مستلم, wemng",
        "SHIPPED": "delivered, shipped, geliefert, entregad, entregue, livre, consegnat, teslim edilen, "
        "sevk edilen, terkirim, wydan, geleverd, отгружено, 出荷済, 已发, مسلمة",
        "STATUS": "status, state, zustand, estado, estatus, situacao, statut, stato, durum, stan zamowienia, "
        "статус, состояние, 状態, 状況, ステータス, 状态, حالة, حالت",
        "PORT": "port, pod, hafen, puerto, porto, liman, pelabuhan, haven, порт, 港, ميناء, بندرگاہ",
        "CARRIER": "carrier, forwarder, transporter, spedit, frachtfuhrer, transportista, transportadora, "
        "transporteur, vettore, nakliyeci, tasiyici, kurir, ekspedisi, przewoznik, vervoerder, "
        "перевозчик, 運送会社, 船会社, 承运人, ناقل",
        "PRICE": "price, rate, preis, precio, preco, prix, prezzo, fiyat, harga, cena, prijs, цена, 単価, "
        "价格, 单价, 价, سعر, قیمت, netpr",
        "PER": "price unit, preiseinheit, price per quantity, peinh",
        "COST": "cost, freight, kosten, costo, custo, cout, maliyet, biaya, koszt, стоимость, コスト, 費, "
        "成本, تكلفة",
        "VALUE": "value, amount, total, wert, importe, valor, montant, importo, tutar, nilai, wartosc, "
        "waarde, сумма, 金額, 金额, مبلغ, netwr",
        "CURRENCY": "currency, curr, wahrung, waehrung, moneda, moeda, devise, valuta, para birimi, doviz, "
        "mata uang, waluta, валюта, 通貨, 币种, 货币, عملة, کرنسی, waers",
        "TRANSFER": "transfer, transit, freight, umlager, transport, traspaso, traslado, nakliye, przesuniec, "
        "verplaatsing, перемещени, 移動, 移送, 転送, 调拨, نقل",
        "DAYS": "day, days, tage, tagen, dias, giorni, jours, gun, gunu, sure, suresi, hari, dni, dagen, "
        "дней, дни, 日数, 天数, 天, أيام, يوم, 每日, 日",
        "TIME": "time, zeit, dauer, plazo, prazo, tiempo, tempo, delai, sure, suresi, waktu, lama, czas, "
        "tijd, время, リードタイム, 周期, 提前期, مدة",
        "LEAD": "lead time, lieferzeit, wiederbeschaffung, temin, waktu tunggu, リードタイム, 交货周期, "
        "提前期, مدة التوريد, plifz, aplfz",
        "PENALTY": "penalty, liquidated, ld, vertragsstrafe, ponale, penalizacion, penalidad, multa, "
        "penalite, penale, ceza, denda, kara, boete, штраф, пеня, 損害金, 违约金, غرامة",
        "CANCELLATION": "cancel, storno, cancelacion, annulation, annullamento, iptal, pembatalan, anulowan, "
        "annulering, отмен, キャンセル, 取消, إلغاء",
        "LOT": "lot, batch, charge, lote, lotto, parti, partij, partia, партия, ロット, 批次, 批号, دفعة, "
        "charg",
        "BOX": "box, carton, case, karton, caja, caixa, colis, scatola, koli, kutu, dus, doos, коробк, 箱, "
        "ケース, 装箱, صندوق",
        "PALLET": "pallet, palet, palette, palete, паллет, パレット, 托盘, 每托, منصة",
        "MULTIPLE": "multiple, sold in, pack size, lot size, verpackungseinheit, multiplo, paket ici, "
        "kelipatan, wielokrotnosc, veelvoud, кратность, 発注単位, 倍数, bstrf",
        "BASE": "base, batch size, basis, yield, output, hasil, 基準, 基本, bmeng",
        "MADE": "made, produced, completed, gemeldet, producid, produzid, produit, uretilen, diproduksi, "
        "wykonan, gemaakt, выпущено, 完成数, 已完工",
        "START": "start, begin, beginn, inicio, debut, inizio, baslangic, baslama, mulai, rozpoczec, начал, "
        "開始, 着手, 开始, بدء, gstrp",
        "END": "end, finish, completion, ende, fin, fim, termino, fine, bitis, selesai, zakonczen, einde, "
        "окончан, 完了, 終了, 完成, 结束, انتهاء, gltrp",
        "MACHINE": "work center, work centre, workcenter, machine, workstation, production line, resource, "
        "arbeitsplatz, maschine, anlage, fertigungslinie, puesto de trabajo, maquina, recurso, "
        "centro de trabajo, linea de produccion, centro de trabalho, posto de trabalho, "
        "linha de producao, poste de travail, poste de charge, ligne de production, centro di lavoro, "
        "macchina, is merkezi, makine, tezgah, mesin, stasiun kerja, pusat kerja, gniazdo, "
        "stanowisko robocze, maszyna, werkplek, рабочий центр, оборудование, станок, 作業区, 機械, 設備, "
        "工作中心, 机器, 设备, مركز العمل, آلة, مشین, arbpl",
        "PARALLEL": "parallel, at the same time, simultaneous, number of machines, no of machines, "
        "number of capacities, anzahl, machines, maquinas, 台数",
        "RECIPE": "bom, bill of material, bills of material, recipe, stuckliste, rezept, lista de materiales, "
        "nomenclature, distinta base, recete, receita",
        "RESERVED": "reserved, committed, allocated, reservation, reserviert, reservad, reserve, riservat, rezerve, "
        "zarezerwowan, gereserveerd, зарезервир, резерв, 引当, 预留, محجوز",
        # Columns that every export has and TRACER has no use for: knowing them keeps them out.
        "OTHER": "other, external, site, route, routing, info record, "
        "on order, to order, target, blocked, inspection, consignment, returns, returned, in transit, scrap, "
        "rejected, created, creation, changed, change date, modified, last update, updated, released, release date, "
        "ended, started, actual, posting date, entry date, type, indicator, billed, invoice, discount, tax, vat, "
        "charges, color, colour, gesperrt, erstellt, geandert, rabatt, steuer, mwst, rechnung, bloquead, cread, "
        "criad, descuento, desconto, impuesto, imposto, factura, fatura, bloque, cree le, remise, facture, sconto, "
        "bloccat, creato, fattura, iva, indirim, kdv, diskon, pajak, rabat, podatek, korting, btw, скидка, ндс",
        "SHORT": "short, alias, searchterm, suchbegriff, kurzname, corto, apelido, fantasia, kisa, 略称, "
        "简称, sortl",
    }
)

# Which combinations say that a column is this field, the clearest first. ``table.field`` where a
# table differs from the rest.
FIELDS: Final = _spread(
    {
        "products.code": "PRODUCT CODE, PRODUCT, CODE",
        "products.name": "PRODUCT NAME, NAME",
        "sites.code": "SITE CODE, SITE, CODE",
        "sites.name": "SITE NAME, NAME, SITE",
        "suppliers.code": "SUPPLIER CODE, SUPPLIER, CODE",
        "suppliers.name": "SUPPLIER NAME, NAME, SUPPLIER",
        "work_centers.code": "MACHINE CODE, MACHINE, CODE",
        "work_centers.name": "MACHINE NAME, NAME",
        "parallel": "PARALLEL, AVAILABLE QUANTITY, AVAILABLE, QUANTITY",
        "work_center": "MACHINE CODE, MACHINE",
        "other_name": "SHORT NAME, SHORT",
        "product": "PRODUCT CODE, PRODUCT, CODE, PRODUCT CODE ORDER",
        "product_name": "PRODUCT NAME, NAME",
        "component": "COMPONENT CODE, COMPONENT, COMPONENT PRODUCT CODE, COMPONENT PRODUCT",
        "component_name": "COMPONENT NAME, COMPONENT PRODUCT NAME",
        "unit": "UNIT, UNIT PRODUCT, UNIT QUANTITY, UNIT STOCK, PURCHASE UNIT, PURCHASE ORDER UNIT, SALE UNIT, "
        "UNIT BASE, UNIT PRICE",
        "box_contains": "BOX QUANTITY, BOX, BOX UNIT",
        "pallet_contains": "PALLET QUANTITY, PALLET, PALLET UNIT",
        "site": "SITE CODE, SITE, SITE DELIVERY, SHELF CODE, SHELF",
        "transfer_cost": "TRANSFER COST, TRANSFER COST UNIT, TRANSFER PRICE, TRANSFER UNIT, TRANSFER PRICE UNIT",
        "transfer_days": "TRANSFER DAYS, TRANSFER TIME, TRANSFER TIME DAYS",
        "lot": "LOT CODE, LOT",
        "stock.quantity": "STOCK QUANTITY, STOCK, QUANTITY, STOCK AVAILABLE, AVAILABLE QUANTITY, STOCK END",
        "quantity": "QUANTITY, ORDER QUANTITY, PURCHASE ORDER QUANTITY, SALE ORDER QUANTITY, PURCHASE QUANTITY, "
        "COMPONENT QUANTITY, PRODUCTION QUANTITY",
        "recipes.quantity": "QUANTITY, COMPONENT QUANTITY, RECIPE QUANTITY, RECIPE COMPONENT QUANTITY",
        "received": "RECEIVED QUANTITY, RECEIVED",
        "delivered": "SHIPPED QUANTITY, SHIPPED",
        "safety_stock": "SAFETY STOCK, SAFETY, MINIMUM STOCK",
        "purchase_orders.number": "PURCHASE ORDER CODE, PURCHASE ORDER, ORDER CODE, ORDER, DELIVERY CODE",
        "sales_orders.number": "SALE ORDER CODE, SALE ORDER, ORDER CODE, ORDER",
        "production_orders.number": "PRODUCTION ORDER CODE, PRODUCTION ORDER, ORDER CODE, ORDER, PRODUCTION CODE",
        "reservations.quantity": "RESERVED QUANTITY, RESERVED, QUANTITY",
        "reservations.number": "SALE ORDER CODE, SALE ORDER, ORDER CODE, ORDER",
        "line": "LINE CODE, LINE",
        "supplier": "SUPPLIER CODE, SUPPLIER",
        "supplier_name": "SUPPLIER NAME, SUPPLIER",
        "customer": "CUSTOMER CODE, CUSTOMER",
        "customer_name": "CUSTOMER NAME, CUSTOMER, NAME",
        "arrives": "ARRIVAL DATE, EXPECTED ARRIVAL DATE, EXPECTED ARRIVAL, ARRIVAL, DELIVERY DATE, "
        "EXPECTED DELIVERY DATE, EXPECTED DATE, DUE DATE, DUE DELIVERY DATE, DUE, DATE",
        "promised": "ORIGINAL DATE, ORIGINAL ARRIVAL DATE, ORIGINAL DELIVERY DATE, DUE ARRIVAL DATE, "
        "DUE ARRIVAL, ORIGINAL ARRIVAL, ORIGINAL DELIVERY, ORIGINAL, DUE DELIVERY DATE, DUE DATE",
        "due": "DUE DATE, DUE DELIVERY DATE, DELIVERY DATE, DUE DELIVERY, EXPECTED DELIVERY DATE, DUE, DATE, "
        "ARRIVAL DATE, EXPECTED ARRIVAL DATE, DISPATCH DATE, EXPECTED DISPATCH DATE, DISPATCH",
        "status": "STATUS, LINE STATUS, ORDER STATUS",
        "port": "PORT, PORT ARRIVAL, PORT CODE",
        "carrier": "CARRIER, CARRIER CODE, CARRIER NAME",
        "price": "PRICE, PRICE UNIT, COST UNIT, PURCHASE PRICE, SUPPLIER PRICE, PURCHASE PRICE UNIT, COST",
        "value": "VALUE, LINE VALUE, VALUE CURRENCY",
        "cancellation_fee": "CANCELLATION COST, CANCELLATION, CANCELLATION PENALTY",
        "currency": "CURRENCY, CURRENCY CODE",
        "penalty": "PENALTY DAYS, PENALTY, PENALTY DATE DAYS",
        "price_for": "PER, PER QUANTITY, PRICE UNIT QUANTITY, PRICE QUANTITY, PURCHASE PRICE QUANTITY, PRICE BASE",
        "lead_time": "LEAD, LEAD DAYS, LEAD TIME, LEAD TIME DAYS, DELIVERY TIME, DELIVERY DAYS, "
        "DELIVERY TIME DAYS, TIME DAYS, TIME",
        "available": "AVAILABLE QUANTITY, AVAILABLE",
        "minimum": "MINIMUM ORDER QUANTITY, MINIMUM ORDER, MINIMUM QUANTITY, MINIMUM, "
        "MINIMUM PURCHASE ORDER QUANTITY",
        "sold_in": "MULTIPLE, MULTIPLE ORDER, MULTIPLE PURCHASE, MULTIPLE QUANTITY",
        "makes": "BASE QUANTITY, BASE",
        "made": "MADE QUANTITY, MADE, RECEIVED QUANTITY, RECEIVED",
        "starts": "START DATE, START, EXPECTED START DATE, START PRODUCTION DATE",
        "ends": "END DATE, END, EXPECTED END DATE, END PRODUCTION DATE",
        "days": "DAYS, PRODUCTION DAYS, PRODUCTION TIME, LEAD, LEAD DAYS, LEAD TIME",
        "cost": "PRODUCTION COST, PRODUCTION COST UNIT, COST UNIT, COST",
    }
)
