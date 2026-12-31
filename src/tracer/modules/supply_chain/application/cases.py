"""Use cases on disruption cases other than detecting them."""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Final

from tracer.modules.supply_chain.application.ports import SupplyChainUnitOfWork
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import (
    AffectedEntities,
    CaseResolution,
    CaseStatus,
    Mention,
)
from tracer.platform.messaging.envelope import MessageContext
from tracer.shared.clock import Clock
from tracer.shared.errors import NotFoundError
from tracer.shared.identifiers import DisruptionCaseId, TenantId, UserId

ALL_STATUSES: Final = frozenset(CaseStatus)


@dataclass(frozen=True, slots=True)
class CasePage:
    cases: tuple[DisruptionCase, ...]
    next_cursor: DisruptionCaseId | None


class DisruptionCases:
    def __init__(
        self, unit_of_work: Callable[[MessageContext], SupplyChainUnitOfWork], clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def get(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> DisruptionCase:
        async with self._unit_of_work(MessageContext()) as uow:
            return await _require(uow, tenant_id, case_id)

    async def list(
        self,
        tenant_id: TenantId,
        *,
        statuses: Collection[CaseStatus] = ALL_STATUSES,
        text: str | None = None,
        after: DisruptionCaseId | None = None,
        limit: int,
    ) -> CasePage:
        async with self._unit_of_work(MessageContext()) as uow:
            before = None if after is None else await _require(uow, tenant_id, after)
            found = await uow.cases.page(
                tenant_id, statuses, text=text, before=before, limit=limit + 1
            )
        page = tuple(found[:limit])
        return CasePage(page, page[-1].id if len(found) > limit else None)

    async def investigate(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, affected: AffectedEntities
    ) -> DisruptionCase:
        """Record what is affected and move the case to INVESTIGATING. Safe to repeat."""
        async with self._unit_of_work(MessageContext()) as uow:
            case = await _require(uow, tenant_id, case_id)
            if case.status is CaseStatus.DETECTED:
                case.start_investigation(self._clock)
            case.record_impact(affected, self._clock)
            await uow.cases.update(case)
            await uow.commit()
        return case

    async def name_affected(
        self,
        tenant_id: TenantId,
        case_id: DisruptionCaseId,
        things: Collection[Mention],
        *,
        by: UserId,
    ) -> None:
        async with self._unit_of_work(MessageContext()) as uow:
            case = await _require(uow, tenant_id, case_id)
            case.name_affected(things, by=by, clock=self._clock)
            await uow.cases.update(case)
            await uow.commit()

    async def resolve(
        self,
        tenant_id: TenantId,
        case_id: DisruptionCaseId,
        resolution: CaseResolution,
        *,
        by: UserId,
    ) -> None:
        async with self._unit_of_work(MessageContext()) as uow:
            case = await _require(uow, tenant_id, case_id)
            case.resolve(resolution, by=by, clock=self._clock)
            await uow.cases.update(case)
            await uow.commit()

    async def dismiss(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, reason: str, *, by: UserId
    ) -> None:
        async with self._unit_of_work(MessageContext()) as uow:
            case = await _require(uow, tenant_id, case_id)
            case.dismiss(reason, by=by, clock=self._clock)
            await uow.cases.update(case)
            await uow.commit()


async def _require(
    uow: SupplyChainUnitOfWork, tenant_id: TenantId, case_id: DisruptionCaseId
) -> DisruptionCase:
    case = await uow.cases.get(tenant_id, case_id)
    if case is None:
        raise NotFoundError(f"disruption case {case_id} does not exist")
    return case
