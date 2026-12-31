"""A company's own tables, from the file to the graph.

    propose   what the file looks like: which table, which column is what
    preview   what an import would do, without doing it
    run       do it, and keep the mapping for the next file of this kind
    receive   the next file, read with the kept mapping: what a nightly job calls

A complete list ends what it no longer mentions. That is right for an export of all open orders and
wrong for half a file, so a job that would end most of what is known stops instead (``MOST``).
"""

import asyncio
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol
from zoneinfo import ZoneInfo

from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.application.graph_explorer import GraphExplorer
from tracer.modules.knowledge.application.master_data import (
    End,
    ImportLog,
    ImportReport,
    MasterDataImport,
)
from tracer.modules.knowledge.application.table_translation import (
    TableFile,
    Translation,
    translate,
)
from tracer.modules.knowledge.domain.tables.catalogue import TABLES, Reads, Table
from tracer.modules.knowledge.domain.tables.cells import text
from tracer.modules.knowledge.domain.tables.mapping import (
    Proposal,
    Suggestion,
    TableMapping,
    propose,
)
from tracer.shared.clock import Clock
from tracer.shared.errors import (
    BusinessRuleError,
    ConcurrencyConflictError,
    InvalidValueError,
    NotFoundError,
)
from tracer.shared.identifiers import EvidenceId, TenantId

MOST: Final = 0.5
FEW: Final = 20  # ending this many is never suspicious


@dataclass(frozen=True, slots=True)
class SavedMapping:
    source_system: str
    table: str
    version: int
    mapping: TableMapping
    saved_at: datetime
    saved_by: str


class TableReader(Protocol):
    def read(self, content: bytes) -> TableFile: ...


class ColumnReader(Protocol):
    async def suggest(self, columns: Mapping[str, str], table: str | None) -> Suggestion | None:
        """``columns``: name -> kind of values. ``table``: if it is known already."""
        ...


class MappingStore(Protocol):
    async def latest(self, tenant_id: TenantId) -> list[SavedMapping]:
        """The current mapping of every table of every system."""
        ...

    async def add(self, tenant_id: TenantId, mapping: SavedMapping) -> bool:
        """False if this version number was taken in the meantime."""
        ...


@dataclass(frozen=True, slots=True)
class Preview:
    translation: Translation
    new: Mapping[str, int]  # type -> things that are not known yet
    unnamed: Mapping[str, tuple[str, ...]]  # type -> codes only mentioned here, known nowhere
    ends: int  # what the file no longer mentions
    of: int  # what is known of this kind now


@dataclass(frozen=True, slots=True)
class TableStatus:
    """What is known of one table, over all systems."""

    table: Table
    known: int
    with_field: Mapping[str, int]  # field -> how many of these have it
    as_of: datetime | None  # of the oldest system, for what changes daily
    mappings: tuple[SavedMapping, ...]


