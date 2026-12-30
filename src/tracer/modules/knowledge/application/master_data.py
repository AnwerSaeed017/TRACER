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

from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from itertools import batched
from typing import Any, Final, Protocol

from tracer.modules.knowledge.application.assertion_ledger import (
    BATCH_SIZE,
    AssertionLedger,
    Outcome,
    Statement,
)
from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.domain.assertions import AssertionStatus, Evidence
from tracer.modules.knowledge.domain.identity import Alias, ExternalIdentifier
from tracer.modules.knowledge.domain.nodes import GraphNode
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
        nodes = await self._known(
            tenant_id,
            source_system,
            {(e.type_key, e.key) for e in entities}
            | {end for r in relations for end in (r.source, r.target)},
        )
        for row in entities:
            end = (row.type_key, row.key)
            try:
                nodes[end] = await self._entity(
                    tenant_id, source_system, row, nodes.get(end), report
                )
            except DomainError as error:
                report.reject(f"{row.type_key} {row.key}", error)

        stated: list[RelationRow] = []
        statements: list[Statement] = []
        for relation in relations:
            missing = [e for e in (relation.source, relation.target) if e not in nodes]
            if missing:
                unknown = InvalidValueError(f"{missing[0][0]} {missing[0][1]} is not known")
                report.reject(_where(relation), unknown)
                continue
            stated.append(relation)
            statements.append(
                Statement(
                    relation_key=relation.type_key,
                    source_id=nodes[relation.source].id,
                    target_id=nodes[relation.target].id,
                    properties=relation.attributes,
                    evidence=[Evidence(evidence)],
                )
            )
        results = await self._ledger.assert_facts(tenant_id, statements)
        for relation, result in zip(stated, results, strict=True):
            if isinstance(result, DomainError):
                report.reject(_where(relation), result)
            elif relation.removed:
                await self._ledger.restate(
                    tenant_id,
                    result.assertion.id,
                    AssertionStatus.RETRACTED,
                    reason=f"no longer in {source_system}",
                    evidence=[Evidence(evidence)],
                )
                report.updated += 1
            elif result.outcome is Outcome.RECORDED:
                report.created += 1
            elif result.outcome is Outcome.CORROBORATED:
                report.unchanged += 1
            else:
                report.updated += 1
        await self._log.completed(tenant_id, source_system, started)
        return report

    async def _known(
        self, tenant_id: TenantId, system: str, wanted: Collection[tuple[str, str]]
    ) -> dict[tuple[str, str], GraphNode]:
        """What earlier imports of this system brought."""
        keys: dict[str, list[ExternalIdentifier]] = {}
        for type_key, key in wanted:
            with suppress(DomainError):  # a malformed key is reported with its row
                keys.setdefault(type_key, []).append(ExternalIdentifier(system, key))
        found: dict[tuple[str, str], GraphNode] = {}
        for type_key, identifiers in keys.items():
            for some in batched(identifiers, BATCH_SIZE):
                nodes = await self._registry.find_by_identifiers(tenant_id, type_key, some)
                found |= {(type_key, i.external_key): node for i, node in nodes.items()}
        return found

    async def _entity(
        self,
        tenant_id: TenantId,
        system: str,
        row: EntityRow,
        node: GraphNode | None,
        report: ImportReport,
    ) -> GraphNode:
        if node is None:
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
                return node
        if dict(node.properties) == dict(row.attributes) and node.display_name == row.name:
            report.unchanged += 1
            return node
        changed = await self._registry.change_properties(
            tenant_id, node.id, row.attributes, display_name=row.name
        )
        report.updated += 1
        return changed


def _where(relation: RelationRow) -> str:
    return f"{relation.type_key} {relation.source[1]} -> {relation.target[1]}"
