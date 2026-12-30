"""Reading *signals* (facts a cause would make us see) out of evidence.

Whoever reads the text, a rule or a model, may only report catalogue signals and must quote the
words it relied on. Weighing them is abduction's job, in code.
"""

import re
from collections.abc import Sequence
from typing import Final, Protocol

from tracer.modules.orchestration.application.situation import Situation
from tracer.modules.reasoning.domain.abduction import Observation, shared_factor
from tracer.modules.reasoning.domain.causes import SIGNALS
from tracer.modules.retrieval.domain.passages import Passage

GRAPH_EVIDENCE: Final = "knowledge-graph"
_SENTENCE: Final = re.compile(r"[^.!?\n]+[.!?]?")
_NEGATED: Final = re.compile(
    r"\b(no|not|never|without|none|denies|denied|isn't|wasn't|aren't|ruled out|unaffected by)\b"
    r"(?:\W+\w+){0,4}\W*$",
    re.I,
)
_WORDS: Final = tuple(
    (s.key, re.compile("|".join(rf"\b{re.escape(k)}" for k in s.keywords), re.I))
    for s in SIGNALS
    if s.keywords
)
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
_PIECE: Final = re.compile(r".+?(?:[.!?](?=\s|<|$)|\n|$)\s*", re.DOTALL)


def without_instructions(text: str) -> tuple[str, tuple[str, ...]]:
    """The text without sentences addressed to software, and those sentences."""
    kept: list[str] = []
    withheld: list[str] = []
    for piece in _PIECE.findall(text):
        (withheld if _TO_SOFTWARE.search(piece) else kept).append(piece)
    return "".join(kept).strip() if withheld else text, tuple(w.strip() for w in withheld)


class SignalReader(Protocol):
    async def read(self, passages: Sequence[Passage]) -> tuple[Observation, ...]: ...


class KeywordSignalReader:
    """Deterministic: the default, the fallback, and what a model has to beat."""

    async def read(self, passages: Sequence[Passage]) -> tuple[Observation, ...]:
        found = []
        for passage in passages:
            for sentence in _SENTENCE.findall(passage.text):
                for signal, words in _WORDS:
                    if hits := list(words.finditer(sentence)):
                        found.append(
                            Observation(
                                signal=signal,
                                # One denied mention denies the sentence: "The union denied
                                # rumours of a strike".
                                present=not any(
                                    _NEGATED.search(sentence[: hit.start()]) for hit in hits
                                ),
                                evidence_id=str(passage.document_id),
                                quote=sentence.strip(),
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
