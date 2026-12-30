from hypothesis import given
from hypothesis import strategies as st

from tracer.modules.retrieval.domain.passages import MAX_PASSAGE_CHARACTERS, fuse, split


@given(st.text(max_size=5000))
def test_splitting_loses_no_words_and_respects_the_limit(text: str) -> None:
    pieces = split(text)
    assert all(0 < len(p) <= MAX_PASSAGE_CHARACTERS for p in pieces)
    assert "".join("".join(pieces).split()) == "".join(text.split())


def test_short_paragraphs_share_a_passage_and_long_ones_break_at_a_sentence() -> None:
    assert split("one\n\ntwo") == ("one\ntwo",)
    sentence = "The vessel is late. "
    first, *_ = split(sentence * 100)
    assert first.endswith("late.")


def test_fusion_rewards_agreement_between_rankings() -> None:
    assert fuse([["a", "b", "c"], ["b", "d"], ["b"]])[0] == "b"
    assert fuse([["a"], [], []]) == ["a"]
