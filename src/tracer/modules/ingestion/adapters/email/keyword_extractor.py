"""A deterministic baseline extractor: keyword rules, no model.

It exists so the email path works end to end before any LLM (M5), and so a model-based
extractor has a measured baseline to beat (M9). Its limits are deliberate and known:

- **kind**: the first rule whose phrase occurs in the subject or body, most specific rule
  first (a "port closed" email that also says "delay" is port congestion, not a mere delay);
  no phrase -> no report (UNRECOGNISED), never a guess;
- **summary**: the subject, or the first non-empty body line;
- **references**: what the company's own master data knows by a code or name in the text (handed
  in), plus codes that look like SUP-001, SHIP-501, SKU-P9 or ORD-101 even if nothing is known by
  them: the case then says so. For a kind that *is* one party's problem, only the party in a
  sentence that states the problem counts, if there is one: others are bystanders ("PORT-QAS still
  has free berths");
- **impact window**: only a stated number of days, counted from when the email was sent (dates in
  free text are too ambiguous for rules).

The text is only matched against fixed patterns; nothing in it is executed or obeyed.
"""

import re
from collections.abc import Sequence
from datetime import timedelta
from typing import Final

from tracer.modules.ingestion.application.email_intake import REFERENCE_TYPES
from tracer.modules.ingestion.application.intake import ReportFields
from tracer.modules.ingestion.domain.email import ParsedEmail
from tracer.modules.ingestion.domain.report import MAX_KEYS_PER_KIND, ExternalReferences

MAX_SUMMARY_CHARACTERS: Final = 2000

# (kind, phrases): most specific first. Kinds are supply_chain DisruptionKind values; a test
# pins that every kind here is one the consumer accepts.
KIND_RULES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("quality_issue", ("quality issue", "defect", "recall", "contaminat", "failed inspection")),
    (
        "supplier_failure",
        (
            "force majeure",
            "bankrupt",
            "insolven",
            "factory fire",
            "plant shutdown",
            "cannot fulfil",
            "cannot fulfill",
            "unable to fulfil",
            "unable to fulfill",
        ),
    ),
    ("port_congestion", ("port congestion", "port closed", "port closure", "congestion at")),
    (
        "capacity_shortage",
        ("capacity shortage", "out of stock", "shortage", "insufficient capacity"),
    ),
    (
        "shipment_delay",
        ("delayed", "delay", "postponed", "rescheduled", "running late", "late delivery"),
    ),
)

_KEY_PATTERNS: Final = {
    "suppliers": re.compile(r"\bSUP-[A-Z0-9]{1,20}\b"),
    "shipments": re.compile(r"\bSHIP-[A-Z0-9]{1,20}\b"),
    "products": re.compile(r"\bSKU-[A-Z0-9]{1,20}\b"),
    "customer_orders": re.compile(r"\bORD-[A-Z0-9]{1,20}\b"),
    "ports": re.compile(r"\bPORT-[A-Z0-9]{1,20}\b"),
    "carriers": re.compile(r"\bCAR-[A-Z0-9]{1,20}\b"),
    "facilities": re.compile(r"\bWH-[A-Z0-9]{1,20}\b"),
}
# The kinds that are one party's problem, and where that party is named.
_PROBLEM_PARTY: Final = {
    "supplier_failure": "suppliers",
    "capacity_shortage": "suppliers",
    "port_congestion": "ports",
}
_SENTENCE_END: Final = re.compile(r"[.!?;](?=\s|$)|\n\s*\n")
# "delayed by 7 days", "a delay of about 10 days": the only duration worth guessing from text.
_DELAY: Final = re.compile(
    r"\b(?:by|of|for)\s+(?:about\s+|approximately\s+|at least\s+)?(\d{1,3})\s+days?\b", re.I
)


def _kind(text: str) -> str | None:
    lowered = text.lower()
    for kind, phrases in KIND_RULES:
        if any(phrase in lowered for phrase in phrases):
            return kind
    return None


def _keys(field: str, text: str, known: Sequence[tuple[str, str, str]]) -> tuple[str, ...]:
    """What this text names of one type."""
    plain = " ".join(text.upper().split())
    named = [
        key
        for type_key, written, key in known
        if type_key == REFERENCE_TYPES[field] and written.upper() in plain
    ]
    return tuple(dict.fromkeys(named + _KEY_PATTERNS[field].findall(text)))[:MAX_KEYS_PER_KIND]


def _references(text: str, kind: str, known: Sequence[tuple[str, str, str]]) -> ExternalReferences:
    found = {field: _keys(field, text, known) for field in _KEY_PATTERNS}
    if party := _PROBLEM_PARTY.get(kind):
        phrases = dict(KIND_RULES)[kind]
        sentences = (" ".join(s.lower().split()) for s in _SENTENCE_END.split(text))
        stated = " ".join(s for s in sentences if any(p in s for p in phrases)).upper()
        found[party] = _keys(party, stated, known) or found[party]
    return ExternalReferences(**found)


def _summary(email: ParsedEmail) -> str:
    if email.subject.strip():
        return email.subject.strip()[:MAX_SUMMARY_CHARACTERS]
    first_line = next((line.strip() for line in email.body_text.splitlines() if line.strip()), "")
    return first_line[:MAX_SUMMARY_CHARACTERS]


class KeywordDisruptionExtractor:
    def extract(
        self, email: ParsedEmail, known: Sequence[tuple[str, str, str]] = ()
    ) -> ReportFields | None:
        text = email.readable_text
        kind = _kind(text)
        summary = _summary(email)
        if kind is None or not summary:
            return None
        stated = _DELAY.search(text)
        days = int(stated.group(1)) if stated and email.sent_at else 0
        return ReportFields(
            kind=kind,
            summary=summary,
            impact_start=email.sent_at if days else None,
            impact_end=email.sent_at + timedelta(days=days) if email.sent_at and days else None,
            references=_references(text, kind, known),
        )
