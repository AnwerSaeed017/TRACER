"""Import master data: the one format every business system is mapped to.

    {"source_system": "sap",
     "entities":  [{"type": "SUPPLIER", "key": "SUP-1", "name": "Acme", "attributes": {...}}],
     "relations": [{"type": "SUPPLIES", "from": {"type": "SUPPLIER", "key": "SUP-1"},
                    "to": {"type": "PRODUCT", "key": "P9"}, "attributes": {...}}]}

An ERP export, a CSV converted to this shape or a nightly job all use it. Sending the same file
again changes nothing; sending a changed one updates exactly what changed, and the graph keeps
what was believed before. A wrong row is reported and skipped: 1 bad row never blocks 10,000.

When each system was last imported is remembered: whoever plans has to know how old the data is.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Protocol

from tracer.modules.knowledge.application.assertion_ledger import (
    AssertionLedger,
    Outcome,
    Statement,
)
from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.domain.assertions import AssertionStatus, Evidence
from tracer.modules.knowledge.domain.identity import Alias, ExternalIdentifier, GraphNodeId
from tracer.shared.clock import Clock
from tracer.shared.errors import DomainError, InvalidValueError
from tracer.shared.identifiers import EvidenceId, TenantId

MAX_PROBLEMS: Final = 100


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityRow:
    type_key: str
    key: str
    name: str
    attributes: Mapping[str, Any] = field(default_factory=dict)
    aliases: Sequence[str] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class RelationRow:
    type_key: str
    source: tuple[str, str]  # (entity type, key)
    target: tuple[str, str]
    attributes: Mapping[str, Any] = field(default_factory=dict)
    removed: bool = False  # the source system no longer has it


@dataclass(slots=True)
class ImportReport:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    problems: list[str] = field(default_factory=list)

    def reject(self, where: str, error: DomainError) -> None:
        self.rejected += 1
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append(f"{where}: {error}")


class ImportLog(Protocol):
    async def completed(self, tenant_id: TenantId, source_system: str, as_of: datetime) -> None:
        """Remember that this system's data is known as of then; an older moment is ignored."""
        ...

    async def data_as_of(self, tenant_id: TenantId) -> Mapping[str, datetime]:
        """Source system -> when its last complete import started."""
        ...


class MasterDataImport:
    def __init__(
        self, registry: EntityRegistry, ledger: AssertionLedger, log: ImportLog, clock: Clock
    ) -> None:
        self._registry = registry
        self._ledger = ledger
        self._log = log
        self._clock = clock

    async def run(
        self,
        tenant_id: TenantId,
        *,
        source_system: str,
        entities: Sequence[EntityRow],
        relations: Sequence[RelationRow],
        evidence: EvidenceId,
    ) -> ImportReport:
        report, started = ImportReport(), self._clock.now()
        nodes: dict[tuple[str, str], GraphNodeId] = {}
        for row in entities:
            try:
                nodes[row.type_key, row.key] = await self._entity(
                    tenant_id, source_system, row, report
                )
            except DomainError as error:
                report.reject(f"{row.type_key} {row.key}", error)
        for relation in relations:
            try:
                await self._relation(tenant_id, source_system, relation, nodes, evidence, report)
            except DomainError as error:
                where = f"{relation.type_key} {relation.source[1]} -> {relation.target[1]}"
                report.reject(where, error)
        await self._log.completed(tenant_id, source_system, started)
        return report

    async def _entity(
        self, tenant_id: TenantId, system: str, row: EntityRow, report: ImportReport
    ) -> GraphNodeId:
        result = await self._registry.register(
            tenant_id,
            type_key=row.type_key,
            display_name=row.name,
            properties=row.attributes,
            identifiers=[ExternalIdentifier(system, row.key)],
            aliases=[Alias(name) for name in dict.fromkeys([row.name, *row.aliases])],
        )
        node = result.node
        if result.created:
            report.created += 1
        elif dict(node.properties) != dict(row.attributes) or node.display_name != row.name:
            await self._registry.change_properties(
                tenant_id, node.id, row.attributes, display_name=row.name
            )
            report.updated += 1
        else:
            report.unchanged += 1
        return node.id

    async def _relation(
        self,
        tenant_id: TenantId,
        system: str,
        row: RelationRow,
        nodes: dict[tuple[str, str], GraphNodeId],
        evidence: EvidenceId,
        report: ImportReport,
    ) -> None:
        ends = []
        for end in (row.source, row.target):
            if end not in nodes:  # an earlier import may have brought it
                found = await self._registry.find_by_identifier(
                    tenant_id, end[0], ExternalIdentifier(system, end[1])
                )
                if found is None:
                    raise InvalidValueError(f"{end[0]} {end[1]} is not known")
                nodes[end] = found.id
            ends.append(nodes[end])
        result = await self._ledger.assert_fact(
            tenant_id,
            Statement(
                relation_key=row.type_key,
                source_id=ends[0],
                target_id=ends[1],
                properties=row.attributes,
                evidence=[Evidence(evidence)],
            ),
        )
        if row.removed:
            await self._ledger.restate(
                tenant_id,
                result.assertion.id,
                AssertionStatus.RETRACTED,
                reason=f"no longer in {system}",
                evidence=[Evidence(evidence)],
            )
            report.updated += 1
        elif result.outcome is Outcome.RECORDED:
            report.created += 1
        elif result.outcome is Outcome.CORROBORATED:
            report.unchanged += 1
        else:
            report.updated += 1
