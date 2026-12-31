"""Disruption cases: the queue, one case in full, and everything a person can decide about it.

Reading combines what several modules know about a case. Deciding calls one use case; the answer
is always the case as it is afterwards, so a client never has to guess.
"""

import asyncio
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query

from tracer.bootstrap.composition_root import Container
from tracer.entrypoints.http.dependencies import ContainerDep, PrincipalDep
from tracer.entrypoints.http.schemas.cases import (
    AffectedIn,
    ApprovalOut,
    ApproveIn,
    AttemptOut,
    CaseOut,
    CasePageOut,
    CaseSummaryOut,
    ChooseIn,
    ClosureOut,
    PlanOut,
    ReasonIn,
    ReplanIn,
    StepOut,
    UnreadEmailOut,
)
from tracer.entrypoints.http.schemas.webhooks import DisruptionReportIn, ReportReceiptOut
from tracer.modules.decisioning.domain.recovery_plan import RecoveryPlan
from tracer.modules.decisioning.domain.values import PlanStatus
from tracer.modules.governance.domain.access import PermissionDeniedError, Principal, Role
from tracer.modules.ingestion.application.intake import DisruptionReportCommand, ReportFields
from tracer.modules.ingestion.domain.report import ExternalReferences
from tracer.modules.ingestion.domain.source_document import Channel, SourceDocumentId
from tracer.modules.orchestration.application.runner import RunStatus
from tracer.modules.orchestration.application.views import (
    Headline,
    headline_of,
    money,
    plain,
)
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import OPEN_STATUSES, CaseStatus, Mention
from tracer.platform.messaging.envelope import MessageContext
from tracer.platform.observability.context import request_id_var
from tracer.shared.identifiers import DisruptionCaseId, UserId

router = APIRouter(prefix="/api/v1", tags=["cases"])

MAX_EMAIL_SHOWN: Final = 4000
_CLOSED: Final = frozenset(CaseStatus) - OPEN_STATUSES


@router.post(
    "/reports",
    status_code=HTTPStatus.ACCEPTED,
    summary="Report a disruption by hand (phone call, news, own observation)",
)
async def report(
    body: DisruptionReportIn,
    container: ContainerDep,
    by: PrincipalDep,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
) -> ReportReceiptOut:
    by.require(Role.PLANNER)
    receipt = await container.disruption_intake.receive(
        DisruptionReportCommand(
            tenant_id=by.tenant_id,
            channel=Channel.MANUAL,
            source_name="web",
            source_event_id=idempotency_key,
            media_type="application/json",
            content=body.model_dump_json(exclude_defaults=True).encode(),
            report=_fields(body),
        ),
        MessageContext(correlation_id=request_id_var.get(), causation_id=f"user:{by.user_id}"),
    )
    return ReportReceiptOut(document_id=receipt.document_id.value, status=receipt.status.value)


