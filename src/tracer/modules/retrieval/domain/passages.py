"""Passages: citable pieces of evidence, and how several rankings of them become one."""

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID, uuid5

from tracer.shared.identifiers import EvidenceId

MAX_PASSAGE_CHARACTERS: Final = 700
_RRF_K: Final = 60  # the constant of the original RRF paper; ranks matter, scores do not


@dataclass(frozen=True, slots=True)
class Passage:
    id: UUID
    document_id: EvidenceId
    ordinal: int
    source_name: str
    title: str
    text: str
    received_at: datetime


def split(text: str) -> tuple[str, ...]:
    """Paragraphs, joined while they are short and cut at a sentence or word when too long."""
    pieces: list[str] = []
    current = ""
    for paragraph in (" ".join(p.split()) for p in text.split("\n")):
        if not paragraph:
            continue
        while len(paragraph) > MAX_PASSAGE_CHARACTERS:
            cut = paragraph.rfind(". ", 0, MAX_PASSAGE_CHARACTERS) + 1
            cut = cut or paragraph.rfind(" ", 0, MAX_PASSAGE_CHARACTERS)
            cut = cut if cut > 0 else MAX_PASSAGE_CHARACTERS
            head, paragraph = paragraph[:cut].strip(), paragraph[cut:].strip()
            if current:
                pieces.append(current)
                current = ""
            pieces.append(head)
        if len(current) + len(paragraph) + 1 > MAX_PASSAGE_CHARACTERS:
            pieces.append(current)
            current = paragraph
        else:
            current = f"{current}\n{paragraph}" if current else paragraph
    if current:
        pieces.append(current)
    return tuple(pieces)


def passage_id(document_id: EvidenceId, ordinal: int) -> UUID:
    """Derived, so indexing the same document twice writes the same rows."""
    return uuid5(document_id.value, str(ordinal))


def fuse[T: Hashable](rankings: Sequence[Sequence[T]]) -> list[T]:
    """Reciprocal rank fusion. Full-text, similarity and graph scores are not comparable;
    their orderings are. O(total length)."""
    scores: dict[T, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1 / (_RRF_K + rank)
    return sorted(scores, key=lambda item: -scores[item])
