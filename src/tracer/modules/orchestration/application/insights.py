"""What closed cases say about how well recovery works. Counts and associations, no causes."""

from collections.abc import Sequence
from typing import Any

from tracer.modules.memory.domain.episode import Episode
from tracer.modules.reasoning.domain.induction import Experience, find_patterns


def insights_view(episodes: Sequence[Episode]) -> dict[str, Any]:
    done = [e for e in episodes if e.succeeded]
    patterns = find_patterns(
        [
            Experience(
                happened_at=e.happened_at,
                context=frozenset({f"kind:{e.kind}", f"cause:{e.cause}"}),
                actions=e.actions,
                succeeded=e.succeeded,
            )
            for e in episodes
        ]
    )
    return {
        "plans_finished": len(episodes),
        "plans_carried_out": len(done),
        # Predicted, not observed: the ERP does not report actual deliveries back yet.
        "late_orders_avoided": sum(
            max(0, e.late_orders_if_nothing - e.predicted_late_orders) for e in done
        ),
        "recent": [
            {
                "case_id": str(e.case_id),
                "summary": e.summary,
                "kind": e.kind,
                "cause": e.cause,
                "strategy": e.strategy,
                "succeeded": e.succeeded,
                "happened_at": e.happened_at.isoformat(),
            }
            for e in episodes[:20]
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
