from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from tests.support import T0
from tracer.modules.memory.domain.episode import Episode, recall
from tracer.shared.identifiers import DisruptionCaseId, TenantId


def episode(**changes: Any) -> Episode:
    values: dict[str, Any] = {
        "case_id": DisruptionCaseId.new(),
        "tenant_id": TenantId.new(),
        "kind": "shipment_delay",
        "cause": "port_congestion",
        "entity_ids": frozenset({"port", "supplier"}),
        "actions": frozenset({"expedite_shipment"}),
        "strategy": "balanced",
        "succeeded": True,
        "predicted_cost": Decimal(100),
        "predicted_late_orders": 0,
        "late_orders_if_nothing": 2,
        "currency": "USD",
        "summary": "Expedited",
        "happened_at": T0,
    }
    return Episode(**{**values, **changes})


def search(*episodes: Episode, cause: str = "port_congestion") -> list[tuple[Episode, float]]:
    found = recall(
        episodes,
        kind="shipment_delay",
        cause=cause,
        entity_ids=frozenset({"port", "carrier"}),
        now=T0,
        limit=2,
    )
    return [(r.episode, r.similarity) for r in found]


def test_the_most_alike_come_first_with_reasons() -> None:
    same, kind_only = episode(), episode(cause="strike", entity_ids=frozenset())
    unrelated = episode(kind="quality_issue", cause="recall", entity_ids=frozenset())
    assert [e for e, _ in search(unrelated, kind_only, same)] == [same, kind_only]


def test_old_episodes_fade() -> None:
    old = episode(happened_at=T0 - timedelta(days=365))
    [(_, new_score), (_, old_score)] = search(old, episode())
    assert old_score == pytest.approx(new_score * 3 / 4, abs=1e-3)


def test_the_same_parties_long_ago_say_more_than_others_last_week() -> None:
    here = episode(
        happened_at=T0 - timedelta(days=730),
        cause="weather",
        entity_ids=frozenset({"port", "carrier"}),
    )
    elsewhere = episode(cause="weather", entity_ids=frozenset({"another port"}))
    assert [e for e, _ in search(elsewhere, here, cause="unknown")] == [here, elsewhere]


def test_not_knowing_the_cause_is_not_a_similarity() -> None:
    [(_, score)] = search(episode(cause="unknown", entity_ids=frozenset()), cause="unknown")
    assert score == 0.3
