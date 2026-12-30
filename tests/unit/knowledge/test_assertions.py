"""Bi-temporal splicing and status rules, without a database."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from tests.support import T0
from tracer.modules.knowledge.domain.assertions import (
    Assertion,
    AssertionId,
    AssertionStatus,
    restated,
    splice,
)
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.ontology import OntologyPackageId
from tracer.shared.errors import BusinessRuleError, InvalidValueError
from tracer.shared.identifiers import TenantId

DAY = timedelta(days=1)
TENANT, SUPPLIER, PRODUCT = TenantId.new(), GraphNodeId.new(), GraphNodeId.new()


def fact(price: str = "10", **options: Any) -> Assertion:
    values: dict[str, Any] = {
        "id": AssertionId.new(),
        "tenant_id": TENANT,
        "relation_key": "SUPPLIES",
        "source_id": SUPPLIER,
        "target_id": PRODUCT,
        "properties": {"price": price},
        "valid_from": None,
        "valid_to": None,
        "recorded_from": T0,
        "status": AssertionStatus.OBSERVED,
        "validated_under": OntologyPackageId.new(),
    }
    return Assertion(**(values | options))


def periods(assertions: Any) -> list[tuple[str, Any, Any]]:
    return [(a.properties["price"], a.valid_from, a.valid_to) for a in assertions]


def test_a_price_change_keeps_the_old_price_for_the_earlier_period() -> None:
    old = fact("10")
    new = fact("12", valid_from=T0, recorded_from=T0 + DAY)

    change = splice(new, [old])

    assert change.close == (old,)
    assert periods(change.keep) == [("10", None, T0)]
    assert change.keep[0].supersedes == old.id
    assert change.keep[0].recorded_from == T0 + DAY
    assert change.new.supersedes == old.id


def test_a_temporary_change_leaves_both_sides() -> None:
    old = fact("10")
    new = fact("12", valid_from=T0, valid_to=T0 + DAY)

    keep = splice(new, [old]).keep

    assert periods(keep) == [("10", None, T0), ("10", T0 + DAY, None)]
    assert len({a.id for a in keep}) == 2


def test_adjacent_periods_do_not_overlap() -> None:
    earlier = fact("10", valid_to=T0)
    change = splice(fact("12", valid_from=T0), [earlier])
    assert change.close == ()
    assert change.keep == ()


def test_a_fact_covers_a_statement_about_part_of_its_period() -> None:
    assert fact("10").already_states(fact("10", valid_from=T0))
    assert not fact("10", valid_from=T0).already_states(fact("10"))
    assert not fact("10").already_states(fact("12"))


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (AssertionStatus.OBSERVED, "already observed"),
        (AssertionStatus.INFERRED, "never becomes inferred"),
    ],
)
def test_impossible_status_changes_are_refused(status: AssertionStatus, message: str) -> None:
    with pytest.raises(BusinessRuleError, match=message):
        restated(fact(), status, reason="r", at=T0, evidence=True)


def test_status_changes_need_evidence_and_a_live_version() -> None:
    with pytest.raises(BusinessRuleError, match="needs evidence"):
        restated(fact(), AssertionStatus.VERIFIED, reason="r", at=T0, evidence=False)
    retracted = fact(status=AssertionStatus.RETRACTED)
    with pytest.raises(BusinessRuleError, match="final"):
        restated(retracted, AssertionStatus.VERIFIED, reason="r", at=T0, evidence=True)
    with pytest.raises(BusinessRuleError, match="current version"):
        restated(fact(recorded_to=T0), AssertionStatus.VERIFIED, reason="r", at=T0, evidence=True)


@pytest.mark.parametrize(
    "options",
    [
        {"valid_from": T0, "valid_to": T0},
        {"target_id": SUPPLIER},
        {"confidence": Decimal("1.1")},
        {"status": AssertionStatus.INFERRED},  # an inference must say how sure it is
    ],
)
def test_impossible_assertions_cannot_exist(options: dict[str, Any]) -> None:
    with pytest.raises(InvalidValueError):
        fact(**options)
