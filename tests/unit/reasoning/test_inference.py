"""Abduction and induction: they must find what is there, and admit what is not."""

from datetime import timedelta

import pytest

from tests.support import T0
from tracer.modules.reasoning.domain.abduction import (
    Observation,
    Verdict,
    diagnose,
    shared_factor,
)
from tracer.modules.reasoning.domain.causes import CAUSES, SIGNALS, UNKNOWN
from tracer.modules.reasoning.domain.induction import (
    Experience,
    PatternStatus,
    find_patterns,
    fisher_greater,
    wilson_floor,
)
from tracer.shared.errors import InvalidValueError


def saw(
    signal: str, *, present: bool = True, confidence: float = 1.0, at: str = "e1"
) -> Observation:
    return Observation(
        signal=signal, present=present, confidence=confidence, evidence_id=at, quote="..."
    )


def test_strong_evidence_supports_one_cause_and_names_its_evidence() -> None:
    found = diagnose("shipment_delay", [saw("strike_mentioned"), saw("late_share_port")])
    assert found.verdict is Verdict.SUPPORTED
    assert found.cause == "labour_dispute"
    assert {o.signal for o in found.hypotheses[0].supported_by} == {
        "strike_mentioned",
        "late_share_port",
    }
    assert found.next_question is None


def test_without_evidence_the_answer_is_unknown_and_a_question() -> None:
    found = diagnose("port_congestion", [])
    assert found.verdict is Verdict.UNDETERMINED
    assert found.cause == UNKNOWN
    assert found.next_question


def test_conflicting_evidence_is_not_forced_into_a_verdict() -> None:
    found = diagnose("shipment_delay", [saw("customs_mentioned"), saw("carrier_problem")])
    assert found.verdict is Verdict.UNDETERMINED


def test_the_same_signal_in_many_messages_counts_once() -> None:
    once = diagnose("other", [saw("weather_reported")])
    forwarded = diagnose("other", [saw("weather_reported", at=f"e{i}") for i in range(9)])
    assert forwarded.hypotheses[0].probability == once.hypotheses[0].probability


def test_a_denied_signal_weakens_its_cause() -> None:
    before = {h.cause: h.probability for h in diagnose("port_congestion", []).hypotheses}
    after = diagnose("port_congestion", [saw("congestion_reported", present=False)])
    congestion = next(h for h in after.hypotheses if h.cause == "port_congestion")
    assert congestion.probability < before["port_congestion"]
    assert congestion.weakened_by


def test_a_factor_every_shipment_shares_explains_nothing() -> None:
    late = {"a": True, "b": True, "c": False, "d": False}
    assert shared_factor(late, [["a", "b"], ["c", "d"]])
    assert not shared_factor(late, [["a", "b", "c", "d"]])
    assert not shared_factor({"a": True, "c": False}, [["a"]])  # one late shipment is no pattern


def test_the_catalogue_is_consistent() -> None:
    causes, signals = {c.key for c in CAUSES}, {s.key for s in SIGNALS}
    assert len(causes) == len(CAUSES)
    assert len(signals) == len(SIGNALS)
    assert {c for s in SIGNALS for c in s.odds} == causes
    assert all(s.keywords or s.structural for s in SIGNALS)
    with pytest.raises(InvalidValueError):
        saw("made_up")


def experiences(
    n: int, action: str, wins: int, *, start: int = 0, context: str = "kind:x"
) -> list[Experience]:
    return [
        Experience(
            happened_at=T0 + timedelta(days=start + i * 3),
            context=frozenset({context}),
            actions=frozenset({action}),
            succeeded=i % n < wins,
        )
        for i in range(n)
    ]


def test_three_lucky_wins_are_not_a_rule() -> None:
    assert find_patterns(experiences(3, "expedite", 3)) == ()
    assert 0.5 < wilson_floor(3, 3) < 0.55


def test_a_real_difference_is_supported_and_noise_is_not() -> None:
    good = experiences(30, "expedite", 30)
    bad = experiences(30, "wait", 0, start=1)
    found = {p.action: p for p in find_patterns([*good, *bad])}
    assert found["expedite"].status is PatternStatus.SUPPORTED
    assert found["expedite"].holds_out_of_sample
    assert found["wait"].status is PatternStatus.CANDIDATE
    same = {p.action: p for p in find_patterns(
        [*experiences(20, "a", 10), *experiences(20, "b", 10, start=1)]
    )}  # fmt: skip
    assert all(p.status is PatternStatus.CANDIDATE for p in same.values())


def test_fisher_matches_the_textbook_tea_tasting() -> None:
    assert fisher_greater(4, 0, 0, 4) == pytest.approx(1 / 70)
    assert fisher_greater(3, 1, 1, 3) == pytest.approx(17 / 70)
