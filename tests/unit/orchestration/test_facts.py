"""The sentences an explanation is made of: what they may not claim."""

from typing import Any

from tracer.modules.orchestration.application.case_workflow import _facts


def _money(amount: str) -> dict[str, str]:
    return {"amount": amount, "currency": "USD"}


def _said(impact: dict[str, Any]) -> str:
    whole: dict[str, Any] = {
        "situation": {"shipments": [], "stock_on_hold": [], "assumptions": [], "gaps": []},
        "impact": {"late_orders": 0, "orders": [], "unclear": False, "expected_total": _money("0")}
        | impact,
        "diagnosis": {"verdict": "supported", "hypotheses": [{"strength": "strong", "label": "x"}]},
    }
    return " ".join(f.text for f in _facts(whole))


def _order(complete_at: str | None, late_days: int, without: int) -> dict[str, Any]:
    return {
        "label": "ORD-104", "complete_at": complete_at,
        "late_days": late_days, "without_disruption": without,
    }  # fmt: skip


def test_an_order_that_never_arrives_is_not_called_late() -> None:
    said = _said({"late_orders": 1, "orders": [_order(None, 60, 0)]})
    assert "ORD-104 would not be delivered, which counts as 60 days late." in said
    said = _said({"late_orders": 1, "orders": [_order(None, 60, 60)]})
    assert "That is so without this disruption too." in said
    said = _said({"late_orders": 1, "orders": [_order("2027-01-08T00:00:00Z", 5, 2)]})
    assert "ORD-104 would be 5 days late. It would be 2 days late anyway." in said


def test_what_only_a_longer_delay_would_cost_is_said() -> None:
    assert "It could last longer" in _said({"expected_total": _money("37.50")})
    assert "If nobody acts, no order is late." in _said({})


def test_not_knowing_is_not_an_all_clear() -> None:
    said = _said({"unclear": True})
    assert "not known what this affects" in said
    assert "no order is late" not in said
