"""Reading a stored document as text: what a person would see, not how it was transported."""

import hashlib
import json
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from tracer.modules.ingestion.application.email_intake import EMAIL_MEDIA_TYPE, EmailParser
from tracer.modules.ingestion.application.ports import IngestionUnitOfWork
from tracer.modules.ingestion.domain.source_document import (
    Channel,
    SourceDocument,
    SourceDocumentId,
)
from tracer.platform.messaging.envelope import MessageContext
from tracer.shared.clock import Clock
from tracer.shared.identifiers import TenantId

MAX_TEXT_CHARACTERS: Final = 100_000
_TEXTS: Final = {"application/json", "text/csv", "text/plain"}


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

    async def unread(self, tenant_id: TenantId, limit: int) -> list[DocumentText]:
        """Emails in which nothing was recognised and that nobody has read yet, newest first."""
        async with self._unit_of_work(MessageContext()) as uow:
            documents = await uow.documents.unread(tenant_id, limit)
        return [self._as_text(d) for d in documents]

    def _as_text(self, document: SourceDocument) -> DocumentText:
        if document.media_type == EMAIL_MEDIA_TYPE:
            email = self._parser.parse(document.content)
            title, text = email.subject or "Email", email.body_text
        elif document.media_type in _TEXTS:
            title, text = _json_text(document.content)
        else:
            title = f"File from {document.source_name}"
            text = f"{len(document.content) / 1024:.0f} KB of {document.media_type}, not text."
        return DocumentText(
            document.id,
            document.channel.value,
            document.source_name,
            title[:300],
            text[:MAX_TEXT_CHARACTERS],
            document.received_at,
        )


class DocumentArchive:
    """Keeps files that are evidence but not reports, such as master-data imports."""

    def __init__(
        self, unit_of_work: Callable[[MessageContext], IngestionUnitOfWork], clock: Clock
    ) -> None:
        self._unit_of_work = unit_of_work
        self._clock = clock

    async def store(
        self, tenant_id: TenantId, *, source_name: str, media_type: str, content: bytes
    ) -> SourceDocumentId:
        """The document's id. The same content again is the same document."""
        async with self._unit_of_work(MessageContext()) as uow:
            known = await uow.documents.find_same_content(
                tenant_id, hashlib.sha256(content).hexdigest()
            )
            if known is not None:
                return known
            document = SourceDocument(
                id=SourceDocumentId.new(),
                tenant_id=tenant_id,
                channel=Channel.IMPORT,
                source_name=source_name,
                media_type=media_type,
                content=content,
                received_at=self._clock.now(),
            )
            await uow.documents.add(document)
            await uow.commit()
        return document.id

    async def read(self, tenant_id: TenantId, document_id: SourceDocumentId) -> bytes | None:
        """The content of a stored file."""
        async with self._unit_of_work(MessageContext()) as uow:
            found = await uow.documents.get_many(tenant_id, [document_id])
        return next((d.content for d in found if d.channel is Channel.IMPORT), None)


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
