"""Reading a stored document as text: what a person would see, not how it was transported."""

import json
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from tracer.modules.ingestion.application.email_intake import EMAIL_MEDIA_TYPE, EmailParser
from tracer.modules.ingestion.application.ports import IngestionUnitOfWork
from tracer.modules.ingestion.domain.source_document import SourceDocument, SourceDocumentId
from tracer.platform.messaging.envelope import MessageContext
from tracer.shared.identifiers import TenantId

MAX_TEXT_CHARACTERS: Final = 100_000


@dataclass(frozen=True, slots=True)
class DocumentText:
    document_id: SourceDocumentId
    channel: str
    source_name: str
    title: str
    text: str
    received_at: datetime


class DocumentReader:
    def __init__(
        self, unit_of_work: Callable[[MessageContext], IngestionUnitOfWork], parser: EmailParser
    ) -> None:
        self._unit_of_work = unit_of_work
        self._parser = parser

    async def read(
        self, tenant_id: TenantId, document_ids: Collection[SourceDocumentId]
    ) -> list[DocumentText]:
        """The documents as text, oldest first. Unknown ids are absent."""
        async with self._unit_of_work(MessageContext()) as uow:
            documents = await uow.documents.get_many(tenant_id, document_ids)
        return [self._as_text(d) for d in documents]

    def _as_text(self, document: SourceDocument) -> DocumentText:
        if document.media_type == EMAIL_MEDIA_TYPE:
            email = self._parser.parse(document.content)
            title, text = email.subject or "Email", email.body_text
        else:
            title, text = _json_text(document.content)
        return DocumentText(
            document.id,
            document.channel.value,
            document.source_name,
            title[:300],
            text[:MAX_TEXT_CHARACTERS],
            document.received_at,
        )


def _json_text(content: bytes) -> tuple[str, str]:
    raw = content.decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except ValueError:
        return "Document", raw
    if not isinstance(data, dict):
        return "Document", raw
    title = str(data.get("summary", "Report"))
    return title, "\n".join(f"{k.replace('_', ' ')}: {_plain(v)}" for k, v in data.items() if v)


def _plain(value: Any) -> str:
    if isinstance(value, dict):
        return "; ".join(f"{k.replace('_', ' ')} {_plain(v)}" for k, v in value.items() if v)
    if isinstance(value, list):
        return ", ".join(_plain(v) for v in value)
    return str(value)
