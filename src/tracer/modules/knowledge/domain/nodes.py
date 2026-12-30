"""GraphNode: one canonical business entity (a supplier, a shipment, a warehouse ...).

    create ──► ACTIVE ──merge_into(survivor)──► MERGED ──unmerge──► ACTIVE

- Created only from a tenant's resolved ontology: unknown, abstract and deprecated types are
  refused, properties are validated, and the ontology snapshot that validated them is recorded.
- Property changes are validated against the ontology passed in (the tenant's current one) and
  record that snapshot; reads never re-validate (M3.1 compatibility keeps old data valid).
- Identifiers and aliases are only ever added. Duplicates are no-ops.
- A merge never deletes: the merged node keeps its identifiers, aliases and history and points
  at its survivor; a reversal is recorded on the same merge record.
- No node is ever more than MAX_MERGE_DEPTH merges away from its canonical node (see merge_into).

Size limits apply to *writes* only. The constructor does not enforce them: lowering a limit later
must never make stored nodes unreadable.
"""

import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any, ClassVar, Final

from tracer.modules.knowledge.domain.identity import (
    MAX_REASON_LENGTH,
    Alias,
    ExternalIdentifier,
    GraphNodeId,
    MergeRecord,
)
from tracer.modules.knowledge.domain.node_events import (
    AliasAdded,
    IdentifierAssigned,
    NodeCreated,
    NodeMerged,
    NodePropertiesChanged,
    NodeUnmerged,
)
from tracer.modules.knowledge.domain.ontology import OntologyError, OntologyPackageId
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.aggregate import AggregateRoot, ensure_status
from tracer.shared.clock import Clock
from tracer.shared.errors import BusinessRuleError, InvalidValueError
from tracer.shared.guards import require_text, require_utc
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

MAX_DISPLAY_NAME_LENGTH: Final = 300
# A real entity is known in a handful of systems (ERP, WMS, TMS, procurement portal, per-site
# codes, codes kept from a past ERP migration): tens, not hundreds. Every write reloads them all.
MAX_IDENTIFIERS_PER_NODE: Final = 100
# Trade names, abbreviations, former names, transliterations: again tens.
MAX_ALIASES_PER_NODE: Final = 100
# Properties are the entity's current description. Long documents are evidence
# (source_documents), not node properties. One maximal TEXT attribute (100,000 characters) fits.
MAX_PROPERTIES_BYTES: Final = 256 * 1024
# Lookups follow merged_into; a chain is bounded so every lookup is.
MAX_MERGE_DEPTH: Final = 32
_NAME = "graph node"


class NodeStatus(StrEnum):
    ACTIVE = "active"
    MERGED = "merged"


def _frozen_properties(properties: Mapping[str, object]) -> Mapping[str, Any]:
    """A private, read-only copy of plain JSON values (the caller cannot change it later)."""
    if not isinstance(properties, Mapping):
        raise InvalidValueError("properties must be an object")
    try:
        copied = json.loads(json.dumps(dict(properties)))
    except (TypeError, ValueError):
        raise InvalidValueError("properties must be plain JSON values") from None
    return MappingProxyType(copied)


def _validated(
    ontology: ResolvedOntology, tenant_id: TenantId, type_key: str, properties: Mapping[str, Any]
) -> None:
    if ontology.tenant_id != tenant_id:
        raise BusinessRuleError("a node must be validated with its own tenant's ontology")
    size = len(json.dumps(dict(properties), ensure_ascii=False).encode("utf-8"))
    if size > MAX_PROPERTIES_BYTES:
        raise InvalidValueError(
            f"properties are too large ({size} bytes; at most {MAX_PROPERTIES_BYTES}); "
            "long documents belong in evidence, not on the node"
        )
    problems = ontology.validate_properties(type_key, properties)
    if problems:
        raise OntologyError(problems)


def _within_limits(identifiers: frozenset[ExternalIdentifier], aliases: frozenset[Alias]) -> None:
    if len(identifiers) > MAX_IDENTIFIERS_PER_NODE:
        raise BusinessRuleError(f"a node has at most {MAX_IDENTIFIERS_PER_NODE} identifiers")
    if len(aliases) > MAX_ALIASES_PER_NODE:
        raise BusinessRuleError(f"a node has at most {MAX_ALIASES_PER_NODE} aliases")


