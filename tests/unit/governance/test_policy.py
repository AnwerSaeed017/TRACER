from decimal import Decimal
from typing import Any

import pytest

from tracer.modules.governance.domain.access import PermissionDeniedError, Principal, Role
from tracer.modules.governance.domain.policy import Policy
from tracer.shared.errors import InvalidValueError
from tracer.shared.identifiers import TenantId, UserId
from tracer.shared.money import Money


def test_roles_are_ordered() -> None:
    planner = Principal(TenantId.new(), UserId.new(), "p", Role.PLANNER)
    planner.require(Role.VIEWER)
    planner.require(Role.PLANNER)
    with pytest.raises(PermissionDeniedError, match="needs the role approver"):
        planner.require(Role.APPROVER)


@pytest.mark.parametrize(
    ("spend", "role", "needed"),
    [("10000", Role.APPROVER, 1), ("10000.01", Role.APPROVER, 2), ("900000", Role.ADMIN, 2)],
)
def test_approvals_needed(spend: str, role: Role, needed: int) -> None:
    assert Policy().approvals_needed(Money.of(spend, "USD"), role) == needed


@pytest.mark.parametrize(("spend", "role"), [("25000.01", Role.APPROVER), ("1", Role.PLANNER)])
def test_a_role_cannot_approve_above_its_limit(spend: str, role: Role) -> None:
    with pytest.raises(PermissionDeniedError):
        Policy().approvals_needed(Money.of(spend, "USD"), role)


def test_limits_apply_in_the_policy_currency() -> None:
    policy = Policy(exchange_rates={"EUR": Decimal("1.10")})
    assert policy.approvals_needed(Money.of("9500", "EUR"), Role.APPROVER) == 2
    with pytest.raises(InvalidValueError, match="no exchange rate from GBP"):
        policy.approvals_needed(Money.of("1", "GBP"), Role.ADMIN)


def test_round_trip() -> None:
    policy = Policy(exchange_rates={"EUR": Decimal("1.1")}, dual_approval_above=None)
    assert Policy.from_json(policy.to_json()) == policy


def test_rules_from_before_purchases_could_be_late_mean_what_they_meant() -> None:
    old = Policy.from_json({"scenarios": [["as estimated", 60, 0], ["lasts longer", 40, 5]]})
    assert old.scenarios == (("as estimated", 60, 0, 0), ("lasts longer", 40, 5, 0))


@pytest.mark.parametrize(
    "changes",
    [
        {"unknown_setting": 1},
        {"scenarios": [["only", 90, 0]]},
        {"scenarios": [["a purchase is never early", 100, 0, -1]]},
        {"scenarios": "abc"},
        {"scenarios": 5},
        {"approval_limits": {"boss": "1"}},
        {"approval_limits": {"approver": "-1"}},
        {"approval_limits": {"approver": "lots"}},
        {"exchange_rates": {"EUR": "0"}},
        {"horizon_days": 0},
        {"horizon_days": "ten"},
        {"assumed_delay_days": {"other": 400}},
        {"assumed_delay_days": 5},
        {"currency": "dollars"},
        {"default_penalty_per_day": None},
    ],
)
def test_a_malformed_policy_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(InvalidValueError):
        Policy.from_json(changes)
