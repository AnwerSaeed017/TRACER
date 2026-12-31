"""What the API says about cases, and what people may ask for."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from tracer.modules.reasoning.domain.recovery import Strategy

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
Ids = Annotated[frozenset[UUID], Field(max_length=100)]


class CaseSummaryOut(BaseModel):
    id: UUID
    kind: str
    summary: str
    status: str
    detected_at: datetime
    run: str | None  # what the workflow is doing
    late_orders: int | None  # if nobody acts
    if_nothing: dict[str, str] | None  # expected cost over the scenarios
    late_with_plan: int | None
    spend: dict[str, str] | None  # what the proposed plan costs now
    with_plan: dict[str, str] | None  # spend, and what the delays it leaves are expected to cost
    proposal: str | None  # the proposed strategy
    needs: str | None  # what a person has to do now
    decide_by: datetime | None  # until when the plan waiting for a decision still works


class CasePageOut(BaseModel):
    items: list[CaseSummaryOut]
    next_cursor: UUID | None


class ApprovalOut(BaseModel):
    by: str
    at: datetime


class PlanOut(BaseModel):
    id: UUID
    revision: int
    status: str
    fingerprint: str
    rationale: str
    cost: dict[str, str]
    valid_until: datetime | None
    expired: bool
    policy_version: int
    violations: list[str]
    status_reason: str | None
    approvals: list[ApprovalOut]
    approvals_needed: int | None  # None: this caller may not approve it
    approval_note: str | None  # why not


class AttemptOut(BaseModel):
    action_index: int
    target: str
    operation: str
    status: str
    tries: int
    reference: str | None
    problem: str | None


class StepOut(BaseModel):
    step: str
    started_at: datetime
    milliseconds: int
    result: str
    failed: bool


class ClosureOut(BaseModel):
    at: datetime
    by: str
    outcome: str
    text: str


class CaseOut(CaseSummaryOut):
    evidence_ids: list[UUID]
    mentions: list[dict[str, str]]
    closure: ClosureOut | None
    run_error: str | None
    steps: list[StepOut]
    plan: PlanOut | None
    attempts: list[AttemptOut]
    connected: bool  # False: no ERP, an approved plan is carried out by hand
    analysis: dict[str, Any]  # the sections of orchestration's views


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApproveIn(_Command):
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")  # of the plan the person looked at


class ReasonIn(_Command):
    reason: Text


class ChooseIn(_Command):
    strategy: Strategy


class ThingIn(_Command):
    type: Literal[
        "SUPPLIER", "SHIPMENT", "PRODUCT", "CUSTOMER_ORDER",
        "PORT", "CARRIER", "FACILITY", "WAREHOUSE", "FACTORY",
    ]  # fmt: skip
    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class AffectedIn(_Command):
    things: list[ThingIn] = Field(min_length=1, max_length=50)


class ReplanIn(_Command):
    max_spend: Decimal | None = Field(default=None, ge=0, le=Decimal(10) ** 12, decimal_places=2)
    excluded_suppliers: Ids = frozenset()
    protected_orders: Ids = frozenset()


class UnreadEmailOut(BaseModel):
    id: UUID
    received_at: datetime
    title: str
    text: str