class GraphNode(AggregateRoot):
    AGGREGATE_TYPE: ClassVar[str] = "graph_node"

    def __init__(
        self,
        *,
        node_id: GraphNodeId,
        tenant_id: TenantId,
        type_key: str,
        display_name: str,
        properties: Mapping[str, object],
        validated_under: OntologyPackageId,
        status: NodeStatus,
        merged_into: GraphNodeId | None,
        identifiers: frozenset[ExternalIdentifier],
        aliases: frozenset[Alias],
        merges: tuple[MergeRecord, ...],
        created_at: datetime,
        version: int = 0,
    ) -> None:
        """Rebuild a node from stored state. New nodes come from ``create``."""
        super().__init__(version=version)
        self._id = node_id
        self._tenant_id = tenant_id
        self._type_key = type_key
        self._display_name = require_text(
            display_name, "display_name", max_length=MAX_DISPLAY_NAME_LENGTH
        )
        self._properties = _frozen_properties(properties)
        self._validated_under = validated_under
        self._status = NodeStatus(status)
        self._merged_into = merged_into
        self._identifiers = frozenset(identifiers)
        self._aliases = frozenset(aliases)
        self._merges = tuple(merges)
        self._created_at = require_utc(created_at, "created_at")
        self._check_invariants()

    def _check_invariants(self) -> None:
        merged = self._status is NodeStatus.MERGED
        if merged != (self._merged_into is not None):
            raise InvalidValueError("a node points at a survivor exactly when it is merged")
        if self._merged_into == self._id:
            raise InvalidValueError("a node cannot be merged into itself")
        open_merges = [m for m in self._merges if not m.reversed]
        if len(open_merges) != (1 if merged else 0):
            raise InvalidValueError("a merged node has exactly one unreversed merge record")
        if merged and open_merges[0].survivor_id != self._merged_into:
            raise InvalidValueError("the open merge record must name the current survivor")
        if [m.sequence for m in self._merges] != list(range(1, len(self._merges) + 1)):
            raise InvalidValueError("merge records are numbered 1, 2, 3 ... in order")

    @classmethod
    def create(
        cls,
        *,
        tenant_id: TenantId,
        type_key: str,
        display_name: str,
        properties: Mapping[str, object],
        ontology: ResolvedOntology,
        clock: Clock,
        identifiers: Iterable[ExternalIdentifier] = (),
        aliases: Iterable[Alias] = (),
        node_id: GraphNodeId | None = None,
    ) -> "GraphNode":
        problems = ontology.creation_problems(type_key)
        if problems:
            raise OntologyError(problems)
        frozen = _frozen_properties(properties)
        _validated(ontology, tenant_id, type_key, frozen)
        identifiers, aliases = frozenset(identifiers), frozenset(aliases)
        _within_limits(identifiers, aliases)
        now = clock.now()
        node = cls(
            node_id=node_id or GraphNodeId.new(),
            tenant_id=tenant_id,
            type_key=type_key,
            display_name=display_name,
            properties=frozen,
            validated_under=ontology.snapshot_id,
            status=NodeStatus.ACTIVE,
            merged_into=None,
            identifiers=identifiers,
            aliases=aliases,
            merges=(),
            created_at=now,
        )
        node._record(
            NodeCreated(
                tenant_id=tenant_id,
                occurred_at=now,
                node_id=node.id,
                type_key=type_key,
                display_name=node.display_name,
                properties=node.properties,
                identifiers=node.identifiers,
                aliases=node.aliases,
                validated_under=node.validated_under,
            )
        )
        return node

    # ------------------------------------------------------------------ state

    @property
    def id(self) -> GraphNodeId:
        return self._id

    @property
    def tenant_id(self) -> TenantId:
        return self._tenant_id

    @property
    def type_key(self) -> str:
        return self._type_key

    @property
    def display_name(self) -> str:
        return self._display_name

    @property
    def properties(self) -> Mapping[str, Any]:
        return self._properties

    @property
    def validated_under(self) -> OntologyPackageId:
        return self._validated_under

    @property
    def status(self) -> NodeStatus:
        return self._status

    @property
    def merged_into(self) -> GraphNodeId | None:
        return self._merged_into

    @property
    def identifiers(self) -> frozenset[ExternalIdentifier]:
        return self._identifiers

    @property
    def aliases(self) -> frozenset[Alias]:
        return self._aliases

    @property
    def merges(self) -> tuple[MergeRecord, ...]:
        return self._merges

    @property
    def created_at(self) -> datetime:
        return self._created_at

    # ---------------------------------------------------------------- actions

    def change_properties(
        self,
        properties: Mapping[str, object],
        *,
        ontology: ResolvedOntology,
        clock: Clock,
        display_name: str | None = None,
    ) -> None:
        ensure_status(_NAME, self._status, "change", {NodeStatus.ACTIVE})
        frozen = _frozen_properties(properties)
        name = (
            self._display_name
            if display_name is None
            else require_text(display_name, "display_name", max_length=MAX_DISPLAY_NAME_LENGTH)
        )
        _validated(ontology, self._tenant_id, self._type_key, frozen)
        if dict(frozen) == dict(self._properties) and name == self._display_name:
            return
        self._properties = frozen
        self._display_name = name
        self._validated_under = ontology.snapshot_id
        self._record(
            NodePropertiesChanged(
                tenant_id=self._tenant_id,
                occurred_at=clock.now(),
                node_id=self._id,
                display_name=name,
                properties=frozen,
                validated_under=self._validated_under,
            )
        )

    def assign_identifier(self, identifier: ExternalIdentifier, clock: Clock) -> None:
        ensure_status(_NAME, self._status, "assign an identifier to", {NodeStatus.ACTIVE})
        if identifier in self._identifiers:
            return
        _within_limits(self._identifiers | {identifier}, self._aliases)
        self._identifiers = self._identifiers | {identifier}
        self._record(
            IdentifierAssigned(
                tenant_id=self._tenant_id,
                occurred_at=clock.now(),
                node_id=self._id,
                type_key=self._type_key,
                identifier=identifier,
            )
        )

    def add_alias(self, alias: Alias, clock: Clock) -> None:
        ensure_status(_NAME, self._status, "add an alias to", {NodeStatus.ACTIVE})
        if alias in self._aliases:
            return
        _within_limits(self._identifiers, self._aliases | {alias})
        self._aliases = self._aliases | {alias}
        self._record(
            AliasAdded(
                tenant_id=self._tenant_id, occurred_at=clock.now(), node_id=self._id, alias=alias
            )
        )

    def merge_into(
        self,
        survivor: "GraphNode",
        *,
        by: UserId,
        reason: str,
        evidence_ids: Iterable[EvidenceId],
        descendant_depth: int,
        clock: Clock,
    ) -> None:
        """Merge this node into ``survivor``.

        ``descendant_depth`` is the longest chain of nodes already merged into this one (0 if
        none). The survivor must be active, so it is canonical (depth 0): after the merge, the
        deepest node in this node's tree is ``descendant_depth + 1`` merges from its canonical
        node, and no other node's chain changes. Refusing when that exceeds MAX_MERGE_DEPTH keeps
        every chain bounded.
        """
        ensure_status(_NAME, self._status, "merge", {NodeStatus.ACTIVE})
        if survivor.id == self._id:
            raise BusinessRuleError("a node cannot be merged into itself")
        if survivor.tenant_id != self._tenant_id:
            raise BusinessRuleError("nodes of different tenants are never merged")
        if survivor.type_key != self._type_key:
            raise BusinessRuleError(
                f"only nodes of the same type are merged ({self._type_key} vs {survivor.type_key})"
            )
        if survivor.status is not NodeStatus.ACTIVE:
            raise BusinessRuleError("the survivor of a merge must be active")
        if descendant_depth < 0:
            raise InvalidValueError("descendant depth cannot be negative")
        if descendant_depth + 1 > MAX_MERGE_DEPTH:
            raise BusinessRuleError(
                f"this merge would put a node {descendant_depth + 1} merges away from its "
                f"canonical node (at most {MAX_MERGE_DEPTH}); merge the nodes at the end of the "
                "chain directly, or unmerge part of it first"
            )
        now = clock.now()
        record = MergeRecord(
            sequence=len(self._merges) + 1,
            survivor_id=survivor.id,
            merged_by=by,
            reason=require_text(reason, "reason", max_length=MAX_REASON_LENGTH),
            evidence_ids=frozenset(evidence_ids),
            merged_at=now,
        )
        self._merges = (*self._merges, record)
        self._status = NodeStatus.MERGED
        self._merged_into = survivor.id
        self._record(
            NodeMerged(
                tenant_id=self._tenant_id,
                occurred_at=now,
                node_id=self._id,
                survivor_id=survivor.id,
                sequence=record.sequence,
                merged_by=by,
                reason=record.reason,
                evidence_ids=record.evidence_ids,
            )
        )

    def unmerge(self, *, by: UserId, reason: str, clock: Clock) -> None:
        ensure_status(_NAME, self._status, "unmerge", {NodeStatus.MERGED})
        reason = require_text(reason, "reason", max_length=MAX_REASON_LENGTH)
        now = clock.now()
        *earlier, last = self._merges
        reversed_record = MergeRecord(
            sequence=last.sequence,
            survivor_id=last.survivor_id,
            merged_by=last.merged_by,
            reason=last.reason,
            evidence_ids=last.evidence_ids,
            merged_at=last.merged_at,
            reversed_by=by,
            reversal_reason=reason,
            reversed_at=now,
        )
        self._merges = (*earlier, reversed_record)
        self._status = NodeStatus.ACTIVE
        self._merged_into = None
        self._record(
            NodeUnmerged(
                tenant_id=self._tenant_id,
                occurred_at=now,
                node_id=self._id,
                former_survivor_id=last.survivor_id,
                sequence=last.sequence,
                reversed_by=by,
                reason=reason,
            )
        )
