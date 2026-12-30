from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class NodeOut(BaseModel):
    id: UUID
    type: str
    label: str
    keys: list[str]  # what other systems call it: "erp:SHIP-501"
    depth: int = 0


class NodeDetailOut(NodeOut):
    properties: dict[str, Any]
    aliases: list[str]


class NodePageOut(BaseModel):
    items: list[NodeOut]
    next_cursor: UUID | None
    certainty: str | None = None  # for a search: resolved, ambiguous or unknown


class EdgeOut(BaseModel):
    id: UUID
    relation: str
    source: UUID
    target: UUID
    status: str
    confidence: str | None
    properties: dict[str, Any]
    valid_from: datetime | None
    valid_to: datetime | None
    recorded_from: datetime
    evidence: list[UUID]


class NeighbourhoodOut(BaseModel):
    center: NodeDetailOut
    nodes: list[NodeOut]
    edges: list[EdgeOut]
    truncated: bool


class DocumentOut(BaseModel):
    id: UUID
    channel: str
    source: str
    title: str
    text: str
    received_at: datetime


class AttributeOut(BaseModel):
    name: str
    kind: str
    required: bool


class EntityTypeOut(BaseModel):
    key: str
    name: str
    description: str
    parent: str | None
    abstract: bool
    attributes: list[AttributeOut]


class RelationTypeOut(BaseModel):
    key: str
    name: str
    description: str
    source_types: list[str]
    target_types: list[str]
    attributes: list[AttributeOut]


class OntologyOut(BaseModel):
    packages: list[str]
    entity_types: list[EntityTypeOut]
    relation_types: list[RelationTypeOut]
