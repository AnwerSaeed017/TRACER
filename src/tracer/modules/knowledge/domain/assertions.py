"""Assertions: what TRACER believes about how two entities are related, and why.

An assertion version is immutable and carries two independent time axes:

    valid_from / valid_to          when the fact holds in the world (None: unbounded)
    recorded_from / recorded_to    when TRACER believed this version (recorded_to None: now)

Changing a belief never edits a version. ``splice`` closes what the new statement overlaps and
keeps the rest: if "SUP-1 supplies P9 at 10 USD, always" is followed by "at 12 USD from 1 March",
the old price remains true until 1 March *and* the earlier belief stays queryable.

    before (one version)       |------------- 10 USD -------------->
    after  (two versions)      |--- 10 USD ---|------- 12 USD ------>
                                            1 March
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import frozen_properties
from tracer.modules.knowledge.domain.ontology import OntologyPackageId
from tracer.shared.errors import BusinessRuleError, InvalidValueError
from tracer.shared.guards import require_decimal, require_text, require_utc
from tracer.shared.identifiers import EntityId, EvidenceId, TenantId

MAX_EXCERPT_LENGTH: Final = 2000
MAX_REASON_LENGTH: Final = 1000


class AssertionId(EntityId):
    __slots__ = ()


class AssertionStatus(StrEnum):
    INFERRED = "inferred"  # proposed by a model or a rule; not reported by any source
    OBSERVED = "observed"  # stated by a source
    VERIFIED = "verified"  # confirmed by an authoritative system or person
    DISPUTED = "disputed"  # a source contradicts it; both sides are kept
    RETRACTED = "retracted"  # withdrawn: no longer believed, never deleted


# What reasoning may rely on by default. A disputed fact is shown, flagged, not hidden.
BELIEVED: Final = frozenset(AssertionStatus) - {AssertionStatus.RETRACTED}
# A weaker statement never overwrites a stronger one; it can only cast doubt on it. A disputed
# fact is as strong as a verified one here: only a verification settles a dispute.
_STRENGTH: Final = {
    AssertionStatus.RETRACTED: -1,
    AssertionStatus.INFERRED: 0,
    AssertionStatus.OBSERVED: 1,
    AssertionStatus.DISPUTED: 2,
    AssertionStatus.VERIFIED: 2,
}


class Stance(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"


@dataclass(frozen=True, slots=True)
class Evidence:
    source_id: EvidenceId  # the source document
    stance: Stance = Stance.SUPPORTS
    excerpt: str | None = None

    def __post_init__(self) -> None:
        if self.excerpt is not None:
            text = require_text(self.excerpt, "excerpt", max_length=MAX_EXCERPT_LENGTH)
            object.__setattr__(self, "excerpt", text)


@dataclass(frozen=True, slots=True, kw_only=True)
class Assertion:
    id: AssertionId
    tenant_id: TenantId
    relation_key: str
    source_id: GraphNodeId
    target_id: GraphNodeId
    properties: Mapping[str, Any]
    valid_from: datetime | None
    valid_to: datetime | None
    recorded_from: datetime
    recorded_to: datetime | None = None
    status: AssertionStatus
    confidence: Decimal | None = None
    validated_under: OntologyPackageId
    supersedes: AssertionId | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        for name in ("valid_from", "valid_to", "recorded_to"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, require_utc(value, name))
        object.__setattr__(self, "recorded_from", require_utc(self.recorded_from, "recorded_from"))
        if self.valid_from and self.valid_to and self.valid_to <= self.valid_from:
            raise InvalidValueError("valid_to must be after valid_from")
        if self.source_id == self.target_id:
            raise InvalidValueError("an entity cannot be related to itself")
        if self.confidence is not None and not 0 <= require_decimal(
            self.confidence, "confidence"
        ) <= Decimal(1):
            raise InvalidValueError("confidence must be between 0 and 1")
        if self.status is AssertionStatus.INFERRED and self.confidence is None:
            raise InvalidValueError("an inferred assertion states its confidence")
        object.__setattr__(self, "properties", frozen_properties(self.properties))

    @property
    def current(self) -> bool:
        return self.recorded_to is None

    def overlaps(self, start: datetime | None, end: datetime | None) -> bool:
        starts_before_end = end is None or self.valid_from is None or self.valid_from < end
        ends_after_start = start is None or self.valid_to is None or start < self.valid_to
        return starts_before_end and ends_after_start

    def already_states(self, new: "Assertion") -> bool:
        """Same content, over a period that includes the new statement's."""
        starts_before = self.valid_from is None or (
            new.valid_from is not None and self.valid_from <= new.valid_from
        )
        ends_after = self.valid_to is None or (
            new.valid_to is not None and new.valid_to <= self.valid_to
        )
        return starts_before and ends_after and dict(self.properties) == dict(new.properties)

    def stronger_than(self, other: "Assertion") -> bool:
        return _STRENGTH[self.status] > _STRENGTH[other.status]


@dataclass(frozen=True, slots=True)
class Splice:
    """How to change the ledger so that it states ``new``."""

    close: tuple[Assertion, ...]  # versions whose belief ends now
    keep: tuple[Assertion, ...]  # what remains true of them outside the new valid time
    new: Assertion


def splice(new: Assertion, current: Iterable[Assertion]) -> Splice:
    """``current`` are the current versions of the same fact that overlap ``new``."""
    overlapped = [a for a in current if a.overlaps(new.valid_from, new.valid_to)]
    keep: list[Assertion] = []
    for old in overlapped:
        rest = replace(
            old, id=AssertionId.new(), recorded_from=new.recorded_from, supersedes=old.id
        )
        if new.valid_from is not None and (
            old.valid_from is None or old.valid_from < new.valid_from
        ):
            keep.append(replace(rest, valid_to=new.valid_from))
        if new.valid_to is not None and (old.valid_to is None or old.valid_to > new.valid_to):
            keep.append(replace(rest, id=AssertionId.new(), valid_from=new.valid_to))
    if overlapped:
        new = replace(new, supersedes=overlapped[0].id)
    return Splice(tuple(overlapped), tuple(keep), new)


def restated(
    old: Assertion, status: AssertionStatus, *, reason: str, at: datetime, evidence: bool
) -> Assertion:
    """The next version of ``old`` with another status. The content does not change."""
    if not old.current:
        raise BusinessRuleError("only the current version of an assertion can change status")
    if old.status is AssertionStatus.RETRACTED:
        raise BusinessRuleError("a retracted assertion is final; state the fact again instead")
    if status is old.status:
        raise BusinessRuleError(f"this assertion is already {status}")
    if status is AssertionStatus.INFERRED:
        raise BusinessRuleError("an assertion never becomes inferred")
    if not evidence:
        raise BusinessRuleError(f"marking an assertion {status} needs evidence")
    return replace(
        old,
        id=AssertionId.new(),
        status=status,
        recorded_from=at,
        supersedes=old.id,
        reason=require_text(reason, "reason", max_length=MAX_REASON_LENGTH),
    )
