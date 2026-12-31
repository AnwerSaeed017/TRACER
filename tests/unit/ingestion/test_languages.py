# ruff: noqa: E501, RUF001 -- one email per line reads better; other scripts are the point
"""Emails in the languages suppliers write in. The lists were tried on these while they were
written; what they are worth on others is measured with ``tests/evaluation/languages.py``."""

from datetime import timedelta

import pytest

from tests.support import T0
from tracer.modules.ingestion.adapters.email.keyword_extractor import KeywordDisruptionExtractor
from tracer.modules.ingestion.domain.email import ParsedEmail

extract = KeywordDisruptionExtractor().extract


def read(text: str) -> tuple[str | None, int | None]:
    subject, _, body = text.partition(" / ")
    report = extract(ParsedEmail(None, None, subject, T0, body, ()))
    if report is None:
        return None, None
    days = report.impact_end - T0 if report.impact_end else None
    return report.kind, days // timedelta(days=1) if days else None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Update / The goods are delayed by two weeks.", ("shipment_delay", 14)),
        ("Lieferung / Die Sendung SHIP-501 verspätet sich um sieben Tage.", ("shipment_delay", 7)),
        ("Hafen Hamburg / Der Containerhafen ist überlastet, Schiffe warten.", ("port_congestion", None)),
        ("Livraison / Votre livraison est reportée, comptez 3 semaines de retard.", ("shipment_delay", 21)),
        ("Qualité / Les pièces du lot 9 sont défectueuses.", ("quality_issue", None)),
        ("Envío / El envío se retrasará 6 días.", ("shipment_delay", 6)),
        ("Aviso / El puerto de Valencia está cerrado por la huelga.", ("port_congestion", None)),
        ("Consegna / La consegna è rinviata di 4 giorni.", ("shipment_delay", 4)),
        ("Avviso / Un incendio ha fermato lo stabilimento.", ("supplier_failure", None)),
        ("Entrega / A entrega está atrasada 5 dias.", ("shipment_delay", 5)),
        ("Aviso / Não temos stock: rutura de stock até março.", ("capacity_shortage", None)),
        ("Levering / De levering heeft een week vertraging.", ("shipment_delay", 7)),
        ("Bericht / Er is brand uitgebroken in onze fabriek.", ("supplier_failure", None)),
        ("Dostawa / Dostawa jest opóźniona o dwa tygodnie.", ("shipment_delay", 14)),
        ("Informacja / Firma ogłosiła upadłość.", ("supplier_failure", None)),
        ("Teslimat / Teslimat üç gün gecikecektir.", ("shipment_delay", 3)),
        ("Bildirim / Ürünler kusurlu çıktı.", ("quality_issue", None)),
        ("إشعار / ستتأخر الشحنة ٥ أيام.", ("shipment_delay", 5)),
        ("إشعار / تأخير لمدة أسبوعين", ("shipment_delay", 14)),
        ("إشعار / الميناء مغلق اليوم.", ("port_congestion", None)),
        ("通知 / 货物延误三天。", ("shipment_delay", 3)),
        ("通知 / 目前缺货，请等待。", ("capacity_shortage", None)),
        ("اطلاع / شپمنٹ ۳ دن کی تاخیر سے آئے گی۔", ("shipment_delay", 3)),
        ("Ittila / Shipment do hafte late ho gayi hai.", ("shipment_delay", 14)),
    ],
)  # fmt: skip
def test_what_is_reported_and_for_how_long(text: str, expected: tuple[str | None, int]) -> None:
    assert read(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Hello / The goods left without delay.",
        "Hello / Our newsletter: fire-retardant paint, now in blue.",
        "Hallo / Die Sendung ist ohne Verzögerung unterwegs, die Rechnung folgt.",
        "Bonjour / Tout est parti sans retard.",
        "Hola / No hay retraso.",
        "Ciao / Non ci sono ritardi.",
        "Olá / Tudo saiu sem atrasos.",
        "Hallo / Er is geen vertraging.",
        "Dzień dobry / Nie ma opóźnień.",
        "Merhaba / Gecikme yok.",
        "مرحبا / لا يوجد تأخير.",
        "你好 / 没有延误。",
        "السلام علیکم / کوئی تاخیر نہیں ہے۔",
    ],
)
def test_no_delay_is_no_disruption(text: str) -> None:
    assert read(text) == (None, None)


@pytest.mark.parametrize(
    "text",
    [
        # A denial of something else, or further away, does not make a delay harmless.
        "Notice / The goods will not arrive on Friday because of a delay.",
        "Hinweis / Die Ware kommt nicht pünktlich, Verspätung drei Tage.",
    ],
)
def test_a_missed_disruption_is_worse_than_one_too_many(text: str) -> None:
    assert read(text)[0] == "shipment_delay"


def test_how_long_ago_it_happened_is_not_how_long_it_takes() -> None:
    assert read("Info / Der Zug hatte vor 3 Tagen eine Verspätung.") == ("shipment_delay", None)
    assert read("Info / The delay was reported 3 days ago.") == ("shipment_delay", None)
