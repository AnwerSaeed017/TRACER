"""Episodes: one closed case, remembered as what it was, what was done and how it ended.

This is the *episodic* memory. The other kinds live where they belong: working memory in the
workflow's checkpoints, semantic memory in the knowledge graph, procedural memory in the patterns
induced from these episodes.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final

from tracer.shared.guards import require_text, require_utc
from tracer.shared.identifiers import DisruptionCaseId, TenantId

_HALF_LIFE_DAYS: Final = 365


@dataclass(frozen=True, slots=True)
class Promise:
    """When an order was going to be complete according to the plan."""

    order_id: str
    label: str
    expected_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class Episode:
    case_id: DisruptionCaseId
    tenant_id: TenantId
    kind: str
    cause: str
    entity_ids: frozenset[str]  # suppliers, ports, carriers, products involved
    actions: frozenset[str]
    strategy: str
    succeeded: bool  # the plan was carried out completely
    predicted_cost: Decimal
    predicted_late_orders: int
    late_orders_if_nothing: int
    currency: str
    summary: str
    happened_at: datetime
    promises: tuple[Promise, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "summary", require_text(self.summary, "summary", max_length=2000))
        object.__setattr__(self, "happened_at", require_utc(self.happened_at, "happened_at"))


@dataclass(frozen=True, slots=True)
class Recollection:
    episode: Episode
    similarity: float
    because: tuple[str, ...]


def recall(
    episodes: Sequence[Episode],
    *,
    kind: str,
    cause: str,
    entity_ids: frozenset[str],
    now: datetime,
    limit: int,
) -> tuple[Recollection, ...]:
    """The most similar past cases, with the reason. Similar means: same kind, same cause and
    the same parties. Age counts for less and less, down to half: what happened at this port two
    years ago says more than what happened last week at another one."""
    found = []
    for episode in episodes:
        because, score = [], 0.0
        if episode.kind == kind:
            score += 0.3
            because.append("same kind of disruption")
        if cause == episode.cause and cause != "unknown":
            score += 0.3
            because.append("same cause")
        shared = entity_ids & episode.entity_ids
        if shared:
            score += 0.4 * len(shared) / len(entity_ids | episode.entity_ids)
            because.append(f"{len(shared)} of the same parties or products")
        if not because:
            continue
        age_days = max(0.0, (now - episode.happened_at).total_seconds() / 86_400)
        score *= 0.5 + 0.5 * 0.5 ** (age_days / _HALF_LIFE_DAYS)
        found.append(Recollection(episode, round(score, 4), tuple(because)))
    found.sort(key=lambda r: (-r.similarity, str(r.episode.case_id)))
    return tuple(found[:limit])
