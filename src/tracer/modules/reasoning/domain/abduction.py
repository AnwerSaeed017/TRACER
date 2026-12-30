"""Abduction: from what was observed to the cause that explains it best, or an honest "unknown".

A model (or the keyword reader) may only report *signals*, each with a quote. This code decides:

    score(cause) = log prior + sum over observed signals of confidence * log odds(signal | cause)

The scores are normalised together with an UNKNOWN cause, so evidence that fits nothing in the
catalogue does not get forced onto the least bad cause. A diagnosis is SUPPORTED only when the
leader is probable *and* clearly ahead; otherwise the answer is UNDETERMINED plus the question
whose answer is expected to reduce the uncertainty most.

Signals about the same underlying event are correlated (naive Bayes over-counts them), so each
signal counts once however many passages mention it, and probabilities are capped.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from tracer.modules.reasoning.domain.causes import CAUSES, SIGNALS, UNKNOWN, Cause, Signal
from tracer.shared.errors import InvalidValueError

MIN_PROBABILITY: Final = 0.6
MIN_LEAD: Final = 0.25
MAX_PROBABILITY: Final = 0.95  # expert-set odds never justify certainty
UNKNOWN_PRIOR: Final = 1.5


class Verdict(StrEnum):
    SUPPORTED = "supported"
    UNDETERMINED = "undetermined"


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation:
    """One signal, seen (or checked and found absent) in one piece of evidence."""

    signal: str
    present: bool = True
    confidence: float = 1.0
    evidence_id: str
    quote: str

    def __post_init__(self) -> None:
        if self.signal not in _SIGNALS:
            raise InvalidValueError(f"unknown signal {self.signal!r}")
        if not 0 < self.confidence <= 1:
            raise InvalidValueError("confidence must be above 0 and at most 1")


@dataclass(frozen=True, slots=True, kw_only=True)
class Hypothesis:
    cause: str
    label: str
    probability: float
    supported_by: tuple[Observation, ...]
    weakened_by: tuple[Observation, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Diagnosis:
    verdict: Verdict
    hypotheses: tuple[Hypothesis, ...]  # most probable first; includes UNKNOWN
    next_question: str | None  # what to find out when undetermined

    @property
    def cause(self) -> str:
        return self.hypotheses[0].cause if self.verdict is Verdict.SUPPORTED else UNKNOWN


def diagnose(kind: str, observations: Iterable[Observation]) -> Diagnosis:
    strongest: dict[str, Observation] = {}
    for observation in observations:
        best = strongest.get(observation.signal)
        # Something seen anywhere outweighs a source that merely does not mention it.
        if best is None or (observation.present, observation.confidence) > (
            best.present,
            best.confidence,
        ):
            strongest[observation.signal] = observation
    seen = tuple(strongest.values())
    probabilities = _posterior(kind, {o.signal: (o.present, o.confidence) for o in seen})

    hypotheses = [
        Hypothesis(
            cause=key,
            label=_LABELS[key],
            probability=round(min(p, MAX_PROBABILITY), 4),
            supported_by=tuple(o for o in seen if _weight(o, key) > 0),
            weakened_by=tuple(o for o in seen if _weight(o, key) < 0),
        )
        for key, p in probabilities.items()
    ]
    hypotheses.sort(key=lambda h: (-h.probability, h.cause))
    first, second = hypotheses[0], hypotheses[1]
    supported = (
        first.cause != UNKNOWN
        and first.probability >= MIN_PROBABILITY
        and first.probability - second.probability >= MIN_LEAD
        and bool(first.supported_by)  # a prior alone is not an explanation
    )
    return Diagnosis(
        verdict=Verdict.SUPPORTED if supported else Verdict.UNDETERMINED,
        hypotheses=tuple(hypotheses),
        next_question=None if supported else _next_question(kind, strongest),
    )


def shared_factor(late: Mapping[str, bool], members: Iterable[Sequence[str]]) -> bool:
    """Do the late shipments have one port (carrier, supplier) in common that the punctual ones
    mostly do not? ``late`` says which shipments are late; ``members`` lists, per factor, its
    shipments. This is a contrast, not a path: a factor every shipment shares explains nothing."""
    late_ones = {s for s, is_late in late.items() if is_late}
    on_time = late.keys() - late_ones
    if len(late_ones) < 2 or not on_time:
        return False
    return any(
        late_ones <= set(group) and len(on_time & set(group)) * 2 <= len(on_time)
        for group in members
    )


# ------------------------------------------------------------------- probabilities

_SIGNALS: Final[Mapping[str, Signal]] = {s.key: s for s in SIGNALS}
_CAUSES: Final[Mapping[str, Cause]] = {c.key: c for c in CAUSES}
_LABELS: Final[Mapping[str, str]] = {c.key: c.label for c in CAUSES} | {
    UNKNOWN: "Something else (not in the catalogue)"
}


def _chance(signal: Signal, cause: str) -> float:
    """P(signal is seen | cause)."""
    return min(0.9, signal.base_rate * signal.odds.get(cause, 1.0))


def _weight(observation: Observation, cause: str) -> float:
    """How far an observation moves a cause, against a world where the cause is something else."""
    signal = _SIGNALS[observation.signal]
    here, elsewhere = _chance(signal, cause), signal.base_rate
    if not observation.present:
        here, elsewhere = 1 - here, 1 - elsewhere
    return observation.confidence * math.log(here / elsewhere)


def _posterior(kind: str, seen: Mapping[str, tuple[bool, float]]) -> dict[str, float]:
    scores = {}
    for key in (*_CAUSES, UNKNOWN):
        prior = (
            UNKNOWN_PRIOR
            if key == UNKNOWN
            else _CAUSES[key].prior.get(kind, _CAUSES[key].prior[""])
        )
        scores[key] = math.log(prior) + sum(
            _weight(
                Observation(
                    signal=signal, present=present, confidence=confidence, evidence_id="", quote=""
                ),
                key,
            )
            for signal, (present, confidence) in seen.items()
        )
    top = max(scores.values())
    weights = {k: math.exp(s - top) for k, s in scores.items()}
    total = sum(weights.values())
    return {k: w / total for k, w in weights.items()}


def _entropy(probabilities: Mapping[str, float]) -> float:
    return -sum(p * math.log(p) for p in probabilities.values() if p > 0)


def _next_question(kind: str, seen: Mapping[str, Observation]) -> str | None:
    """The unanswered question with the greatest expected information gain."""
    known = {k: (o.present, o.confidence) for k, o in seen.items()}
    now = _posterior(kind, known)
    best: tuple[float, str] | None = None
    for signal in SIGNALS:
        if signal.key in known or signal.structural:
            continue
        yes = sum(p * _chance(signal, cause) for cause, p in now.items())
        expected = yes * _entropy(_posterior(kind, known | {signal.key: (True, 1.0)})) + (
            1 - yes
        ) * _entropy(_posterior(kind, known | {signal.key: (False, 1.0)}))
        gain = _entropy(now) - expected
        if best is None or gain > best[0]:
            best = (gain, signal.question)
    return None if best is None else best[1]
