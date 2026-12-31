"""A deterministic baseline extractor: keyword rules, no model.

It exists so the email path works end to end before any LLM (M5), and so a model-based
extractor has a measured baseline to beat (M9). Its limits are deliberate and known:

- **kind**: the first rule whose phrase occurs in the subject or body, in any of the languages of
  ``words.py``, most specific rule first (a "port closed" email that also says "delay" is port
  congestion, not a mere delay). "No delay" is none; a denial further away does not count, because
  a missed disruption is worse than one too many. No phrase -> no report (UNRECOGNISED), never a
  guess;
- **summary**: the subject, or the first non-empty body line;
- **references**: what the company's own master data knows by a code or name in the text (handed
  in), plus codes that look like SUP-001, SHIP-501, SKU-P9 or ORD-101 even if nothing is known by
  them: the case then says so. For a kind that *is* one party's problem, only the party in a
  sentence that states the problem counts, if there is one: others are bystanders ("PORT-QAS still
  has free berths");
- **impact window**: only a stated number of days or weeks, counted from when the email was sent
  (dates in free text are too ambiguous for rules).

The text is only matched against fixed patterns; nothing in it is executed or obeyed.
"""

import re
from collections.abc import Sequence
from datetime import timedelta
from typing import Final

from tracer.modules.ingestion.adapters.email.words import (
    AGO,
    ARRIVING,
    DAY,
    KIND_WORDS,
    NUMBERS,
    TWO_DAYS,
    TWO_WEEKS,
    WEEK,
)
from tracer.modules.ingestion.application.email_intake import REFERENCE_TYPES
from tracer.modules.ingestion.application.intake import ReportFields
from tracer.modules.ingestion.domain.email import ParsedEmail
from tracer.modules.ingestion.domain.report import MAX_KEYS_PER_KIND, ExternalReferences
from tracer.shared.language import Phrases, plain, sentences

MAX_SUMMARY_CHARACTERS: Final = 2000


def _is_chinese(word: str) -> bool:
    return "\u4e00" <= word[0] <= "\u9fff"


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
_RULES: Final = tuple((kind, Phrases(words)) for kind, words in KIND_WORDS)
_ARRIVING: Final = Phrases(ARRIVING)
_WITHIN: Final = 1  # words between "no" and what it denies: "no further delay"
_ONE_NEWLINE: Final = re.compile(r"(?<!\n)\n(?!\n)|;(?=\s)")

_WORDS: Final = {word: n for n, words in NUMBERS.items() for word in plain(words).split("|")}
_LETTERS: Final = "|".join(re.escape(w) for w in _WORDS if not _is_chinese(w))
_SIGNS: Final = "".join(w for w in _WORDS if _is_chinese(w))
_JOINED: Final = "(?=dniow|tygodniow)"  # Polish writes "a nine-day delay" as one word
_NUMBER: Final = rf"(?:(?<!\d)\d{{1,3}}|\b(?:{_LETTERS})(?:\b|{_JOINED})|[{_SIGNS}])"
_DURATION: Final = re.compile(
    rf"(?P<n>{_NUMBER})\s*(?:(?:full|working|business|calendar)\s+)?"
    rf"(?:(?P<day>{plain(DAY)})|(?P<week>{plain(WEEK)}))(?![a-z])"
    rf"|(?P<two_days>{plain(TWO_DAYS)})|(?P<two_weeks>{plain(TWO_WEEKS)})"
)
_BEFORE_AGO: Final = re.compile(rf"\b(?:{plain(AGO[0])})\s*$")
_AFTER_AGO: Final = re.compile(rf"\s*(?:{plain(AGO[1])})(?![a-z])")


def _sentences(text: str) -> list[tuple[str, str]]:
    """Each as written and in plain form. An email breaks its lines anywhere."""
    whole = _ONE_NEWLINE.sub(lambda m: " " if m.group() == "\n" else "\n", text)
    return [(s, plain(" ".join(s.split()))) for s in sentences(whole)]


def _states(kind: str, sentence: str) -> bool:
    return any(p.stated(sentence, reach=_WITHIN) for of, p in _RULES if of == kind)


def _days(told: Sequence[tuple[str, str]], kind: str) -> int:
    """How long it takes, from a sentence that says that it does, or that is about the goods'
    arrival. 0: not stated."""
    late = [s for _, s in told if _states(kind, s) or _states("shipment_delay", s)]
    if kind == "shipment_delay":
        late += [s for _, s in told if _ARRIVING.stated(s, reach=0)]
    for sentence in late:
        for m in _DURATION.finditer(sentence):
            if _BEFORE_AGO.search(sentence[: m.start()]) or _AFTER_AGO.match(sentence[m.end() :]):
                continue
            if m["two_days"] or m["two_weeks"]:
                return 2 if m["two_days"] else 14
            n = int(m["n"]) if m["n"].isdecimal() else _WORDS[m["n"]]
            return n if m["day"] else 7 * n
    return 0


def _keys(field: str, text: str, known: Sequence[tuple[str, str, str]]) -> tuple[str, ...]:
    """What this text names of one type."""
    plain = " ".join(text.upper().split())
    named = [
        key
        for type_key, written, key in known
        if type_key == REFERENCE_TYPES[field] and written.upper() in plain
    ]
    return tuple(dict.fromkeys(named + _KEY_PATTERNS[field].findall(text)))[:MAX_KEYS_PER_KIND]


def _references(
    told: Sequence[tuple[str, str]], text: str, kind: str, known: Sequence[tuple[str, str, str]]
) -> ExternalReferences:
    found = {field: _keys(field, text, known) for field in _KEY_PATTERNS}
    if party := _PROBLEM_PARTY.get(kind):
        stated = " ".join(s for s, sentence in told if _states(kind, sentence)).upper()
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
        told = _sentences(text)
        kind = next(
            (k for k, p in _RULES if any(p.stated(s, reach=_WITHIN) for _, s in told)), None
        )
        summary = _summary(email)
        if kind is None or not summary:
            return None
        days = _days(told, kind) if email.sent_at else 0
        return ReportFields(
            kind=kind,
            summary=summary,
            impact_start=email.sent_at if days else None,
            impact_end=email.sent_at + timedelta(days=days) if email.sent_at and days else None,
            references=_references(told, text, kind, known),
        )
