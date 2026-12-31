"""Import master data: the one format every business system is mapped to.

    {"source_system": "sap",
     "entities":  [{"type": "SUPPLIER", "key": "SUP-1", "name": "Acme", "attributes": {...}}],
     "relations": [{"type": "SUPPLIES", "from": {"type": "SUPPLIER", "key": "SUP-1"},
                    "to": {"type": "PRODUCT", "key": "P9"}, "attributes": {...}}]}

An ERP export, a CSV converted to this shape or a nightly job all use it. Sending the same file
again changes nothing; sending a changed one updates exactly what changed, and the graph keeps
what was believed before. A wrong row is reported and skipped: 1 bad row never blocks 10,000.

A file that is the complete list of something says so (``Complete``): what it does not mention any
more is over. Otherwise an order that was shipped yesterday would stay open forever.

When each system was last imported is remembered: whoever plans has to know how old the data is.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from itertools import batched
from typing import Any, Final, Protocol

from tracer.modules.knowledge.application.assertion_ledger import (
    AssertionLedger,
    Outcome,
    Statement,
)
from tracer.modules.knowledge.application.entity_registry import Description, EntityRegistry
from tracer.modules.knowledge.application.graph_ports import BATCH_SIZE
from tracer.modules.knowledge.domain.assertions import AssertionId, Evidence
from tracer.modules.knowledge.domain.identity import ExternalIdentifier
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.shared.clock import Clock
from tracer.shared.errors import DomainError, InvalidValueError
from tracer.shared.identifiers import EvidenceId, TenantId

MAX_PROBLEMS: Final = 100
MUCH: Final = 500  # new things and facts in one import

# What it means that a complete list does not mention one of these any more.
_ENDED: Final = {
    "SHIPMENT": "delivered",
    "CUSTOMER_ORDER": "shipped",
    "PRODUCTION_ORDER": "done",
    "ALLOCATION": "released",
}
_OVER: Final = {*_ENDED.values(), "cancelled"}

type End = tuple[str, str]  # (entity type, key)


@dataclass(frozen=True, slots=True, kw_only=True)
class EntityRow:
    type_key: str
    key: str
    name: str
    attributes: Mapping[str, Any] = field(default_factory=dict)
    aliases: Sequence[str] = ()
    mentioned: bool = False  # by a row about something else: nothing known about it is changed


@dataclass(frozen=True, slots=True, kw_only=True)
class RelationRow:
    type_key: str
    source: End
    target: End
    attributes: Mapping[str, Any] = field(default_factory=dict)
    removed: bool = False  # the source system no longer has it


@dataclass(frozen=True, slots=True)
class Complete:
    """The file names everything of this type, or at least everything about what it does name."""

    type_key: str
    relations: frozenset[str]  # that start at it and that the file states
    everything: bool = True


@dataclass(frozen=True, slots=True)
class Gone:
    """What a complete list no longer mentions."""

    entities: tuple[End, ...] = ()
    facts: tuple[AssertionId, ...] = ()
    sources: frozenset[End] = frozenset()  # the things these facts were about
    of: int = 0  # how many things of this kind are known and not over


@dataclass(slots=True)
class ImportReport:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    ended: int = 0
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

    async def much_is_new(self) -> None:
        """So many rows were added that the database should count again before it plans queries."""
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
        complete: Sequence[Complete] = (),
        freshness_of: str | None = "",
    ) -> ImportReport:
        """``freshness_of``: whose data is known as of now, if not all of the source system's.
        None: this says nothing that gets old, such as a list of suppliers."""
        report, started = ImportReport(), self._clock.now()
        gone = await self.gone(tenant_id, source_system, entities, relations, complete)
        nodes = await self.known(
            tenant_id,
            source_system,
            {end for r in relations for end in (r.source, r.target)} | set(gone.entities),
        )
        await self._describe(tenant_id, source_system, entities, nodes, report)
        await self._state(tenant_id, source_system, relations, nodes, evidence, report)
        report.ended = len(gone.entities) or len(gone.sources)
        await self._end(tenant_id, source_system, gone, nodes, evidence)
        if report.created >= MUCH:
            await self._log.much_is_new()
        if freshness_of is not None:
            await self._log.completed(tenant_id, freshness_of or source_system, started)
        return report

    async def gone(
        self,
        tenant_id: TenantId,
        source_system: str,
        entities: Iterable[EntityRow],
        relations: Iterable[RelationRow],
        complete: Sequence[Complete],
    ) -> Gone:
        """What this file ends by not mentioning it. Changes nothing."""
        if not complete:
            return Gone()
        named = {(e.type_key, e.key) for e in entities}
        stated = {(r.type_key, r.source, r.target[1]) for r in relations if not r.removed}
        over: list[End] = []
        facts: list[AssertionId] = []
        sources: set[End] = set()
        current: set[End] = set()
        for part in complete:
            for fact, relation, source, target in await self._ledger.stated_by(
                tenant_id, source_system, part.type_key, part.relations
            ):
                start = (part.type_key, source)
                current.add(start)
                if (part.everything or start in named) and (relation, start, target) not in stated:
                    facts.append(fact)
                    if start not in named:
                        sources.add(start)
            if part.everything and part.type_key in _ENDED:
                known = await self._registry.known_to(tenant_id, source_system, part.type_key)
                missing = [(part.type_key, k) for k in known if (part.type_key, k) not in named]
                nodes = await self.known(tenant_id, source_system, missing)
                over += [e for e in missing if nodes[e].properties.get("status") not in _OVER]
        return Gone(tuple(over), tuple(facts), frozenset(sources), len(current))

    async def _describe(
        self,
        tenant_id: TenantId,
        source_system: str,
        rows: Sequence[EntityRow],
        nodes: dict[End, GraphNode],
        report: ImportReport,
    ) -> None:
        wanted: list[tuple[End, Description]] = []
        for row in rows:
            try:
                identifier = ExternalIdentifier(source_system, row.key)
            except DomainError as error:
                report.reject(f"{row.type_key} {row.key}", error)
                continue
            described = Description(
                type_key=row.type_key,
                identifier=identifier,
                name=row.name,
                properties=row.attributes,
                aliases=row.aliases,
                only_if_new=row.mentioned,
            )
            wanted.append(((row.type_key, row.key), described))
        results = await self._registry.describe_many(tenant_id, [d for _, d in wanted])
        for (end, _), result in zip(wanted, results, strict=True):
            if isinstance(result, DomainError):
                report.reject(f"{end[0]} {end[1]}", result)
                continue
            nodes[end] = result.node
            report.created += result.created
            report.updated += result.changed
            report.unchanged += not (result.created or result.changed)

    async def _state(
        self,
        tenant_id: TenantId,
        source_system: str,
        relations: Sequence[RelationRow],
        nodes: Mapping[End, GraphNode],
        evidence: EvidenceId,
        report: ImportReport,
    ) -> None:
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
        removed: list[AssertionId] = []
        for relation, result in zip(stated, results, strict=True):
            if isinstance(result, DomainError):
                report.reject(_where(relation), result)
            elif relation.removed:
                removed.append(result.assertion.id)
                report.updated += 1
            elif result.outcome is Outcome.RECORDED:
                report.created += 1
            elif result.outcome is Outcome.CORROBORATED:
                report.unchanged += 1
            else:
                report.updated += 1
        await self._retract(tenant_id, source_system, removed, evidence)

    async def _end(
        self,
        tenant_id: TenantId,
        source_system: str,
        gone: Gone,
        nodes: Mapping[End, GraphNode],
        evidence: EvidenceId,
    ) -> None:
        await self._retract(tenant_id, source_system, gone.facts, evidence)
        await self._registry.describe_many(
            tenant_id,
            [
                Description(
                    type_key=end[0],
                    identifier=ExternalIdentifier(source_system, end[1]),
                    name=nodes[end].display_name,
                    properties={**nodes[end].properties, "status": _ENDED[end[0]]},
                )
                for end in gone.entities
            ],
        )

    async def _retract(
        self,
        tenant_id: TenantId,
        source_system: str,
        facts: Sequence[AssertionId],
        evidence: EvidenceId,
    ) -> None:
        await self._ledger.retract(
            tenant_id,
            facts,
            reason=f"no longer in {source_system}",
            evidence=[Evidence(evidence)],
        )

    async def known(
        self, tenant_id: TenantId, system: str, wanted: Collection[End]
    ) -> dict[End, GraphNode]:
        """What earlier imports of this system brought."""
        keys: dict[str, list[ExternalIdentifier]] = {}
        for type_key, key in wanted:
            with suppress(DomainError):  # a malformed key is reported with its row
                keys.setdefault(type_key, []).append(ExternalIdentifier(system, key))
        found: dict[End, GraphNode] = {}
        for type_key, identifiers in keys.items():
            for some in batched(identifiers, BATCH_SIZE):
                nodes = await self._registry.find_by_identifiers(tenant_id, type_key, some)
                found |= {(type_key, i.external_key): node for i, node in nodes.items()}
        return found


def _where(relation: RelationRow) -> str:
    return f"{relation.type_key} {relation.source[1]} -> {relation.target[1]}"
