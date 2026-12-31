"""Supply holds: what approved plans have already promised, across all cases.

Two cases can each make a valid plan for the same 100 units. Checking again just before execution
does not help if both check at the same moment. So a plan must *acquire* what it uses, atomically:
under a lock per source, the sum of all active holds may not exceed what the source has. The loser
gets a clear refusal and plans again with what is left.

A later disruption can break a promise (the held shipment is late, the held lot is recalled). The
plan that repairs it names those holds and replaces them in the same step; if another case was
faster, they are gone and this one is refused.

A hold ends when the ERP's own figures show what the plan did. Exports do not say so, therefore the
rule is: the ERP gets ``HOLD_LIFETIME`` to book it, and the hold ends with the first import *after*
that. Time alone never ends it: with a stalled export the goods would look free a second time.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final, Protocol

from tracer.shared.clock import Clock
from tracer.shared.errors import BusinessRuleError
from tracer.shared.identifiers import DisruptionCaseId, TenantId

HOLD_LIFETIME: Final = timedelta(days=7)
NEVER: Final = datetime.min.replace(tzinfo=UTC)  # nothing was imported: no hold has ended

type SourceKey = tuple[str, str, str]  # kind, source id, product id


class SupplyTakenError(BusinessRuleError):
    """Another case holds what this plan needs."""


@dataclass(frozen=True, slots=True)
class Hold:
    kind: str
    source_id: str
    product_id: str
    order_id: str
    quantity: Decimal
    since: datetime | None = field(default=None, compare=False)  # when it was acquired

    @property
    def source(self) -> SourceKey:
        return (self.kind, self.source_id, self.product_id)


class HoldStore(Protocol):
    async def acquire(
        self,
        tenant_id: TenantId,
        case_id: DisruptionCaseId,
        holds: Sequence[Hold],
        capacity: Mapping[SourceKey, Decimal],
        *,
        instead_of: Collection[Hold],
        data_as_of: datetime,
        now: datetime,
        expires_at: datetime,
    ) -> list[SourceKey]:
        """Replace this case's holds and ``instead_of`` (of other cases), or change nothing and
        return the sources that lack supply or whose hold is gone."""
        ...

    async def release(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, at: datetime
    ) -> None: ...

    async def active(
        self, tenant_id: TenantId, *, excluding: DisruptionCaseId, data_as_of: datetime
    ) -> list[Hold]: ...


class SupplyHolds:
    def __init__(self, store: HoldStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def acquire(
        self,
        tenant_id: TenantId,
        case_id: DisruptionCaseId,
        holds: Sequence[Hold],
        capacity: Mapping[SourceKey, Decimal],
        *,
        instead_of: Collection[Hold] = (),
        data_as_of: datetime | None,
    ) -> None:
        """``data_as_of``: how old the stock figures behind ``capacity`` are; None: not known."""
        now = self._clock.now()
        lacking = await self._store.acquire(
            tenant_id,
            case_id,
            holds,
            capacity,
            instead_of=instead_of,
            data_as_of=data_as_of or NEVER,
            now=now,
            expires_at=now + HOLD_LIFETIME,
        )
        if lacking:
            named = ", ".join(sorted({f"{kind} {source}" for kind, source, _ in lacking}))
            raise SupplyTakenError(f"another case already uses part of this supply ({named})")

    async def release(self, tenant_id: TenantId, case_id: DisruptionCaseId) -> None:
        await self._store.release(tenant_id, case_id, self._clock.now())

    async def of_other_cases(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, *, data_as_of: datetime | None
    ) -> list[Hold]:
        return await self._store.active(
            tenant_id, excluding=case_id, data_as_of=data_as_of or NEVER
        )
