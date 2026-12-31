"""What TRACER knows: entities, how they are related, since when, and which document says so."""

from datetime import UTC, datetime
from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import AwareDatetime, ValidationError

from tracer.entrypoints.http.body import read_limited_body
from tracer.entrypoints.http.dependencies import ContainerDep, PrincipalDep
from tracer.entrypoints.http.schemas.knowledge import (
    AttributeOut,
    DocumentOut,
    EdgeOut,
    EntityTypeOut,
    NeighbourhoodOut,
    NodeDetailOut,
    NodeOut,
    NodePageOut,
    OntologyOut,
    RelationTypeOut,
)
from tracer.entrypoints.http.schemas.master_data import ImportReportOut, MasterDataIn
from tracer.modules.governance.domain.access import Role
from tracer.modules.ingestion.domain.source_document import SourceDocumentId
from tracer.modules.knowledge.application.entity_resolver import Mention
from tracer.modules.knowledge.application.graph_explorer import Walk
from tracer.modules.knowledge.domain.attributes import AttributeDefinition
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.shared.errors import NotFoundError

router = APIRouter(prefix="/api/v1", tags=["knowledge"])

MAX_IMPORT_BYTES = 20 * 1024 * 1024


@router.get("/ontology", summary="The kinds of things and relations this tenant can describe")
async def ontology(container: ContainerDep, by: PrincipalDep) -> OntologyOut:
    resolved = await container.ontology_registry.resolve_for_tenant(by.tenant_id)
    entity_types = [resolved.entity_type(k) for k in sorted(resolved.entity_type_keys)]
    relations = [resolved.relation_type(k) for k in sorted(resolved.relation_type_keys)]
    return OntologyOut(
        packages=[p.label() for p in resolved.packages],
        entity_types=[
            EntityTypeOut(
                key=t.key,
                name=t.definition.display_name,
                description=t.definition.description,
                parent=t.definition.parent,
                abstract=t.abstract,
                attributes=[_attribute(a) for a in t.attributes.values()],
            )
            for t in entity_types
        ],
        relation_types=[
            RelationTypeOut(
                key=r.key,
                name=r.definition.display_name,
                description=r.definition.description,
                source_types=sorted(r.definition.source_types),
                target_types=sorted(r.definition.target_types),
                attributes=[_attribute(a) for a in r.definition.attributes],
            )
            for r in relations
        ],
    )


@router.get("/graph/counts", summary="How many entities of each type are known")
async def counts(container: ContainerDep, by: PrincipalDep) -> dict[str, int]:
    return await container.graph_explorer.count_by_type(by.tenant_id)


@router.get("/graph/nodes", summary="Find an entity by code or name, or list a type")
async def find_nodes(
    container: ContainerDep,
    by: PrincipalDep,
    q: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    type: Annotated[str | None, Query(max_length=80)] = None,
    after: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> NodePageOut:
    if q is not None:
        found = await container.entity_resolver.resolve(by.tenant_id, Mention(q, type))
        return NodePageOut(
            items=[_node(n) for n in found.candidates],
            next_cursor=None,
            certainty=found.certainty.value,
        )
    nodes = await container.graph_explorer.browse(
        by.tenant_id, type, after=GraphNodeId(after) if after else None, limit=limit + 1
    )
    page = nodes[:limit]
    return NodePageOut(
        items=[_node(n) for n in page],
        next_cursor=page[-1].id.value if len(nodes) > limit else None,
    )


@router.get("/graph/nodes/{node_id}", summary="An entity and what surrounds it, at any time")
async def neighbourhood(
    node_id: UUID,
    container: ContainerDep,
    by: PrincipalDep,
    depth: Annotated[int, Query(ge=0, le=4)] = 1,
    valid_at: AwareDatetime | None = None,
    known_at: AwareDatetime | None = None,
) -> NeighbourhoodOut:
    """``valid_at``: as it was in the world then. ``known_at``: as TRACER believed it then."""
    center = await container.entity_registry.canonical(by.tenant_id, GraphNodeId(node_id))
    found = await container.graph_explorer.walk(
        by.tenant_id,
        Walk(
            seeds=frozenset({center.id}),
            max_depth=depth,
            valid_at=_utc(valid_at),
            known_at=_utc(known_at),
        ),
    )
    evidence = await container.graph_explorer.evidence(by.tenant_id, [e.id for e in found.edges])
    return NeighbourhoodOut(
        center=NodeDetailOut(
            **_node(center).model_dump(),
            properties=dict(center.properties),
            aliases=sorted(a.text for a in center.aliases),
        ),
        nodes=[_node(n, found.depth[i]) for i, n in found.nodes.items()],
        edges=[
            EdgeOut(
                id=e.id.value,
                relation=e.relation_key,
                source=e.source_id.value,
                target=e.target_id.value,
                status=e.status.value,
                confidence=None if e.confidence is None else str(e.confidence),
                properties=dict(e.properties),
                valid_from=e.valid_from,
                valid_to=e.valid_to,
                recorded_from=e.recorded_from,
                evidence=[s.source_id.value for s in evidence.get(e.id, ())],
            )
            for e in found.edges
            if e.source_id in found.nodes and e.target_id in found.nodes
        ],
        truncated=found.truncated,
    )


@router.get("/documents/{document_id}", summary="A source document, as text")
async def document(document_id: UUID, container: ContainerDep, by: PrincipalDep) -> DocumentOut:
    found = await container.documents.read(by.tenant_id, [SourceDocumentId(document_id)])
    if not found:
        raise NotFoundError(f"document {document_id} does not exist")
    d = found[0]
    return DocumentOut(
        id=d.document_id.value,
        channel=d.channel,
        source=d.source_name,
        title=d.title,
        text=d.text,
        received_at=d.received_at,
    )


@router.post(
    "/master-data",
    status_code=HTTPStatus.OK,
    summary="Import suppliers, stock, shipments and orders (repeatable)",
)
async def import_master_data(
    request: Request, container: ContainerDep, by: PrincipalDep
) -> ImportReportOut:
    by.require(Role.CONNECTOR)
    content = await read_limited_body(request, MAX_IMPORT_BYTES)
    try:
        data = MasterDataIn.model_validate_json(content)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from None
    report = await data.load(container, by.tenant_id, content)
    return ImportReportOut.model_validate(report, from_attributes=True)


def _node(node: GraphNode, depth: int = 0) -> NodeOut:
    return NodeOut(
        id=node.id.value,
        type=node.type_key,
        label=node.display_name,
        keys=sorted(f"{i.source_system}:{i.external_key}" for i in node.identifiers),
        depth=depth,
    )


def _attribute(attribute: AttributeDefinition) -> AttributeOut:
    return AttributeOut(name=attribute.name, kind=attribute.type.value, required=attribute.required)


def _utc(moment: datetime | None) -> datetime | None:
    return None if moment is None else moment.astimezone(UTC)
