"""Use cases that state, confirm, doubt and withdraw facts about how entities are related.

``assert_fact`` decides between four outcomes, in this order:

    CORROBORATED  the ledger already says this: only the evidence is new
    DISPUTED      a stronger current belief says something else: it is kept, marked disputed,
                  and the new source is recorded as contradicting evidence
    REVISED       belief about an overlapping period changes: old versions are closed and spliced
    RECORDED      nothing was believed about this period

A model (INFERRED) can therefore never overwrite what a source reported or a person verified.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

from tracer.modules.knowledge.application.canonical import canonical_ids
from tracer.modules.knowledge.application.graph_ports import GraphUnitOfWork, TenantOntologies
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
from tracer.shared.errors import ConcurrencyConflictError, InvalidValueError, NotFoundError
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
            new = Assertion(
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
            problems = ontology.validate_relation(
                new.relation_key, nodes[source].type_key, nodes[target].type_key, new.properties
            )
            if problems:
                raise OntologyError(problems)

            # The same fact may have been stated about nodes merged into these two since.
            members = await uow.nodes.merged_into(tenant_id, {source, target})
            current = await uow.assertions.current(
                tenant_id,
                new.relation_key,
                {n for n, root in members.items() if root == source},
                {n for n, root in members.items() if root == target},
            )
            overlapping = [a for a in current if a.overlaps(new.valid_from, new.valid_to)]
            result = await self._record(uow, new, overlapping, statement.evidence)
            await uow.commit()
        return result

    async def _record(
        self,
        uow: GraphUnitOfWork,
        new: Assertion,
        overlapping: list[Assertion],
        evidence: Sequence[Evidence],
    ) -> StatementResult:
        # Belief never ends before it began, whatever two machines' clocks say.
        now = max([new.recorded_from, *(a.recorded_from for a in overlapping)])
        new = replace(new, recorded_from=now)
        for old in overlapping:
            if old.already_states(new) and not new.stronger_than(old):
                await uow.assertions.add_evidence(old, evidence, at=now)
                return StatementResult(Outcome.CORROBORATED, old)
        stronger = next((a for a in overlapping if a.stronger_than(new)), None)
        if stronger is not None:
            against = [Evidence(e.source_id, Stance.CONTRADICTS, e.excerpt) for e in evidence]
            if stronger.status is AssertionStatus.DISPUTED:
                await uow.assertions.add_evidence(stronger, against, at=now)
                return StatementResult(Outcome.DISPUTED, stronger)
            disputed = restated(
                stronger,
                AssertionStatus.DISPUTED,
                reason=f"a source stated something else ({new.status})",
                at=now,
                evidence=True,
            )
            await uow.assertions.replace([stronger], [(disputed, against)], at=now)
            return StatementResult(Outcome.DISPUTED, disputed)
        change = splice(new, overlapping)
        added = [*((kept, ()) for kept in change.keep), (change.new, evidence)]
        await uow.assertions.replace(change.close, added, at=now)
        outcome = Outcome.REVISED if change.close else Outcome.RECORDED
        return StatementResult(outcome, change.new)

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
