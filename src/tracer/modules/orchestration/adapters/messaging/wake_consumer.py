"""Events that may change what a case is waiting for -> look at the case again.

Delivering an event twice wakes twice, which costs one look and changes nothing, so no
"already processed" record is needed.
"""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, ValidationError

from tracer.modules.orchestration.application.runner import RunStore
from tracer.platform.messaging.dispatcher import PermanentDeliveryError
from tracer.platform.messaging.envelope import EventEnvelope
from tracer.shared.identifiers import DisruptionCaseId, TenantId


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_id: str


class WakeCaseConsumer:
    EVENT_TYPES: ClassVar[frozenset[str]] = frozenset(
        {
            "supply_chain.disruption_detected",
            "supply_chain.disruption_dismissed",
            "supply_chain.disruption_resolved",
            "decisioning.recovery_plan_approved",
        }
    )

    def __init__(self, runs: RunStore) -> None:
        self._runs = runs

    @property
    def name(self) -> str:
        return "orchestration.wake_case"

    @property
    def event_types(self) -> frozenset[str]:
        return self.EVENT_TYPES

    async def handle(self, envelope: EventEnvelope) -> None:
        try:
            case_id = DisruptionCaseId.parse(_Payload.model_validate(envelope.payload).case_id)
        except (ValidationError, ValueError) as error:
            raise PermanentDeliveryError(f"malformed {envelope.event_type} payload") from error
        await self._runs.wake(TenantId(envelope.tenant_id), case_id)
