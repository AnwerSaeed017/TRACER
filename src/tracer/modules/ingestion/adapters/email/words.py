# ruff: noqa: E501, RUF001 -- one line per language reads better; other scripts are the point
"""What people write when something goes wrong, in the languages suppliers write in.

One line per language, in the notation of ``tracer.shared.language``: English, German, French,
Spanish, Italian, Portuguese, Dutch, Polish, Turkish, Arabic, Chinese, Urdu (also in Latin
letters). A language is added by adding its lines. What no line recognises is shown to a person as
an unread email; it is never guessed.
"""

from typing import Final

# (kind, phrases): most specific first. Kinds are supply_chain DisruptionKind values; a test
# pins that every kind here is one the consumer accepts.
# The same kind may come twice: words that decide at once, and words that decide only if nothing
# more definite is said.
KIND_WORDS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("shipment_delay", (  # a vehicle is "defect" too, and that is no quality issue
        "truck/lorry/vessel/ship & broke down/breakdown",
        "lkw/lastwagen/laster/fahrzeug/transporter/schiff & panne/defekt/ausgefallen/liegen geblieben/liegengeblieben/motorschaden",
        "camion/véhicule/navire & panne/avarie/immobilisé",
        "camión/vehículo/buque/barco & averi/avería/descompu/fallo mecánico",
        "camion/mezzo/veicolo/nave & guast/avaria/panne",
        "camião/caminhão/veículo/navio & avari/quebr/pane/problema mecânico",
        "vrachtwagen/truck/voertuig/schip & pech/defect/kapot/storing/panne",
        "ciężarów/pojazd/statek/statku/samochód & awari/zepsu/uster",
        "kamyon/tır|/araç/araci/gemi & arıza/bozul",
        "شاحنة/الشاحنة/مركبة/سفينة/السفينة & عطل/تعطل",
        "卡车/货车/车辆/运输车/船舶 & 故障/抛锚",
        "ٹرک/گاڑی/جہاز & خراب", "truck/gaari/gari & kharab",
    )),
    ("quality_issue", (
        "quality issue", "*defect", "recall", "*contaminat", "failed inspection",
        "qualitätsmangel", "qualitätsproblem", "mangelhaft", "mängel fest", "fehlerhaft", "ware/teil/artikel/charge/produkt & defekt", "nicht & spezifikation/vorgaben/anforderungen", "rückruf", "verunreinig", "prüfung nicht bestanden", "ausschussware",
        "défaut", "défectueu", "non conforme", "non-conform", "ne & spécification/exigences/cahier des charges", "problème de qualité", "contaminé", "rappel de lot", "rappel de produit",
        "defectuos", "defecto en", "defectos", "no cumple/no conforme/no se ajusta & especifica/requisito/norma/calidad", "no conforme", "problema de calidad", "contaminad", "no superó la inspección", "rechazad & inspección",
        "difett", "problema di qualità", "non conform", "non & specific", "non ha superato", "richiamo del prodotto",
        "defeituos", "defeito", "não & especifica", "não conforme", "problema de qualidade", "reprovad", "fora da especificação",
        "gebreken", "defecte", "kwaliteitsprobleem", "voldoen niet aan", "niet & specificatie", "afgekeurd", "terugroep", "verontreinig", "voldoet niet aan",
        "wadliw", "wada|", "wady|", "wadę|", "nie spełnia & specyfikac/wymag/norm", "niezgodn", "problem z jakością", "problemy z jakością", "zanieczyszcz", "skażon",
        "kusurlu", "ayıplı", "hatalı", "üretim hatası", "spesifikasyon/şartname/standart & uygun değil/karşılam/uymuyor/uygun olma", "kalite sorun", "kalite problem", "geri çağır", "kontrolden geçemedi",
        "عيب", "عيوب", "معيب", "مشكلة جودة", "مشكلة في الجودة", "غير مطابق", "عدم مطابق", "المواصفات & لا تطابق/لا تستوفي/لا تتوافق/لا تلبي", "تلوث", "لم تجتز",
        "质量问题", "不合格", "不符合", "规格/标准 & 不符/未达/不满足/不达", "缺陷", "次品", "召回", "污染", "瑕疵",
        "ناقص", "نقائص", "معیار/تفصیلات/specification & پورا نہیں/مطابق نہیں/پر پورا", "خراب مال", "معیار کا مسئلہ", "کوالٹی & خراب", "kharab maal", "quality & kharab", "quality ka masla",
    )),
    ("supplier_failure", (
        "*bankrupt", "*insolven", "factory fire", "plant shutdown", "cannot fulfil", "unable to fulfil", "production/plant/factory & stopped/halted/suspended/stands still/standing still/shut down",
        "zahlungsunfähig", "konkurs", "brand in", "großbrand", "werksbrand", "produktionsstillstand", "produktionsausfall", "produktion & eingestellt", "produktion steht", "können & nicht liefern", "nicht lieferfähig",
        "faillite", "redressement judiciaire", "liquidation judiciaire", "dépôt de bilan", "cessation de paiement", "insolvab", "incendie", "arrêt de production", "arrêt de la production", "usine & fermée", "en mesure de livrer", "en mesure de fournir",
        "quiebra", "suspensión de pagos", "concurso de acreedores", "incendio", "parada de producción", "producción & detenida", "producción & parada", "no podemos suministrar", "no podemos cumplir", "fábrica & cerrada", "planta & cerrada",
        "fallimento", "bancarotta", "concordato preventivo", "fermo produzione", "fermo della produzione", "produzione & ferma", "in grado di fornire", "in grado di consegnare", "stabilimento & chiuso",
        "falência", "recuperação judicial", "incêndio", "produção & parada", "fábrica & parada", "fábrica & fechada", "não conseguimos fornecer", "não conseguimos cumprir", "não podemos cumprir",
        "failliet", "faillissement", "surseance", "brand & fabriek/productie/bedrijf", "brand uitgebroken", "grote brand", "productiestop", "productie & stil", "kunnen & niet leveren", "fabriek & gesloten",
        "upadłoś", "bankru", "niewypłacaln", "pożar", "wstrzym & produkcj", "nie możemy zrealizować", "w stanie dostarczyć", "w stanie zrealizować",
        "iflas", "ödeme güçlüğü", "konkordato", "yangın", "üretim & durdu", "fabrika & kapan", "karşılayamıyoruz", "tedarik edemiyoruz", "teslim edemiyoruz",
        "افلاس", "اعسار", "معسر", "احتراق", "احترق", "حريق", "توقف الإنتاج", "توقف المصنع", "اغلاق المصنع", "لا يمكننا التوريد", "نتمكن من التوريد", "نتمكن من تنفيذ",
        "破产", "资不抵债", "无力偿债", "清算", "停产", "停工", "火灾", "工厂关闭", "无法供货", "无法交付", "无法履行",
        "دیوالیہ", "دیوالہ", "آگ لگ", "فیکٹری بند", "پیداوار بند", "پیداوار رک", "آرڈر پورا نہیں", "factory band", "aag lag", "production band", "order poora nahi", "diwaliya",
    )),
    ("port_congestion", (
        "port congestion", "port closed", "port closure", "congestion at",
        "*hafen & überlast/*stau|/gesperrt/geschlossen/schließ/überfüll",
        "port & saturé/fermé/fermeture/congestion/engorg/encombr",
        "puerto & congesti/cerrado/cierre/saturad/colaps",
        "porto & congestion/chiuso/chiusura/intasat/saturo",
        "porto & fechad/fechament/encerrad/encerrament/congesti/lotado",
        "haven & congestie/gesloten/sluiting/opstopping/verstopt/overvol",
        "port|/portu|/porcie & zatłocz/zatłoczen/zamknię/zator/tłok/przeciąż",
        "liman & yoğunlu/sıkışık/tıkanık/kapat/kapal/kapanm",
        "ميناء & ازدحام/تكدس/اغلاق/مغلق/اكتظاظ",
        "港 & 拥堵/堵塞/关闭/封闭/停止作业", "压港", "封港",
        "بندرگاہ & رش|/بھیڑ/بند", "port & rush|", "port band",
    )),
    ("capacity_shortage", (
        "capacity shortage", "out of stock", "*shortage", "insufficient capacity",
        "lieferengpass", "engpass", "*engpässe", "nicht auf lager", "nicht vorrätig", "nicht verfügbar", "ausverkauft", "materialmangel", "rohstoffmangel", "mangel an", "*knappheit", "verknappung",
        "pénurie", "rupture", "plus en stock", "indisponib", "capacité insuffisante", "manque de matière",
        "escasez", "sin existencias", "fuera de stock", "sin stock", "no disponible", "no tenemos existencias", "agotad", "falta de stock", "desabastec", "capacidad insuficiente",
        "carenza", "scarsità", "esaurit", "non disponibile", "fuori stock", "capacità insufficiente",
        "escassez", "sem estoque", "fora de estoque", "esgotament", "indisponív", "sem stock", "esgotad", "falta de material", "ruptura de stock", "rutura de stock",
        "tekort", "schaarste", "niet op voorraad", "niet leverbaar", "niet beschikbaar", "uitverkocht", "onvoldoende capaciteit",
        "niedobór", "niedobor", "brak towaru", "brak surowc", "braki", "niedostępn", "brak na stanie", "brak w magazynie", "wyprzedan",
        "stok & yok|/yoktur/kalmadı/bulunmuyor/bulunmamakta/mevcut değil", "stoklarımız tüken", "tükendi", "kıtlı", "kapasite & yetersiz", "tedarik sıkıntı",
        "نقص في", "نقص حاد", "نقصا", "النقص", "شح|", "نفد", "نفاد", "غير متوفر", "غير متاح",
        "缺货", "短缺", "断货", "无货", "没有库存", "供应紧张", "库存不足", "产能不足", "供应不足", "紧缺",
        "قلت ہے/کی قلت/شدید قلت", "کی کمی", "اسٹاک/سٹاک & ختم/نہیں", "دستیاب نہیں", "stock & khatam/nahi",
    )),
    ("shipment_delay", (
        "*delayed", "*delay", "*postponed", "*rescheduled", "running late", "late delivery",
        "later than planned", "later than expected", "later than agreed", "later than scheduled", "days later", "weeks later",
        "verspät", "verzöger", "*verzug|", "später als geplant", "tage später", "wochen später", "verschoben", "verschieb",
        "retard|", "retards|", "retardé", "reporté", "repoussé", "décalé", "différé",
        "retras", "demora", "aplazad", "pospuest", "posterga", "llegará tarde",
        "ritard", "posticipat", "rinviat",
        "atraso", "atrasad", "atrasar", "adiad", "adiament", "posterga",
        "vertraging", "vertraagd", "dagen later", "weken later", "verschuift", "verschoven", "later dan gepland", "uitgesteld", "te laat",
        "opóźni", "spóźni", "przesunięt",
        "gecik", "ertelen", "ertelendi", "rötar", "gün sonra", "hafta sonra",
        "تأخير", "تأخر", "تتأخر", "متأخر", "تأجيل",
        "延迟", "延误", "推迟", "延期", "晚到", "滞后", "将晚", "计划晚", "晚于", "推后",
        "تاخیر", "دیر سے", "لیٹ ہو", "takheer", "late ho|", "late hai|", "late pohnch",
    )),
    ("supplier_failure", (  # said of a storm and of a strike as well
        "force majeure", "höhere gewalt", "höherer gewalt", "fuerza mayor", "forza maggiore", "força maior",
        "overmacht", "siła wyższa", "siły wyższej", "mücbir sebep", "قوة قاهرة", "القوة القاهرة", "不可抗力", "ناگہانی آفت",
    )),
)  # fmt: skip

