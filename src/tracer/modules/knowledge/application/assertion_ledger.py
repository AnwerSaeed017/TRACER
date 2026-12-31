"""Use cases that state, confirm, doubt and withdraw facts about how entities are related.

``assert_fact`` decides between four outcomes, in this order:

    CORROBORATED  the ledger already says this: only the evidence is new
    DISPUTED      a stronger current belief says something else: it is kept, marked disputed,
                  and the new source is recorded as contradicting evidence
    REVISED       belief about an overlapping period changes: old versions are closed and spliced
    RECORDED      nothing was believed about this period

A model (INFERRED) can therefore never overwrite what a source reported or a person verified.

``assert_facts`` is the same for a whole export. Facts that are new or already believed (nearly all
of them, every hour) share a few statements; anything that changes a belief takes the way above.
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from itertools import batched
from typing import Final

from tracer.modules.knowledge.application.canonical import canonical_ids
from tracer.modules.knowledge.application.graph_ports import (
    BATCH_SIZE,
    GraphUnitOfWork,
    TenantOntologies,
)
from tracer.modules.knowledge.domain.assertions import (
    Assertion,
    AssertionId,
    AssertionStatus,
    Evidence,
    Stance,
    restated,
    splice,
)
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.ontology import OntologyError
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.clock import Clock
from tracer.shared.errors import (
    ConcurrencyConflictError,
    DomainError,
    InvalidValueError,
    NotFoundError,
)
from tracer.shared.identifiers import TenantId

MAX_HISTORY: Final = 100


class Outcome(StrEnum):
    RECORDED = "recorded"
    REVISED = "revised"
    CORROBORATED = "corroborated"
    DISPUTED = "disputed"


@dataclass(frozen=True, slots=True, kw_only=True)
class Statement:
    """One fact as somebody states it."""

    relation_key: str
    source_id: GraphNodeId
    target_id: GraphNodeId
    evidence: Sequence[Evidence]
    properties: Mapping[str, object]
    status: AssertionStatus = AssertionStatus.OBSERVED
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    confidence: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.evidence:
            raise InvalidValueError("a fact needs at least one source as evidence")
        if self.status in (AssertionStatus.DISPUTED, AssertionStatus.RETRACTED):
            raise InvalidValueError("a new fact is inferred, observed or verified")


@dataclass(frozen=True, slots=True)
class StatementResult:
    outcome: Outcome
    assertion: Assertion


@dataclass(frozen=True, slots=True)
class AssertionRecord:
    """An assertion with why it is believed and what was believed before."""

    assertion: Assertion
    evidence: tuple[Evidence, ...]
    history: tuple[Assertion, ...]


class AssertionLedger:
    def __init__(
        self,
        unit_of_work: Callable[[], GraphUnitOfWork],
        ontologies: TenantOntologies,
        clock: Clock,
    ) -> None:
        self._unit_of_work = unit_of_work
        self._ontologies = ontologies
        self._clock = clock

    async def assert_fact(self, tenant_id: TenantId, statement: Statement) -> StatementResult:
        ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        problems = ontology.relation_creation_problems(statement.relation_key)
        if problems:
            raise OntologyError(problems)
        try:
            return await self._assert_once(tenant_id, statement, ontology)
        except ConcurrencyConflictError:
            # Another writer stated the same fact first; what it wrote is visible now.
            return await self._assert_once(tenant_id, statement, ontology)

    async def _assert_once(
        self, tenant_id: TenantId, statement: Statement, ontology: ResolvedOntology
    ) -> StatementResult:
        async with self._unit_of_work() as uow:
            ends = (statement.source_id, statement.target_id)
            canonical = await canonical_ids(uow.nodes, tenant_id, set(ends))
            source, target = (canonical[i] for i in ends)
            nodes = await uow.nodes.get_many(tenant_id, {source, target})
            new = self._assertion(tenant_id, statement, source, target, ontology)
            problems = ontology.validate_relation(
                new.relation_key, nodes[source].type_key, nodes[target].type_key, new.properties
            )
            if problems:
                raise OntologyError(problems)

            # The same fact may have been stated about nodes merged into these two since.
            members = await uow.nodes.merged_into(tenant_id, {source, target})
            current = await uow.assertions.current(
                tenant_id,
                {new.relation_key},
                {n for n, root in members.items() if root == source},
                {n for n, root in members.items() if root == target},
            )
            overlapping = [a for a in current if a.overlaps(new.valid_from, new.valid_to)]
            change = _decide(new, overlapping, statement.evidence)
            await self._store(uow, [change])
            await uow.commit()
        return change.result

    async def assert_facts(
        self, tenant_id: TenantId, statements: Sequence[Statement]
    ) -> list[StatementResult | DomainError]:
        """One answer per statement, in order: what happened, or why it was refused."""
        results: dict[int, StatementResult | DomainError] = {}
        for numbers in batched(range(len(statements)), BATCH_SIZE):
            # If somebody else is writing the same facts: one by one, below.
            with suppress(ConcurrencyConflictError):
                results |= await self._assert_together(
                    tenant_id, {n: statements[n] for n in numbers}
                )
        for number, statement in enumerate(statements):
            if number not in results:
                try:
                    results[number] = await self.assert_fact(tenant_id, statement)
                except DomainError as error:
                    results[number] = error
        return [results[n] for n in range(len(statements))]

    async def _assert_together(
        self, tenant_id: TenantId, statements: Mapping[int, Statement]
    ) -> dict[int, StatementResult | DomainError]:
        """In one transaction and a fixed number of queries. Leaves out what says something more
        about a fact that was just changed: that is applied in its order, afterwards."""
        ontology = await self._ontologies.resolve_for_tenant(tenant_id)
        results: dict[int, StatementResult | DomainError] = {}
        changes: list[_Change] = []
        changed: set[tuple[str, GraphNodeId, GraphNodeId]] = set()
        async with self._unit_of_work() as uow:
            ends = {i for s in statements.values() for i in (s.source_id, s.target_id)}
            canonical = await canonical_ids(uow.nodes, tenant_id, ends)
            nodes = await uow.nodes.get_many(tenant_id, set(canonical.values()))
            members = await uow.nodes.merged_into(tenant_id, set(canonical.values()))
            believed: dict[tuple[str, GraphNodeId, GraphNodeId], list[Assertion]] = {}
            for old in await uow.assertions.current(
                tenant_id,
                {s.relation_key for s in statements.values()},
                members.keys(),
                members.keys(),
            ):
                fact = (old.relation_key, members[old.source_id], members[old.target_id])
                believed.setdefault(fact, []).append(old)
            for number, statement in statements.items():
                source, target = canonical[statement.source_id], canonical[statement.target_id]
                fact = (statement.relation_key, source, target)
                if fact in changed:
                    continue
                problems = ontology.relation_creation_problems(
                    statement.relation_key
                ) or ontology.validate_relation(
                    statement.relation_key,
                    nodes[source].type_key,
                    nodes[target].type_key,
                    statement.properties,
                )
                if problems:
                    results[number] = OntologyError(problems)
                    continue
                new = self._assertion(tenant_id, statement, source, target, ontology)
                overlapping = [
                    a for a in believed.get(fact, ()) if a.overlaps(new.valid_from, new.valid_to)
                ]
                change = _decide(new, overlapping, statement.evidence)
                if change.add:
                    changed.add(fact)
                changes.append(change)
                results[number] = change.result
            await self._store(uow, changes)
            await uow.commit()
        return results

    async def stated_by(
        self, tenant_id: TenantId, source_system: str, source_type: str, relations: Collection[str]
    ) -> list[tuple[AssertionId, str, str, str]]:
        """What is believed between things this system knows, starting at this type of thing, as
        (assertion, relation, key it starts at, key it leads to)."""
        async with self._unit_of_work() as uow:
            return await uow.assertions.stated_by(tenant_id, source_system, source_type, relations)

    async def retract(
        self,
        tenant_id: TenantId,
        assertions: Collection[AssertionId],
        *,
        reason: str,
        evidence: Sequence[Evidence],
    ) -> int:
        """These are no longer true. Returns how many still were believed."""
        retracted = 0
        for some in batched(assertions, BATCH_SIZE):
            async with self._unit_of_work() as uow:
                known = await uow.assertions.get_many(tenant_id, some)
                changes = [
                    _Change(
                        StatementResult(Outcome.REVISED, new),
                        close=(old,),
                        add=((new, evidence),),
                    )
                    for old in known
                    if old.current and old.status is not AssertionStatus.RETRACTED
                    for new in [
                        restated(
                            old,
                            AssertionStatus.RETRACTED,
                            reason=reason,
                            at=max(self._clock.now(), old.recorded_from),
                            evidence=bool(evidence),
                        )
                    ]
                ]
                await self._store(uow, changes)
                await uow.commit()
                retracted += len(changes)
        return retracted

    def _assertion(
        self,
        tenant_id: TenantId,
        statement: Statement,
        source: GraphNodeId,
        target: GraphNodeId,
        ontology: ResolvedOntology,
    ) -> Assertion:
        return Assertion(
            id=AssertionId.new(),
            tenant_id=tenant_id,
            relation_key=statement.relation_key,
            source_id=source,
            target_id=target,
            properties=statement.properties,
            valid_from=statement.valid_from,
            valid_to=statement.valid_to,
            recorded_from=self._clock.now(),
            status=statement.status,
            confidence=statement.confidence,
            validated_under=ontology.snapshot_id,
        )

    async def _store(self, uow: GraphUnitOfWork, changes: Sequence["_Change"]) -> None:
        close = [a for c in changes for a in c.close]
        now = max((a.recorded_from for c in changes for a, _ in c.add), default=self._clock.now())
        add = [(replace(a, recorded_from=now), e) for c in changes for a, e in c.add]
        if add:
            await uow.assertions.replace(close, add, at=now)
        await uow.assertions.add_evidence([e for c in changes for e in c.confirm], at=now)

    async def restate(
        self,
        tenant_id: TenantId,
        assertion_id: AssertionId,
        status: AssertionStatus,
        *,
        reason: str,
        evidence: Sequence[Evidence],
    ) -> Assertion:
        """Verify, dispute or retract the current version of an assertion."""
        async with self._unit_of_work() as uow:
            old = await self._require(uow, tenant_id, assertion_id)
            now = max(self._clock.now(), old.recorded_from)
            new = restated(old, status, reason=reason, at=now, evidence=bool(evidence))
            await uow.assertions.replace([old], [(new, evidence)], at=now)
            await uow.commit()
        return new

    async def describe(self, tenant_id: TenantId, assertion_id: AssertionId) -> AssertionRecord:
        async with self._unit_of_work() as uow:
            assertion = await self._require(uow, tenant_id, assertion_id)
            evidence = await uow.assertions.evidence_for(tenant_id, [assertion_id])
            history = await uow.assertions.history(assertion, limit=MAX_HISTORY)
        return AssertionRecord(assertion, evidence[assertion_id], tuple(history))

    @staticmethod
    async def _require(
        uow: GraphUnitOfWork, tenant_id: TenantId, assertion_id: AssertionId
    ) -> Assertion:
        assertion = await uow.assertions.get(tenant_id, assertion_id)
        if assertion is None:
            raise NotFoundError(f"assertion {assertion_id} does not exist")
        return assertion


@dataclass(frozen=True, slots=True)
class _Change:
    """What one statement does to the ledger."""

    result: StatementResult
    close: Sequence[Assertion] = ()
    add: Sequence[tuple[Assertion, Sequence[Evidence]]] = ()
    confirm: Sequence[tuple[Assertion, Sequence[Evidence]]] = ()


def _decide(
    new: Assertion, overlapping: Sequence[Assertion], evidence: Sequence[Evidence]
) -> _Change:
    # Belief never ends before it began, whatever two machines' clocks say.
    began = max([new.recorded_from, *(a.recorded_from for a in overlapping)])
    new = replace(new, recorded_from=began)
    for old in overlapping:
        if old.already_states(new) and not new.stronger_than(old):
            return _Change(StatementResult(Outcome.CORROBORATED, old), confirm=[(old, evidence)])
    stronger = next((a for a in overlapping if a.stronger_than(new)), None)
    if stronger is not None:
        against = [Evidence(e.source_id, Stance.CONTRADICTS, e.excerpt) for e in evidence]
        if stronger.status is AssertionStatus.DISPUTED:
            return _Change(
                StatementResult(Outcome.DISPUTED, stronger), confirm=[(stronger, against)]
            )
        disputed = restated(
            stronger,
            AssertionStatus.DISPUTED,
            reason=f"a source stated something else ({new.status})",
            at=new.recorded_from,
            evidence=True,
        )
        return _Change(
            StatementResult(Outcome.DISPUTED, disputed), [stronger], [(disputed, against)]
        )
    change = splice(new, overlapping)
    return _Change(
        StatementResult(Outcome.REVISED if change.close else Outcome.RECORDED, change.new),
        change.close,
        [*((kept, ()) for kept in change.keep), (change.new, evidence)],
    )
