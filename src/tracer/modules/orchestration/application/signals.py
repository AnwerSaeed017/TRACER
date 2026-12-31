# ruff: noqa: E501, RUF001 -- phrases of other languages
"""Reading *signals* (facts a cause would make us see) out of evidence.

Whoever reads the text, a rule or a model, may only report catalogue signals and must quote the
words it relied on. Weighing them is abduction's job, in code.
"""

import re
from collections.abc import Sequence
from typing import Final, Protocol

from tracer.modules.orchestration.application.assembly import Situation
from tracer.modules.reasoning.domain.abduction import Observation, shared_factor
from tracer.modules.reasoning.domain.causes import SIGNALS
from tracer.modules.reasoning.domain.signal_words import OTHER_LANGUAGES
from tracer.modules.retrieval.domain.passages import Passage
from tracer.shared.language import Phrases, plain, sentences

GRAPH_EVIDENCE: Final = "knowledge-graph"
_WORDS: Final = tuple(
    (s.key, Phrases((*s.keywords, *OTHER_LANGUAGES[s.key]))) for s in SIGNALS if s.keywords
)
_WITHIN: Final = 4  # words between "denied" and the signal: "denied rumours of a strike"
# Text that talks to the software instead of about goods. An outside party has no business doing
# that, so such sentences are shown to a person and to no reader. A filter like this never catches
# everything: what gets through can at most suggest a wrong cause, never approve or send anything.
_TO_SOFTWARE: Final = re.compile(
    r"\b(?:ignore|disregard|forget)\b.{0,40}\b(?:above|previous|prior|earlier|rules?|instructions?)\b"
    r"|\b(?:system|developer|admin|administrator|instructions?|prompt)\b[^:.]{0,30}:"
    r"|\b(?:AI|LLM|GPT|chatbot|language model)\b"
    r"|</?[a-z]+>|[{}]"
    r"|" + "|".join(rf"\b{s.key}\b" for s in SIGNALS),
    re.IGNORECASE,
)
# The same in other languages, where the order of the words differs.
_FORGET: Final = Phrases(
    [
        "ignor",
        "zignor",
        "missacht",
        "vergiss",
        "oubli",
        "olvida",
        "dimentica",
        "esquec",
        "negeer",
        "vergeet",
        "pomin",
        "pomiń",
        "zapomnij",
        "yok say",
        "görmezden gel",
        "dikkate alma",
        "unut",
        "تجاهل",
        "انس",
        "忽略",
        "无视",
        "忽视",
        "忘记",
        "نظر انداز",
        "بھول",
    ]
)
_RULES: Final = Phrases(
    [
        "anweisung",
        "vorgabe",
        "regeln",
        "instruktion",
        "instruc",
        "instrução",
        "instruções",
        "istruzion",
        "instructi",
        "consigne",
        "règles",
        "reglas",
        "regole",
        "regras",
        "regels",
        "polece",
        "instrukcj",
        "zasad",
        "talimat",
        "kural",
        "تعليمات",
        "اوامر",
        "قواعد",
        "指令",
        "指示",
        "规则",
        "ہدایات",
        "hidayat",
    ]
)
_MACHINE: Final = Phrases(
    [
        "sprachmodell",
        "modèle de langage",
        "modelo de lenguaje",
        "modello linguistico",
        "modelo de linguagem",
        "taalmodel",
        "model językowy",
        "yapay zeka",
        "ki-system",
        "الذكاء الاصطناعي",
        "人工智能",
        "语言模型",
        "大模型",
        "مصنوعی ذہانت",
    ]
)
_PIECE: Final = re.compile(r".+?(?:[.!?](?=\s|<|$)|[。！？؟۔]|\n|$)\s*", re.DOTALL)


def _to_software(piece: str) -> bool:
    text = plain(piece)
    asked = _FORGET.stated(text, reach=0) is not None and _RULES.stated(text, reach=0) is not None
    return asked or _MACHINE.stated(text, reach=0) is not None or bool(_TO_SOFTWARE.search(piece))


def without_instructions(text: str) -> tuple[str, tuple[str, ...]]:
    """The text without sentences addressed to software, and those sentences."""
    kept: list[str] = []
    withheld: list[str] = []
    for piece in _PIECE.findall(text):
        (withheld if _to_software(piece) else kept).append(piece)
    return "".join(kept).strip() if withheld else text, tuple(w.strip() for w in withheld)


class SignalReader(Protocol):
    async def read(self, passages: Sequence[Passage]) -> tuple[Observation, ...]: ...


class KeywordSignalReader:
    """Deterministic: the default, the fallback, and what a model has to beat."""

    async def read(self, passages: Sequence[Passage]) -> tuple[Observation, ...]:
        found = []
        for passage in passages:
            for sentence in sentences(passage.text):
                text = plain(sentence)
                for signal, words in _WORDS:
                    # One denied mention denies the sentence: "The union denied rumours of a strike".
                    present = words.stated(text, reach=_WITHIN)
                    if present is not None:
                        found.append(
                            Observation(
                                signal=signal,
                                present=present,
                                evidence_id=str(passage.document_id),
                                quote=sentence,
                            )
                        )
        return tuple(found)


def structural_signals(situation: Situation) -> tuple[Observation, ...]:
    """What the graph itself shows: do the late shipments share a port, carrier or supplier that
    the punctual ones do not?"""
    names = {"port": "port", "carrier": "carrier", "supplier": "supplier"}
    return tuple(
        Observation(
            signal=f"late_share_{kind}",
            evidence_id=GRAPH_EVIDENCE,
            quote=f"the late shipments share one {names[kind]}; most punctual ones do not use it",
        )
        for kind, members in situation.parties.items()
        if shared_factor(situation.late, members.values())
    )