class TableImports:
    def __init__(
        self,
        importer: MasterDataImport,
        registry: EntityRegistry,
        explorer: GraphExplorer,
        mappings: MappingStore,
        log: ImportLog,
        clock: Clock,
    ) -> None:
        self._importer = importer
        self._registry = registry
        self._explorer = explorer
        self._mappings = mappings
        self._log = log
        self._clock = clock

    async def propose(
        self,
        tenant_id: TenantId,
        file: TableFile,
        *,
        source_system: str,
        table: str | None,
        currency: str,
        suggestion: Suggestion | None = None,
    ) -> Proposal:
        """The kept mapping if this file still fits it, else the most plausible one."""
        same_system = [
            m for m in await self._mappings.latest(tenant_id) if m.source_system == source_system
        ]
        if table is not None:
            table_of(table)
        kinds = {f.of for t in TABLES.values() for f in t.fields if f.of}
        known = {k: await self._registry.known_to(tenant_id, source_system, k) for k in kinds}
        found = await asyncio.to_thread(
            propose,
            file.columns,
            file.lines,
            table=table,
            known=known,
            currency=currency,
            habits=[m.mapping for m in same_system],
            suggestion=suggestion,
        )
        for saved in same_system:
            if saved.table == found.table and not saved.mapping.problems(
                TABLES[saved.table], file.columns
            ):
                return Proposal(saved.table, saved.mapping, ())
        return found

    async def preview(
        self,
        tenant_id: TenantId,
        file: TableFile,
        *,
        source_system: str,
        table: str,
        mapping: TableMapping,
        zone: ZoneInfo,
    ) -> Preview:
        translation = await self._translate(tenant_id, file, source_system, table, mapping, zone)
        return await self._preview(tenant_id, source_system, table_of(table), translation)

    async def run(
        self,
        tenant_id: TenantId,
        file: TableFile,
        *,
        source_system: str,
        table: str,
        mapping: TableMapping,
        zone: ZoneInfo,
        evidence: EvidenceId,
        by: str,
    ) -> tuple[ImportReport, Translation]:
        mapping = mapping.settled(table_of(table), file.columns, file.lines)
        translation = await self._translate(tenant_id, file, source_system, table, mapping, zone)
        report = await self._import(
            tenant_id, source_system, table_of(table), translation, evidence
        )
        before = await self._saved(tenant_id, source_system, table)
        if before is None or before.mapping != mapping:
            version = 1 if before is None else before.version + 1
            new = SavedMapping(source_system, table, version, mapping, self._clock.now(), by)
            if not await self._mappings.add(tenant_id, new):
                raise ConcurrencyConflictError("mapping", f"{source_system}/{table}", version - 1)
        return report, translation

    async def receive(
        self,
        tenant_id: TenantId,
        file: TableFile,
        *,
        source_system: str,
        table: str,
        zone: ZoneInfo,
        evidence: EvidenceId,
        ends_most: bool,
    ) -> tuple[ImportReport, Translation]:
        """``ends_most``: the caller knows that most of what was open is over."""
        saved = await self._saved(tenant_id, source_system, table)
        if saved is None:
            raise NotFoundError(
                f"nobody has said yet how “{table}” of “{source_system}” is read; import it once "
                "in the web app"
            )
        translation = await self._translate(
            tenant_id, file, source_system, table, saved.mapping, zone
        )
        preview = await self._preview(tenant_id, source_system, table_of(table), translation)
        if not ends_most and preview.ends > max(FEW, MOST * preview.of):
            raise BusinessRuleError(
                f"this file would end {preview.ends} of {preview.of} known entries, as if it were "
                "only a part of the list; nothing was imported"
            )
        return (
            await self._import(tenant_id, source_system, table_of(table), translation, evidence),
            translation,
        )

    async def status(self, tenant_id: TenantId) -> list[TableStatus]:
        things = await self._explorer.count_by_type(tenant_id)
        relations = await self._explorer.count_by_relation(tenant_id)
        imported = await self._log.data_as_of(tenant_id)
        saved = await self._mappings.latest(tenant_id)
        result = []
        for table in TABLES.values():
            kind = next(iter(table.states))
            result.append(
                TableStatus(
                    table=table,
                    known=relations.get((kind, table.counted), 0)
                    if table.counted
                    else things.get(kind, 0),
                    with_field={
                        f.name: relations.get((kind, f.relation), 0)
                        for f in table.fields
                        if f.relation
                    },
                    as_of=min(
                        (
                            at
                            for name, at in imported.items()
                            if table.ages and name.partition("/")[2] in ("", table.key)
                        ),
                        default=None,
                    ),
                    mappings=tuple(m for m in saved if m.table == table.key),
                )
            )
        return result

    # ---------------------------------------------------------------- helpers

    async def _saved(
        self, tenant_id: TenantId, source_system: str, table: str
    ) -> SavedMapping | None:
        for saved in await self._mappings.latest(tenant_id):
            if (saved.source_system, saved.table) == (source_system, table):
                return saved
        return None

    async def _translate(
        self,
        tenant_id: TenantId,
        file: TableFile,
        source_system: str,
        table: str,
        mapping: TableMapping,
        zone: ZoneInfo,
    ) -> Translation:
        kind = table_of(table)
        mapping = mapping.settled(kind, file.columns, file.lines)
        codes = {
            (f.of, code)
            for f in kind.fields
            if f.of == "PRODUCT" and f.reads is Reads.CODE and f.name in mapping.columns
            for code in _codes(file, mapping.columns[f.name])
        }
        products = await self._importer.known(tenant_id, source_system, codes)
        units = {
            key: unit
            for (_, key), node in products.items()
            if (unit := node.properties.get("unit_of_measure"))
        }
        return await asyncio.to_thread(translate, kind, mapping, file, zone=zone, counted_in=units)

    async def _preview(
        self, tenant_id: TenantId, source_system: str, table: Table, found: Translation
    ) -> Preview:
        named = {(e.type_key, e.key) for e in found.entities}
        known = await self._importer.known(tenant_id, source_system, named)
        gone = await self._importer.gone(
            tenant_id, source_system, found.entities, found.relations, found.complete
        )
        new = named - known.keys()
        return Preview(
            translation=found,
            new=_per_type(new),
            unnamed={
                kind: tuple(sorted(key for k, key in new & found.unnamed if k == kind))
                for kind in _per_type(new & found.unnamed)
            },
            ends=len(gone.entities) or len(gone.sources),
            of=gone.of,
        )

    async def _import(
        self,
        tenant_id: TenantId,
        source_system: str,
        table: Table,
        found: Translation,
        evidence: EvidenceId,
    ) -> ImportReport:
        if not found.used:
            raise InvalidValueError("no line of this file could be used; nothing was imported")
        return await self._importer.run(
            tenant_id,
            source_system=source_system,
            entities=found.entities,
            relations=found.relations,
            evidence=evidence,
            complete=found.complete,
            freshness_of=f"{source_system}/{table.key}" if table.ages else None,
        )


def table_of(key: str) -> Table:
    if key not in TABLES:
        raise NotFoundError(f"there is no table “{key}”; there are: {', '.join(TABLES)}")
    return TABLES[key]


def _codes(file: TableFile, column: str) -> Collection[str]:
    if column not in file.columns:
        return ()
    at = file.columns.index(column)
    return {code for line in file.lines if at < len(line) and (code := text(line[at]))}


def _per_type(ends: Collection[End]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for kind, _ in ends:
        counts[kind] = counts.get(kind, 0) + 1
    return counts
