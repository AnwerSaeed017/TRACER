"""A report was received -> make its document searchable. Repeating it changes nothing."""

from typing import ClassVar, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from tracer.modules.retrieval.application.evidence_index import EvidenceIndex
from tracer.platform.messaging.dispatcher import PermanentDeliveryError
from tracer.platform.messaging.envelope import EventEnvelope
from tracer.shared.identifiers import EvidenceId, TenantId

CONSUMER: Final = "retrieval.index_document"


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    document_id: str


class IndexDocumentConsumer:
    EVENT_TYPE: ClassVar[str] = "ingestion.disruption_report_received"

    def __init__(self, index: EvidenceIndex) -> None:
        self._index = index

    @property
    def name(self) -> str:
        return CONSUMER

    @property
    def event_types(self) -> frozenset[str]:
        return frozenset({self.EVENT_TYPE})

    async def handle(self, envelope: EventEnvelope) -> None:
        try:
            document = EvidenceId.parse(_Payload.model_validate(envelope.payload).document_id)
        except (ValidationError, ValueError) as error:
            raise PermanentDeliveryError(f"malformed {self.EVENT_TYPE} payload") from error
        await self._index.index(TenantId(envelope.tenant_id), document)