DAY: Final = r"days?|(?:arbeits|werk|kalender)?tagen?|tag|jours?|dias?|giorn[oi]|dagen|dag|werkdagen|dni|dzien|dniow\w+|gun(?:luk)?|ایام|یوما?|天|个?工作日|دن|din|roz"  # fmt: skip
WEEK: Final = r"weeks?|wochen?|semaines?|semanas?|settiman[ae]|weken|tydzien|tygodni[ea]?|tygodniow\w+|hafta(?:lik)?|hafte|اسبوعا?|اسابیع|周|个?星期|هفت[هے]"  # fmt: skip
# A number written as a word: a duration is seldom longer than that.
NUMBERS: Final = {
    1: "one|a|eine|einen|une|un|una|um|uma|een|jeden|bir|一|ایک|ek",
    2: "two|zwei|deux|dos|due|dois|duas|twee|dwa|dwie|dwu|iki|两|二|دو|do",
    3: "three|drei|trois|tres|tre|drie|trzy|uc|ثلاثه|三|تین|teen",
    4: "four|vier|quatre|cuatro|quattro|quatro|cztery|cztero|dort|اربعه|四|چار|char",
    5: "five|funf|cinq|cinco|cinque|vijf|piec|piecio|bes|خمسه|五|پانچ|panch",
    6: "six|sechs|seis|sei|zes|szesc|szescio|alti|سته|六",
    7: "seven|sieben|sept|siete|sette|sete|zeven|siedem|siedmio|yedi|سبعه|七|سات",
    8: "eight|acht|huit|ocho|otto|oito|osiem|osmio|sekiz|ثمانیه|八|آٹه",
    9: "nine|neun|neuf|nueve|nove|negen|dziewiec|dziewiecio|dokuz|تسعه|九|نو|nau",
    10: "ten|zehn|dix|diez|dieci|dez|tien|dziesiec|dziesiecio|on|عشره|十|دس|das",
}
TWO_DAYS: Final = "یومین"  # Arabic has a form of its own for two
TWO_WEEKS: Final = "اسبوعین"
# A duration may stand in a sentence of its own: "The goods arrive two weeks later."
ARRIVING: Final = (
    "arriv/deliver/ship/goods", "ankunft/ankommen/liefer/sendung/ware", "livr/arriv/expédi", "entrega/envío/llega/embarque",
    "consegn/arriv/spedi", "entreg/chega/envio/carga", "lever/aankomst/zending", "dostaw/dotrze/przesył/towar",
    "teslim/sevkiyat/ulaş/varış", "شحنة/تسليم/وصول/تصل", "交付/到货/送达/货物/抵达", "مال/ڈیلیوری/شپمنٹ/پہنچ", "maal/shipment/delivery",
)  # fmt: skip
AGO: Final = (
    r"vor|il y a|hace|ha|قبل|منذ",
    r"ago|fa|geleden|temu|once|前|پهلے|pehle",
)  # before it, after it
