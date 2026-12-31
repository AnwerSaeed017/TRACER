"""How a company's data gets in: its own files, kept as evidence and read under its own rules.

A file is stored once, when it is looked at. Preview and import name it by its id, so what a person
confirmed is exactly what is imported.
"""

import asyncio
import logging
from dataclasses import dataclass
from uuid import UUID

from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.governance.domain.access import Principal, Role
from tracer.modules.ingestion.application.documents import DocumentArchive
from tracer.modules.ingestion.domain.source_document import SourceDocumentId
from tracer.modules.knowledge.application.master_data import ImportReport
from tracer.modules.knowledge.application.table_imports import (
    ColumnReader,
    Preview,
    TableImports,
    TableReader,
    TableStatus,
)
from tracer.modules.knowledge.application.table_translation import TableFile, Translation
from tracer.modules.knowledge.domain.tables.mapping import (
    Proposal,
    Suggestion,
    TableMapping,
    kinds_of,
)
from tracer.shared.errors import NotFoundError
from tracer.shared.identifiers import EvidenceId, TenantId

logger = logging.getLogger("tracer.onboarding")


@dataclass(frozen=True, slots=True)
class Look:
    file_id: UUID
    file: TableFile
    proposal: Proposal


class Onboarding:
    def __init__(
        self,
        tables: TableImports,
        reader: TableReader,
        archive: DocumentArchive,
        access: AccessControl,
        column_reader: ColumnReader | None = None,  # None: the word lists only
    ) -> None:
        self._tables = tables
        self._reader = reader
        self._archive = archive
        self._access = access
        self._column_reader = column_reader

    async def look(
        self, by: Principal, content: bytes, *, source_system: str, table: str | None
    ) -> Look:
        by.require(Role.ADMIN)
        file = await self._read(content)
        proposal = await self._proposed(by, file, source_system, table)
        stored = await self._store(by.tenant_id, content, file, source_system)
        return Look(stored.value, file, proposal)

    async def look_again(
        self, by: Principal, file_id: UUID, *, source_system: str, table: str
    ) -> Look:
        """The same file as another table than was thought."""
        by.require(Role.ADMIN)
        file = await self._stored(by.tenant_id, file_id)
        return Look(file_id, file, await self._proposed(by, file, source_system, table))

    async def _proposed(
        self, by: Principal, file: TableFile, source_system: str, table: str | None
    ) -> Proposal:
        policy = (await self._access.policy(by.tenant_id)).policy

        async def propose(suggestion: Suggestion | None = None) -> Proposal:
            return await self._tables.propose(
                by.tenant_id,
                file,
                source_system=source_system,
                table=table,
                currency=policy.currency,
                suggestion=suggestion,
            )

        proposal = await propose()
        if self._column_reader is not None and not proposal.complete(file.columns):
            try:
                kinds = kinds_of(file.columns, file.lines)
                proposal = await propose(await self._column_reader.suggest(kinds, table))
            except Exception as error:  # what the word lists found stands
                logger.warning("column model failed", extra={"error": type(error).__name__})
        return proposal

    async def preview(
        self, by: Principal, file_id: UUID, *, source_system: str, table: str, mapping: TableMapping
    ) -> Preview:
        by.require(Role.ADMIN)
        return await self._tables.preview(
            by.tenant_id,
            await self._stored(by.tenant_id, file_id),
            source_system=source_system,
            table=table,
            mapping=mapping,
            zone=(await self._access.policy(by.tenant_id)).policy.zone,
        )

    async def run(
        self, by: Principal, file_id: UUID, *, source_system: str, table: str, mapping: TableMapping
    ) -> tuple[ImportReport, Translation]:
        by.require(Role.ADMIN)
        return await self._tables.run(
            by.tenant_id,
            await self._stored(by.tenant_id, file_id),
            source_system=source_system,
            table=table,
            mapping=mapping,
            zone=(await self._access.policy(by.tenant_id)).policy.zone,
            evidence=EvidenceId(file_id),
            by=by.name,
        )

    async def receive(
        self, by: Principal, content: bytes, *, source_system: str, table: str, ends_most: bool
    ) -> tuple[ImportReport, Translation]:
        """The next file of a table that was mapped before; nobody is looking."""
        by.require(Role.CONNECTOR)
        file = await self._read(content)
        stored = await self._store(by.tenant_id, content, file, source_system)
        return await self._tables.receive(
            by.tenant_id,
            file,
            source_system=source_system,
            table=table,
            zone=(await self._access.policy(by.tenant_id)).policy.zone,
            evidence=stored,
            ends_most=ends_most,
        )

    async def status(self, tenant_id: TenantId) -> list[TableStatus]:
        return await self._tables.status(tenant_id)

    # ---------------------------------------------------------------- helpers

    async def _read(self, content: bytes) -> TableFile:
        # A large spreadsheet takes a second or two: not while everybody else waits.
        return await asyncio.to_thread(self._reader.read, content)

    async def _store(
        self, tenant_id: TenantId, content: bytes, file: TableFile, source_system: str
    ) -> EvidenceId:
        stored = await self._archive.store(
            tenant_id, source_name=source_system, media_type=file.media_type, content=content
        )
        return EvidenceId(stored.value)

    async def _stored(self, tenant_id: TenantId, file_id: UUID) -> TableFile:
        content = await self._archive.read(tenant_id, SourceDocumentId(file_id))
        if content is None:
            raise NotFoundError(f"file {file_id} does not exist")
        return await self._read(content)
