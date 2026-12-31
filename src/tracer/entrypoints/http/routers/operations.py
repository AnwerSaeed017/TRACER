"""Who am I, the policy, and how the system itself is doing."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from tracer.entrypoints.http.dependencies import ContainerDep, PrincipalDep
from tracer.modules.governance.application.ports import PolicyVersion

router = APIRouter(prefix="/api/v1", tags=["operations"])

USAGE_DAYS = 7


class MeOut(BaseModel):
    user_id: UUID
    name: str
    role: str
    tenant: str
    time_zone: str  # whose days all dates are
    demo: bool  # the web app offers example disruptions


class PolicyOut(BaseModel):
    version: int
    changed_at: datetime | None
    changed_by: str | None
    settings: dict[str, Any]


class OperationsOut(BaseModel):
    outbox: dict[str, int]  # undelivered events by status; empty is healthy
    runs: dict[str, int]
    models: list[dict[str, Any]]  # the last USAGE_DAYS days
    reads_signals: str  # "model" or "keywords"


@router.get("/me", summary="The caller, as the token says")
async def me(container: ContainerDep, by: PrincipalDep) -> MeOut:
    tenant, version = await asyncio.gather(
        container.access.tenant(by.tenant_id), container.access.policy(by.tenant_id)
    )
    return MeOut(
        user_id=by.user_id.value,
        name=by.name,
        role=by.role.value,
        tenant=tenant.name,
        time_zone=version.policy.time_zone,
        demo=by.tenant_id.value == container.settings.demo_tenant,
    )


@router.get("/policy", summary="The rules plans are made and approved under")
async def policy(container: ContainerDep, by: PrincipalDep) -> PolicyOut:
    return _policy(await container.access.policy(by.tenant_id))


@router.patch("/policy", summary="Publish a new policy version with these settings changed")
async def change_policy(
    changes: dict[str, Any], container: ContainerDep, by: PrincipalDep
) -> PolicyOut:
    return _policy(await container.access.change_policy(by, changes))


@router.get("/insights", summary="What finished cases say about what works")
async def insights(container: ContainerDep, by: PrincipalDep) -> dict[str, Any]:
    return await container.insights.view(by.tenant_id)


@router.get("/operations", summary="Backlogs, stuck cases and model usage")
async def operations(container: ContainerDep, by: PrincipalDep) -> OperationsOut:
    since = container.clock.now() - timedelta(days=USAGE_DAYS)
    outbox, runs, usage = await asyncio.gather(
        container.outbox_dispatcher.backlog(by.tenant_id.value),
        container.runs.counts(by.tenant_id),
        container.model_calls.usage(by.tenant_id.value, since),
    )
    return OperationsOut(
        outbox=outbox,
        runs={status.value: count for status, count in runs.items()},
        models=[asdict(u) for u in usage],
        reads_signals="keywords" if container.settings.agent_llm_provider == "none" else "model",
    )


def _policy(version: PolicyVersion) -> PolicyOut:
    return PolicyOut(
        version=version.version,
        changed_at=version.created_at,
        changed_by=version.created_by,
        settings=version.policy.to_json(),
    )
