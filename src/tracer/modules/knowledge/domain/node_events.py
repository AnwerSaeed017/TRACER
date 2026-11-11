from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from tracer.modules.knowledge.domain.identity import Alias, ExternalIdentifier, GraphNodeId
from tracer.modules.knowledge.domain.ontology import OntologyPackageId
from tracer.shared.aggregate import DomainEvent
from tracer.shared.identifiers import EvidenceId, UserId


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeCreated(DomainEvent):
    EVENT_TYPE: ClassVar[str] = "knowledge.node_created"

    node_id: GraphNodeId
    type_key: str
    display_name: str
    properties: Mapping[str, Any]
    identifiers: frozenset[ExternalIdentifier]
    aliases: frozenset[Alias]
    validated_under: OntologyPackageId


@dataclass(frozen=True, slots=True, kw_only=True)
class NodePropertiesChanged(DomainEvent):
    EVENT_TYPE: ClassVar[str] = "knowledge.node_properties_changed"

    node_id: GraphNodeId
    display_name: str
    properties: Mapping[str, Any]
    validated_under: OntologyPackageId


@dataclass(frozen=True, slots=True, kw_only=True)
class IdentifierAssigned(DomainEvent):
    EVENT_TYPE: ClassVar[str] = "knowledge.identifier_assigned"

    node_id: GraphNodeId
    type_key: str
    identifier: ExternalIdentifier


@dataclass(frozen=True, slots=True, kw_only=True)
class AliasAdded(DomainEvent):
    EVENT_TYPE: ClassVar[str] = "knowledge.alias_added"

    node_id: GraphNodeId
    alias: Alias


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeMerged(DomainEvent):
    EVENT_TYPE: ClassVar[str] = "knowledge.node_merged"

    node_id: GraphNodeId
    survivor_id: GraphNodeId
    sequence: int
    merged_by: UserId
    reason: str
    evidence_ids: frozenset[EvidenceId]


@dataclass(frozen=True, slots=True, kw_only=True)
class NodeUnmerged(DomainEvent):
    EVENT_TYPE: ClassVar[str] = "knowledge.node_unmerged"

    node_id: GraphNodeId
    former_survivor_id: GraphNodeId
    sequence: int
    reversed_by: UserId
    reason: str
