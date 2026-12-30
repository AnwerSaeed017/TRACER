"""Identity value objects for graph nodes.

Three different things, kept apart on purpose:
- ``GraphNodeId``: TRACER's canonical identity of an entity;
- ``ExternalIdentifier``: what one source system calls it (scoped further by tenant and entity
  type when stored: SAP's ``SUP-001`` at tenant A is not SAP's ``SUP-001`` at tenant B);
- ``Alias``: a name people use for it. Evidence for resolution, never proof of identity.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from tracer.shared.errors import BusinessRuleError, InvalidValueError
from tracer.shared.guards import require_text, require_utc
from tracer.shared.identifiers import EntityId, EvidenceId, UserId

SOURCE_SYSTEM: Final = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,59}$")
MAX_EXTERNAL_KEY_LENGTH: Final = 128
MAX_ALIAS_LENGTH: Final = 300
# NFKC and case folding can lengthen text (one "ß" becomes "ss";
# one Arabic ligature becomes 18 characters), so the stored comparison form has its own bound.
MAX_NORMALIZED_ALIAS_LENGTH: Final = 300
MAX_REASON_LENGTH: Final = 1000
_WORD_CATEGORIES: Final = frozenset("LNM")  # Unicode major categories: letter, number, mark


class GraphNodeId(EntityId):
    __slots__ = ()


class IdentifierTakenError(BusinessRuleError):
    """This (tenant, source system, entity type, key) already identifies a node."""

    def __init__(self, type_key: str, identifiers: Iterable["ExternalIdentifier"]) -> None:
        listed = ", ".join(sorted(str(i) for i in identifiers))
        super().__init__(f"{type_key} identifier already assigned to another node ({listed})")


@dataclass(frozen=True, slots=True)
class ExternalIdentifier:
    """``external_key`` as known in ``source_system`` (e.g. "sap", "procurement-portal")."""

    source_system: str
    external_key: str

    def __post_init__(self) -> None:
        if not isinstance(self.source_system, str) or not SOURCE_SYSTEM.fullmatch(
            self.source_system
        ):
            raise InvalidValueError(
                f"source system {self.source_system!r}: use 2-60 of a-z 0-9 . _ - "
                "(lowercase, starting with a letter or digit)"
            )
        object.__setattr__(
            self,
            "external_key",
            require_text(self.external_key, "external_key", max_length=MAX_EXTERNAL_KEY_LENGTH),
        )

    def __str__(self) -> str:
        return f"{self.source_system}:{self.external_key}"


def normalize_alias(text: str) -> str:
    """Comparison form of a name: Unicode-normalised, case-folded, punctuation and spacing
    collapsed. "ACME Ltd." and "acme  ltd" compare equal; they are still only *candidates*.

    This is a stored contract, not a helper: the result is persisted and looked up, so changing
    it (or the Unicode data it depends on; Python 3.12 ships Unicode 15.0.0) would silently stop
    old aliases from matching. A change needs a migration that re-normalises every stored alias;
    tests pin the current behaviour and the Unicode version.

    Rules: NFKC, then case folding; letters (L*), digits (N*) and combining marks (M*) are kept;
    every other character (punctuation, symbols, spaces) separates words; runs of separators
    collapse to one space. Marks are kept because in many scripts they are letters (Devanagari
    and Thai vowel signs, Arabic harakat): dropping them would split words and make different
    names collide. Accents are not stripped either ("Müller" is not "Muller"): looser matching
    is entity resolution (M3.5), not normalisation.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    kept = "".join(c if unicodedata.category(c)[0] in _WORD_CATEGORIES else " " for c in folded)
    return " ".join(kept.split())


@dataclass(frozen=True, slots=True)
class Alias:
    text: str
    normalized: str = field(init=False, compare=False)

    def __post_init__(self) -> None:
        text = require_text(self.text, "alias", max_length=MAX_ALIAS_LENGTH)
        normalized = normalize_alias(text)
        if not any(unicodedata.category(c)[0] in "LN" for c in normalized):
            raise InvalidValueError("an alias needs at least one letter or digit")
        if len(normalized) > MAX_NORMALIZED_ALIAS_LENGTH:
            raise InvalidValueError(
                f"alias is too long once normalised for comparison "
                f"(at most {MAX_NORMALIZED_ALIAS_LENGTH} characters)"
            )
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "normalized", normalized)


@dataclass(frozen=True, slots=True)
class MergeRecord:
    """One merge of this node into another: who, when, why, on what evidence; and its reversal."""

    sequence: int
    survivor_id: GraphNodeId
    merged_by: UserId
    reason: str
    evidence_ids: frozenset[EvidenceId]
    merged_at: datetime
    reversed_by: UserId | None = None
    reversal_reason: str | None = None
    reversed_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise InvalidValueError("merge sequence starts at 1")
        object.__setattr__(
            self, "reason", require_text(self.reason, "reason", max_length=MAX_REASON_LENGTH)
        )
        object.__setattr__(self, "merged_at", require_utc(self.merged_at, "merged_at"))
        reversal = (self.reversed_by, self.reversal_reason, self.reversed_at)
        if any(v is None for v in reversal) and any(v is not None for v in reversal):
            raise InvalidValueError("a reversal records who, why and when, or nothing")
        if self.reversed_at is not None:
            object.__setattr__(self, "reversed_at", require_utc(self.reversed_at, "reversed_at"))

    @property
    def reversed(self) -> bool:
        return self.reversed_at is not None
