"""What closed cases say about how well recovery works. Counts and associations, no causes.

A plan promises when each order will be complete. Once the ERP reports the delivery
(``delivered_at`` of the order), the promise is compared with what happened, and an action only
counts as successful if no order came later than its plan had promised.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from tracer.modules.knowledge.application.graph_explorer import GraphExplorer
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.memory.application.episodic_memory import EpisodicMemory
from tracer.modules.memory.domain.episode import Episode
from tracer.modules.reasoning.domain.induction import Experience, find_patterns
from tracer.shared.identifiers import TenantId

# Plans count whole days; a delivery later the same day still kept the promise.
TOLERANCE: Final = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class Kept:
    """How the promises of one plan turned out so far."""

    promised: int
    delivered: int
    later: tuple[str, ...]  # orders delivered later than promised


class Insights:
    def __init__(self, memory: EpisodicMemory, graph: GraphExplorer) -> None:
        self._memory = memory
        self._graph = graph

    async def view(self, tenant_id: TenantId) -> dict[str, Any]:
        episodes = await self._memory.episodes(tenant_id)
        orders = {p.order_id for e in episodes for p in e.promises}
        nodes = await self._graph.nodes(tenant_id, [GraphNodeId.parse(o) for o in orders])
        delivered = {
            str(node_id): datetime.fromisoformat(at)
            for node_id, node in nodes.items()
            if (at := node.properties.get("delivered_at"))
        }
        return insights_view(episodes, delivered)


def compare(episodes: Sequence[Episode], delivered: Mapping[str, datetime]) -> list[Kept]:
    """For each episode, newest first. The latest plan for an order is the promise that counts."""
    seen: set[str] = set()
    result = []
    for episode in episodes:
        mine = [p for p in episode.promises if episode.succeeded and p.order_id not in seen]
        seen.update(p.order_id for p in mine)
        arrived = [p for p in mine if p.order_id in delivered]
        later = [p.label for p in arrived if delivered[p.order_id] > p.expected_at + TOLERANCE]
        result.append(Kept(len(mine), len(arrived), tuple(sorted(later))))
    return result


def insights_view(episodes: Sequence[Episode], delivered: Mapping[str, datetime]) -> dict[str, Any]:
    done = [e for e in episodes if e.succeeded]
    kept = compare(episodes, delivered)
    patterns = find_patterns(
        [
            Experience(
                happened_at=e.happened_at,
                context=frozenset({f"kind:{e.kind}", f"cause:{e.cause}"}),
                actions=e.actions,
                succeeded=e.succeeded and not k.later,
            )
            for e, k in zip(episodes, kept, strict=True)
        ]
    )
    return {
        "plans_finished": len(episodes),
        "plans_carried_out": len(done),
        "late_orders_avoided": sum(  # predicted; what is known of the outcome is in "deliveries"
            max(0, e.late_orders_if_nothing - e.predicted_late_orders) for e in done
        ),
        "deliveries": {
            "promised": sum(k.promised for k in kept),
            "delivered": sum(k.delivered for k in kept),
            "later_than_promised": sum(len(k.later) for k in kept),
        },
        "recent": [
            {
                "case_id": str(e.case_id),
                "summary": e.summary,
                "kind": e.kind,
                "cause": e.cause,
                "strategy": e.strategy,
                "succeeded": e.succeeded,
                "happened_at": e.happened_at.isoformat(),
                "promised": k.promised,
                "delivered": k.delivered,
                "later": list(k.later),
            }
            for e, k in zip(episodes[:20], kept[:20], strict=True)
        ],
        "patterns": [
            {
                "context": p.context,
                "action": p.action,
                "tried": p.tried,
                "succeeded": p.succeeded,
                "at_least": p.success_floor,
                "without_it": p.success_without,
                "status": p.status.value,
            }
            for p in patterns[:20]
        ],
    }