@router.get("/emails/unread", summary="Emails in which no disruption was recognised, newest first")
async def unread_emails(
    container: ContainerDep,
    by: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[UnreadEmailOut]:
    return [
        UnreadEmailOut(
            id=d.document_id.value,
            received_at=d.received_at,
            title=d.title,
            text=d.text[:MAX_EMAIL_SHOWN],
        )
        for d in await container.documents.unread(by.tenant_id, limit)
    ]


@router.post("/emails/{document_id}/report", summary="This email does report a disruption")
async def report_email(
    document_id: UUID, body: DisruptionReportIn, container: ContainerDep, by: PrincipalDep
) -> ReportReceiptOut:
    return await _read_email(container, by, document_id, _fields(body))


@router.post("/emails/{document_id}/set-aside", summary="This email reports no disruption")
async def set_aside_email(
    document_id: UUID, container: ContainerDep, by: PrincipalDep
) -> ReportReceiptOut:
    return await _read_email(container, by, document_id, None)


@router.get("/cases", summary="The case queue, newest first")
async def list_cases(
    container: ContainerDep,
    by: PrincipalDep,
    show: Literal["open", "closed", "all"] = "open",
    q: Annotated[str | None, Query(max_length=200, description="part of the summary")] = None,
    after: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> CasePageOut:
    statuses = {"open": OPEN_STATUSES, "closed": _CLOSED, "all": frozenset(CaseStatus)}[show]
    page = await container.cases.list(
        by.tenant_id,
        statuses=statuses,
        text=q,
        after=DisruptionCaseId(after) if after else None,
        limit=limit,
    )
    ids = [c.id for c in page.cases]
    runs, analyses, plans = await asyncio.gather(
        container.runs.statuses(by.tenant_id, ids),
        container.analyses.headlines(by.tenant_id, ids),
        container.plans.statuses(by.tenant_id, ids),
    )
    return CasePageOut(
        items=[
            CaseSummaryOut(
                **_summary(c, runs.get(c.id), plans.get(c.id), analyses.get(c.id, Headline()))
            )
            for c in page.cases
        ],
        next_cursor=page.next_cursor.value if page.next_cursor else None,
    )


@router.get("/cases/{case_id}", summary="Everything known about one case")
async def get_case(case_id: UUID, container: ContainerDep, by: PrincipalDep) -> CaseOut:
    return await _detail(container, by, DisruptionCaseId(case_id))


@router.post("/cases/{case_id}/approve", summary="Approve exactly the plan that was shown")
async def approve(
    case_id: UUID, body: ApproveIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    return await _decide(
        container, by, case_id, lambda c: container.decisions.approve(by, c, body.fingerprint)
    )


@router.post("/cases/{case_id}/reject", summary="Turn the proposed plan down")
async def reject(
    case_id: UUID, body: ReasonIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    return await _decide(
        container, by, case_id, lambda c: container.decisions.reject(by, c, body.reason)
    )


@router.post("/cases/{case_id}/choose", summary="Propose another of the found options")
async def choose(
    case_id: UUID, body: ChooseIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    return await _decide(
        container, by, case_id, lambda c: container.decisions.choose(by, c, body.strategy)
    )


@router.post("/cases/{case_id}/replan", summary="Plan again with current data and own limits")
async def replan(
    case_id: UUID, body: ReplanIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    return await _decide(
        container,
        by,
        case_id,
        lambda c: container.decisions.replan(
            by,
            c,
            max_spend=body.max_spend,
            excluded_suppliers=frozenset(map(str, body.excluded_suppliers)),
            protected_orders=frozenset(map(str, body.protected_orders)),
        ),
    )


@router.post("/cases/{case_id}/affected", summary="Say what the report is about")
async def name_affected(
    case_id: UUID, body: AffectedIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    things = [Mention(t.type, t.key) for t in body.things]
    return await _decide(
        container, by, case_id, lambda c: container.decisions.name_affected(by, c, things)
    )


@router.post("/cases/{case_id}/dismiss", summary="Close: this is not a disruption for us")
async def dismiss(
    case_id: UUID, body: ReasonIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    return await _decide(
        container, by, case_id, lambda c: container.decisions.dismiss(by, c, body.reason)
    )


@router.post("/cases/{case_id}/accept-impact", summary="Close: live with the consequences")
async def accept_impact(
    case_id: UUID, body: ReasonIn, container: ContainerDep, by: PrincipalDep
) -> CaseOut:
    return await _decide(
        container, by, case_id, lambda c: container.decisions.accept_impact(by, c, body.reason)
    )


@router.post("/cases/{case_id}/done", summary="The plan was carried out by hand")
async def confirm_done(case_id: UUID, container: ContainerDep, by: PrincipalDep) -> CaseOut:
    return await _decide(container, by, case_id, lambda c: container.decisions.confirm_done(by, c))


@router.post("/cases/{case_id}/retry", summary="Continue a case that stopped")
async def retry(case_id: UUID, container: ContainerDep, by: PrincipalDep) -> CaseOut:
    return await _decide(container, by, case_id, lambda c: container.decisions.retry(by, c))


# --------------------------------------------------------------------------- mapping


def _fields(body: DisruptionReportIn) -> ReportFields:
    return ReportFields(
        kind=body.kind.value,
        summary=body.summary,
        impact_start=body.impact_start,
        impact_end=body.impact_end,
        references=ExternalReferences(
            **{name: tuple(keys) for name, keys in body.references.model_dump().items()}
        ),
    )


async def _read_email(
    container: Container, by: Principal, document_id: UUID, report: ReportFields | None
) -> ReportReceiptOut:
    by.require(Role.PLANNER)
    receipt = await container.disruption_intake.interpret(
        by.tenant_id,
        SourceDocumentId(document_id),
        by.user_id,
        report,
        MessageContext(correlation_id=request_id_var.get(), causation_id=f"user:{by.user_id}"),
    )
    return ReportReceiptOut(document_id=receipt.document_id.value, status=receipt.status.value)


async def _decide(
    container: Container,
    by: Principal,
    case_id: UUID,
    decision: Callable[[DisruptionCaseId], Awaitable[object]],
) -> CaseOut:
    case = DisruptionCaseId(case_id)
    await decision(case)
    return await _detail(container, by, case)


def _summary(
    case: DisruptionCase,
    run: RunStatus | None,
    plan: PlanStatus | None,
    found: Headline,
) -> dict[str, Any]:
    needs = _needs(case, run, plan, found)
    return {
        "id": case.id.value,
        "kind": case.kind.value,
        "summary": case.summary,
        "status": case.status.value,
        "detected_at": case.detected_at,
        "run": run.value if run else None,
        "late_orders": found.late_orders,
        "if_nothing": found.if_nothing,
        "late_with_plan": found.late_with_plan,
        "spend": found.spend,
        "with_plan": found.with_plan,
        "proposal": found.proposal,
        "decide_by": found.decide_by if needs == "decision" else None,
        "needs": needs,
    }


def _needs(
    case: DisruptionCase,
    run: RunStatus | None,
    plan: PlanStatus | None,
    found: Headline,
) -> str | None:
    """What a person has to do now, if anything."""
    if not case.is_open:
        return None
    if run is RunStatus.FAILED:
        return "help"  # a step keeps failing
    if run is not RunStatus.WAITING:
        return None  # still being worked on
    if found.execution and found.execution != "completed":
        return {"needs_attention": "attention", "by_hand": "by_hand"}.get(
            found.execution, "new_plan"
        )
    if plan is PlanStatus.VALIDATED:
        return "decision"
    if plan is PlanStatus.APPROVED:
        return None  # approved a moment ago; the worker is about to start
    if plan is PlanStatus.REJECTED:
        return "new_plan"
    return "affected" if found.unclear else "closing"


async def _detail(container: Container, by: Principal, case_id: DisruptionCaseId) -> CaseOut:
    case = await container.cases.get(by.tenant_id, case_id)
    analysis, run, plan, names = await asyncio.gather(
        container.analyses.read(by.tenant_id, case_id),
        container.runs.view(by.tenant_id, case_id),
        container.plans.for_case(by.tenant_id, case_id),
        container.access.names(by.tenant_id),
    )
    attempts = await container.executor.attempts(by.tenant_id, plan.id) if plan else ()
    return CaseOut(
        **_summary(
            case,
            run.status if run else None,
            plan.status if plan else None,
            headline_of(analysis),
        ),
        evidence_ids=sorted(e.value for e in case.evidence_ids),
        mentions=[
            {"type": m.entity_type, "key": m.key}
            for m in sorted(case.mentions, key=lambda m: (m.entity_type, m.key))
        ],
        closure=_closure(case, names),
        run_error=run.last_error if run else None,
        steps=[
            StepOut(
                step=s.step,
                started_at=s.started_at,
                milliseconds=round((s.ended_at - s.started_at).total_seconds() * 1000),
                result=s.result,
                failed=s.failed,
            )
            for s in (run.steps if run else ())
        ],
        plan=await _plan(container, by, plan, names) if plan else None,
        attempts=[
            AttemptOut(
                action_index=a.action_index,
                target=a.target.value,
                operation=a.operation,
                status=a.status.value,
                tries=a.tries,
                reference=a.external_reference,
                problem=a.last_failure.reason if a.last_failure else None,
            )
            for a in attempts
            if plan and a.plan_fingerprint == plan.fingerprint
        ],
        connected=container.executor.connected(by.tenant_id),
        analysis=analysis,
    )


def _closure(case: DisruptionCase, names: dict[UserId, str]) -> ClosureOut | None:
    closure = case.closure
    if closure is None:
        return None
    resolution = closure.resolution
    return ClosureOut(
        at=closure.closed_at,
        by=names.get(closure.closed_by, "unknown"),
        outcome=resolution.outcome.value if resolution else "dismissed",
        text=resolution.summary if resolution else str(closure.dismissal_reason),
    )


async def _plan(
    container: Container, by: Principal, plan: RecoveryPlan, names: dict[UserId, str]
) -> PlanOut:
    needed: int | None = None
    note: str | None = None
    if plan.status is PlanStatus.VALIDATED:
        try:
            by.require(Role.APPROVER)
            policy = (await container.access.policy(by.tenant_id)).policy
            needed = policy.approvals_needed(plan.content.estimated_cost, by.role)
            if by.user_id in {a.approved_by for a in plan.endorsements}:
                needed, note = None, "you already did, and a second person has to"
        except PermissionDeniedError as error:
            note = str(error)
    given = [*plan.endorsements, *([plan.approval] if plan.approval else [])]
    until = plan.content.valid_until
    return PlanOut(
        id=plan.id.value,
        revision=plan.revision,
        status=plan.status.value,
        fingerprint=plan.fingerprint,
        rationale=plan.content.rationale,
        cost=money(plan.content.estimated_cost),
        valid_until=until,
        expired=until is not None and container.clock.now() > until,
        policy_version=plan.content.policy_version,
        violations=[plain(v) for v in plan.violations],
        status_reason=plan.status_reason,
        approvals=[
            ApprovalOut(by=names.get(a.approved_by, "unknown"), at=a.approved_at) for a in given
        ],
        approvals_needed=needed,
        approval_note=note,
    )
