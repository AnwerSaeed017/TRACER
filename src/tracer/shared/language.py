# ruff: noqa: E501, RUF001, RUF002 -- letters of other scripts are the point
"""Finding phrases in text written in any language, by rules.

    plain("Verspätung")  ->  "verspatung"        plain("٧ أيام")  ->  "7 ايام"

Texts and phrases are compared in this plain form: without case, accents and the variants in which
Arabic and Urdu keyboards write one letter. Lists of phrases use three signs:

    *streik         also inside a longer word (Hafenstreik)
    retard|         the word ends here (not "retardant")
    hafen & stau    both in one sentence
    lkw/laster & panne/defekt    either of these, and either of those

A phrase otherwise starts a word and may go on: "verzoger" finds "Verzögerung". Scripts that do not
separate words with spaces, or write "the" and "because of" onto the word, are searched anywhere.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from typing import Final

_LETTERS: Final = str.maketrans(
    {"ı": "i", "ł": "l", "ø": "o", "đ": "d", "ي": "ی", "ى": "ی", "ك": "ک", "ة": "ه", "ہ": "ه", "ھ": "ه", "’": "'"}
)  # fmt: skip
# "3.5 days" and "SHIP.501" do not end a sentence; Chinese puts no space after its full stop.
_SENTENCE: Final = re.compile(r"[^\n]+?(?:[.!?]+(?=\s|$)|[。！？؟۔।]|(?=\n)|$)")
_NO_SPACES: Final = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_ARABIC: Final = re.compile(r"[\u0600-\u06ff]")
_NEEDS_A_BOUNDARY: Final = 4  # a shorter Arabic word is found inside too many others

# What denies the word after it ...
_BEFORE: Final = (
    "no|not|never|without|none|denies|denied|isn't|wasn't|aren't|ruled out|unaffected by"
    "|kein|keine|keinen|keinem|keiner|keinerlei|nicht|ohne|nie"
    "|pas de|pas d'|pas|aucun|aucune|sans|ni|jamais"
    "|sin|no hay|ningun|ninguna|nunca"
    "|non|non ci sono|senza|nessun|nessuna|nessuno"
    "|nao|nao ha|sem|nenhum|nenhuma"
    "|geen|niet|zonder|nooit"
    "|brak|bez|nie ma|zadnych|zadnego|zadne"
    "|و?لا|و?لا یوجد|و?لا توجد|و?لم|و?لن|و?لیس|لیست|بدون|دون|بلا|بغیر"
    "|koi|baghair"
)
_BEFORE_CHINESE: Final = "没有|不存在|未|无"
# ... and the word before it (Turkish, Urdu, and a German way to say it).
_AFTER: Final = (
    "yok|yoktur|degil|degildir|olmadi|olmayacak|olmadan|bulunmuyor|bulunmamaktadir|yasanmadi"
    "|yasanmamistir|yasanmayacak|keine|keinen|نهیں|nahi|nahin"
)


def plain(text: str) -> str:
    apart = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    kept = "".join(c for c in apart if not unicodedata.combining(c))
    digits = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in kept)
    return digits.translate(_LETTERS)


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.findall(text) if s.strip()]


_DENIES: Final = rf"\b(?:{plain(_BEFORE)})\b"
_DENIED_BY_THE_END: Final = re.compile(
    rf"\w*(?: \w+){{0,2}} (?:{plain(_AFTER)})\b(?: \w+){{0,2}}\W*$"
)


class Phrases:
    def __init__(self, phrases: Iterable[str]) -> None:
        single, joint = [], []
        for phrase in phrases:
            parts = ["|".join(_pattern(p) for p in one.split("/")) for one in phrase.split(" & ")]
            if len(parts) == 1:
                single += parts
            else:
                joint.append([re.compile(p) for p in parts])
        self._single = re.compile("|".join(single) or r"(?!)")
        self._joint: Sequence[Sequence[re.Pattern[str]]] = joint

    def stated(self, sentence: str, *, reach: int) -> bool | None:
        """Is one of them said in this *plain* sentence? False: it is, and it is denied, by a word
        at most ``reach`` words before it. None: not mentioned."""
        found = [(m.start(), m.end()) for m in self._single.finditer(sentence)]
        for parts in self._joint:
            hits = [p.search(sentence) for p in parts]
            if all(hits):
                found += [(m.start(), m.end()) for m in hits[-1:] if m]
        if not found:
            return None
        return not any(_denied(sentence, start, end, reach) for start, end in found)


def _pattern(phrase: str) -> str:
    text = plain(phrase.strip("*|"))
    escaped = re.escape(text).replace(r"\ ", r"\s+")
    anywhere = phrase.startswith("*") or bool(
        _NO_SPACES.search(text) or (_ARABIC.search(text) and len(text) >= _NEEDS_A_BOUNDARY)
    )
    return ("" if anywhere else r"\b") + escaped + (r"\b" if phrase.endswith("|") else "")


def _denied(sentence: str, start: int, end: int, reach: int) -> bool:
    before, after = sentence[:start], sentence[end:]
    return bool(
        re.search(rf"{_DENIES}(?:\s+\w+){{0,{reach}}}\s*$", before)
        or re.search(rf"(?:{_BEFORE_CHINESE})\w{{0,{reach}}}$", before)
        or _DENIED_BY_THE_END.match(after)
    )
