"""The entity registry against real PostgreSQL: identity, aliases, merges, tenants, races."""

import asyncio
from itertools import pairwise
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.knowledge import attribute, tenant_content
from tests.support import T0
from tracer.modules.knowledge.adapters.persistence.unit_of_work import (
    SqlAlchemyGraphUnitOfWork,
    SqlAlchemyOntologyUnitOfWork,
)
from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.application.ontology_registry import OntologyRegistry
from tracer.modules.knowledge.domain.attributes import AttributeType
from tracer.modules.knowledge.domain.core_ontology import CORE_ONTOLOGY
from tracer.modules.knowledge.domain.identity import (
    Alias,
    ExternalIdentifier,
    IdentifierTakenError,
)
from tracer.modules.knowledge.domain.nodes import NodeStatus
from tracer.modules.knowledge.domain.ontology import (
    EntityTypeExtension,
    OntologyError,
    OntologyPackageId,
)
from tracer.shared.clock import FrozenClock
from tracer.shared.errors import (
    BusinessRuleError,
    ConcurrencyConflictError,
    DomainError,
    NotFoundError,
)
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

pytestmark = pytest.mark.integration

SAP_1 = ExternalIdentifier("sap", "SUP-001")
PORTAL_9 = ExternalIdentifier("procurement-portal", "9")
REVIEWER = UserId.new()


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(T0)


@pytest.fixture
def ontologies(sessions: async_sessionmaker[AsyncSession], clock: FrozenClock) -> OntologyRegistry:
    return OntologyRegistry(lambda: SqlAlchemyOntologyUnitOfWork(sessions), clock)


@pytest.fixture
def registry(
    sessions: async_sessionmaker[AsyncSession], ontologies: OntologyRegistry, clock: FrozenClock
) -> EntityRegistry:
    return EntityRegistry(lambda: SqlAlchemyGraphUnitOfWork(sessions, clock), ontologies, clock)


@pytest.fixture
async def core(ontologies: OntologyRegistry) -> OntologyPackageId:
    return (await ontologies.publish(CORE_ONTOLOGY, published_by="tests")).package.id


async def new_tenant(ontologies: OntologyRegistry, core: OntologyPackageId) -> TenantId:
    tenant = TenantId.new()
    await ontologies.publish(tenant_content(tenant, depends_on=(core,)), published_by="tests")
    return tenant


@pytest.fixture
async def tenant(ontologies: OntologyRegistry, core: OntologyPackageId) -> TenantId:
    return await new_tenant(ontologies, core)


async def register_supplier(
    registry: EntityRegistry,
    tenant: TenantId,
    *identifiers: ExternalIdentifier,
    name: str = "Acme Components",
    aliases: tuple[str, ...] = (),
) -> tuple[str, bool]:
    result = await registry.register(
        tenant,
        type_key="SUPPLIER",
        display_name=name,
        properties={"country": "PK"},
        identifiers=identifiers,
        aliases=[Alias(a) for a in aliases],
    )
    return str(result.node.id), result.created


async def scalar(sessions: async_sessionmaker[AsyncSession], sql: str, **params: object) -> object:
    async with sessions() as session:
        return (await session.execute(text(sql), params)).scalar_one()


# ------------------------------------------------------------------------- create


async def test_a_registered_node_round_trips_with_its_snapshot_and_event(
    registry: EntityRegistry,
    ontologies: OntologyRegistry,
    tenant: TenantId,
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    result = await registry.register(
        tenant,
        type_key="SUPPLIER",
        display_name="Acme Components",
        properties={"country": "PK", "risk_score": "0.25"},
        identifiers=[SAP_1],
        aliases=[Alias("ACME Ltd.")],
    )

    loaded = await registry.get(tenant, result.node.id)
    assert result.created
    assert (loaded.type_key, loaded.display_name) == ("SUPPLIER", "Acme Components")
    assert dict(loaded.properties) == {"country": "PK", "risk_score": "0.25"}
    assert loaded.identifiers == {SAP_1}
    assert loaded.aliases == {Alias("ACME Ltd.")}
    assert loaded.version == 1
    snapshot = (await ontologies.resolve_for_tenant(tenant)).snapshot_id
    assert loaded.validated_under == snapshot
    event_type = await scalar(
        sessions,
        "SELECT event_type FROM outbox_events WHERE aggregate_id = :id",
        id=result.node.id.value,
    )
    assert event_type == "knowledge.node_created"


async def test_invalid_nodes_are_refused_and_nothing_is_stored(
    registry: EntityRegistry, tenant: TenantId, sessions: async_sessionmaker[AsyncSession]
) -> None:
    for type_key, properties in [
        ("SPACESHIP", {}),
        ("FACILITY", {}),
        ("SUPPLIER", {"risk_score": "7"}),
    ]:
        with pytest.raises(OntologyError):
            await registry.register(
                tenant, type_key=type_key, display_name="x", properties=properties
            )
    assert await scalar(sessions, "SELECT count(*) FROM graph_nodes") == 0


async def test_a_tenant_without_an_ontology_cannot_register(
    registry: EntityRegistry, core: OntologyPackageId
) -> None:
    with pytest.raises(NotFoundError, match="no ontology"):
        await register_supplier(registry, TenantId.new(), SAP_1)


# ----------------------------------------------------------------------- identity


async def test_registering_a_known_identity_returns_the_same_node(
    registry: EntityRegistry, tenant: TenantId, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first = await register_supplier(registry, tenant, SAP_1)
    again = await register_supplier(registry, tenant, SAP_1, name="Acme (renamed upstream)")

    assert again == (first[0], False)
    assert await scalar(sessions, "SELECT count(*) FROM graph_nodes") == 1
    assert await scalar(sessions, "SELECT count(*) FROM outbox_events") == 1  # nothing new


async def test_the_same_key_is_a_different_entity_per_tenant_system_and_type(
    registry: EntityRegistry,
    ontologies: OntologyRegistry,
    core: OntologyPackageId,
    tenant: TenantId,
) -> None:
    other_tenant = await new_tenant(ontologies, core)
    a = await register_supplier(registry, tenant, SAP_1)
    b = await register_supplier(registry, other_tenant, SAP_1)
    c = await register_supplier(registry, tenant, ExternalIdentifier("oracle", "SUP-001"))
    d = await registry.register(
        tenant, type_key="CARRIER", display_name="Acme Freight", properties={}, identifiers=[SAP_1]
    )

    ids = {a[0], b[0], c[0], str(d.node.id)}
    assert len(ids) == 4
    assert all(created for _, created in (a, b, c))
    assert d.created


async def test_a_new_identifier_for_a_known_node_is_assigned_to_it(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    node_id, _ = await register_supplier(registry, tenant, SAP_1)
    again = await register_supplier(registry, tenant, SAP_1, PORTAL_9)

    assert again == (node_id, False)
    found = await registry.find_by_identifier(tenant, "SUPPLIER", PORTAL_9)
    assert found is not None
    assert str(found.id) == node_id


async def test_identifiers_naming_two_different_nodes_are_refused(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    await register_supplier(registry, tenant, SAP_1)
    await register_supplier(registry, tenant, PORTAL_9)
    with pytest.raises(IdentifierTakenError):
        await register_supplier(registry, tenant, SAP_1, PORTAL_9)


async def test_an_identifier_cannot_be_assigned_to_a_second_node(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    await register_supplier(registry, tenant, SAP_1)
    other = await registry.register(
        tenant, type_key="SUPPLIER", display_name="Other", properties={}
    )

    with pytest.raises(IdentifierTakenError, match="sap:SUP-001"):
        await registry.assign_identifier(tenant, other.node.id, SAP_1)
    reloaded = await registry.get(tenant, other.node.id)
    assert (reloaded.identifiers, reloaded.version) == (frozenset(), 1)  # rolled back


async def test_concurrent_registration_of_one_identity_creates_one_node(
    registry: EntityRegistry, tenant: TenantId, sessions: async_sessionmaker[AsyncSession]
) -> None:
    results = await asyncio.gather(*(register_supplier(registry, tenant, SAP_1) for _ in range(6)))

    assert len({node_id for node_id, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    assert await scalar(sessions, "SELECT count(*) FROM graph_nodes") == 1
    assert await scalar(sessions, "SELECT count(*) FROM graph_node_identifiers") == 1


async def test_a_stale_update_is_a_concurrency_conflict(
    registry: EntityRegistry, tenant: TenantId, sessions: async_sessionmaker[AsyncSession]
) -> None:
    result = await registry.register(tenant, type_key="SUPPLIER", display_name="A", properties={})
    clock = FrozenClock(T0)
    async with SqlAlchemyGraphUnitOfWork(sessions, clock) as uow:
        stale = await uow.nodes.get(tenant, result.node.id)
    await registry.add_alias(tenant, result.node.id, Alias("First writer"))

    assert stale is not None
    stale.add_alias(Alias("Second writer"), clock)
    async with SqlAlchemyGraphUnitOfWork(sessions, clock) as uow:
        with pytest.raises(ConcurrencyConflictError):
            await uow.nodes.update(stale)


# ------------------------------------------------------------------------ aliases


async def test_aliases_are_candidates_never_identity(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    a, _ = await register_supplier(registry, tenant, SAP_1, aliases=("ACME Ltd.",))
    b, created = await register_supplier(registry, tenant, PORTAL_9, aliases=("Acme  ltd",))
    assert created  # the shared name did not make it the same entity

    found = await registry.find_by_alias(tenant, "acme LTD")
    assert sorted(str(c.node.id) for c in found.candidates) == sorted([a, b])  # ambiguity kept
    assert found.complete
    assert found.unique is None
    for unknown in ("Unknown Corp", "..."):
        nothing = await registry.find_by_alias(tenant, unknown)
        assert (nothing.candidates, nothing.complete) == ((), True)


async def test_a_partial_alias_page_never_claims_a_unique_match(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    expected = {(await register_supplier(registry, tenant, aliases=("Acme",)))[0] for _ in range(3)}

    first = await registry.find_by_alias(tenant, "acme", limit=1)
    assert (first.has_more, first.complete, first.unique) == (True, False, None)

    seen, page = {str(first.candidates[0].node.id)}, first
    while page.has_more:
        page = await registry.find_by_alias(tenant, "acme", limit=1, after=page.next_after)
        seen |= {str(c.node.id) for c in page.candidates}
    assert seen == expected
    assert page.unique is None  # the last page alone is not every candidate


# ------------------------------------------------------------------------- merges


async def test_merge_is_audited_followed_by_lookups_and_reversible(
    registry: EntityRegistry, tenant: TenantId, sessions: async_sessionmaker[AsyncSession]
) -> None:
    dup = (await registry.register(
        tenant, type_key="SUPPLIER", display_name="ACME", properties={},
        identifiers=[PORTAL_9], aliases=[Alias("Acme")],
    )).node  # fmt: skip
    keep = (await registry.register(
        tenant, type_key="SUPPLIER", display_name="Acme Components", properties={},
        identifiers=[SAP_1], aliases=[Alias("ACME")],
    )).node  # fmt: skip
    evidence = EvidenceId.new()

    merged = await registry.merge(
        tenant, dup.id, into=keep.id, by=REVIEWER, reason="same NTN", evidence_ids=[evidence]
    )

    assert (merged.status, merged.merged_into) == (NodeStatus.MERGED, keep.id)
    found = await registry.find_by_identifier(tenant, "SUPPLIER", PORTAL_9)
    assert found is not None
    assert found.id == keep.id
    by_alias = await registry.find_by_alias(tenant, "acme")
    assert by_alias.unique is not None
    assert by_alias.unique.id == keep.id  # two spellings, one canonical node
    assert by_alias.candidates[0].matched_node_ids == {dup.id, keep.id}  # provenance kept
    stored = await registry.get(tenant, dup.id)
    assert stored.identifiers == {PORTAL_9}  # identity stays with the merged node
    [record] = stored.merges
    assert (record.merged_by, record.reason, record.evidence_ids) == (
        REVIEWER,
        "same NTN",
        frozenset({evidence}),
    )

    await registry.unmerge(tenant, dup.id, by=REVIEWER, reason="different legal entities")
    again = await registry.find_by_identifier(tenant, "SUPPLIER", PORTAL_9)
    assert again is not None
    assert again.id == dup.id
    await registry.merge(
        tenant, dup.id, into=keep.id, by=REVIEWER, reason="re-checked", evidence_ids=[]
    )
    history = await scalar(
        sessions,
        "SELECT string_agg(sequence || ':' || (reversed_at IS NOT NULL), ',' ORDER BY sequence) "
        "FROM graph_node_merges WHERE node_id = :id",
        id=dup.id.value,
    )
    assert history == "1:true,2:false"  # nothing deleted, both merges kept


async def test_registering_a_merged_nodes_identity_answers_with_the_survivor(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    dup = (await registry.register(
        tenant, type_key="SUPPLIER", display_name="Dup", properties={}, identifiers=[PORTAL_9]
    )).node  # fmt: skip
    keep = (await registry.register(
        tenant, type_key="SUPPLIER", display_name="Keep", properties={}, identifiers=[SAP_1]
    )).node  # fmt: skip
    await registry.merge(tenant, dup.id, into=keep.id, by=REVIEWER, reason="same", evidence_ids=[])

    # PORTAL_9 is known through the merged node: it stays there, not re-assigned to the survivor.
    assert await register_supplier(registry, tenant, PORTAL_9, SAP_1) == (str(keep.id), False)
    assert (await registry.get(tenant, keep.id)).identifiers == {SAP_1}
    assert (await registry.get(tenant, dup.id)).identifiers == {PORTAL_9}


async def test_opposite_concurrent_merges_cannot_form_a_cycle(
    registry: EntityRegistry, tenant: TenantId
) -> None:
    a = (await registry.register(tenant, type_key="SUPPLIER", display_name="A", properties={})).node
    b = (await registry.register(tenant, type_key="SUPPLIER", display_name="B", properties={})).node

    outcomes = await asyncio.gather(
        registry.merge(tenant, a.id, into=b.id, by=REVIEWER, reason="x", evidence_ids=[]),
        registry.merge(tenant, b.id, into=a.id, by=REVIEWER, reason="x", evidence_ids=[]),
        return_exceptions=True,
    )

    failures = [o for o in outcomes if isinstance(o, BaseException)]
    assert len(failures) == 1, outcomes
    assert isinstance(failures[0], DomainError), outcomes
    statuses = {(await registry.get(tenant, n.id)).status for n in (a, b)}
    assert statuses == {NodeStatus.ACTIVE, NodeStatus.MERGED}
    canonical_a = await registry.canonical(tenant, a.id)
    assert canonical_a.id == (await registry.canonical(tenant, b.id)).id


async def test_merge_depth_counts_the_whole_tree_and_is_bounded(
    registry: EntityRegistry, tenant: TenantId, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A small limit keeps the test fast; the rule is the same at 32.
    for module in ("application.entity_registry", "domain.nodes"):
        monkeypatch.setattr(f"tracer.modules.knowledge.{module}.MAX_MERGE_DEPTH", 2)
    nodes = [
        (await registry.register(tenant, type_key="SUPPLIER", display_name=n, properties={})).node
        for n in "ABCD"
    ]
    for node, survivor in pairwise(nodes[:3]):  # A -> B -> C
        await registry.merge(
            tenant, node.id, into=survivor.id, by=REVIEWER, reason="same", evidence_ids=[]
        )
    assert (await registry.canonical(tenant, nodes[0].id)).id == nodes[2].id

    with pytest.raises(BusinessRuleError, match="3 merges away"):
        await registry.merge(
            tenant, nodes[2].id, into=nodes[3].id, by=REVIEWER, reason="same", evidence_ids=[]
        )


async def test_merge_requires_the_same_type(registry: EntityRegistry, tenant: TenantId) -> None:
    supplier = await registry.register(tenant, type_key="SUPPLIER", display_name="A", properties={})
    carrier = await registry.register(tenant, type_key="CARRIER", display_name="A", properties={})
    with pytest.raises(BusinessRuleError, match="same type"):
        await registry.merge(
            tenant, supplier.node.id, into=carrier.node.id, by=REVIEWER, reason="x", evidence_ids=[]
        )


# ---------------------------------------------------------------------- tenancy


async def test_every_lookup_is_tenant_scoped(
    registry: EntityRegistry,
    ontologies: OntologyRegistry,
    core: OntologyPackageId,
    tenant: TenantId,
) -> None:
    other = await new_tenant(ontologies, core)
    mine = (await registry.register(
        tenant, type_key="SUPPLIER", display_name="Acme", properties={},
        identifiers=[SAP_1], aliases=[Alias("Acme")],
    )).node  # fmt: skip
    theirs = (
        await registry.register(other, type_key="SUPPLIER", display_name="Beta", properties={})
    ).node

    with pytest.raises(NotFoundError):
        await registry.get(other, mine.id)
    assert await registry.find_by_identifier(other, "SUPPLIER", SAP_1) is None
    assert (await registry.find_by_alias(other, "acme")).candidates == ()
    with pytest.raises(NotFoundError):
        await registry.merge(
            tenant, mine.id, into=theirs.id, by=REVIEWER, reason="x", evidence_ids=[]
        )


async def test_the_database_refuses_links_across_tenants(
    registry: EntityRegistry, tenant: TenantId, sessions: async_sessionmaker[AsyncSession]
) -> None:
    node = (
        await registry.register(tenant, type_key="SUPPLIER", display_name="A", properties={})
    ).node
    async with sessions() as session:
        with pytest.raises(IntegrityError, match="fk_graph_node_identifiers_tenant_id_node_id"):
            await session.execute(
                text(
                    "INSERT INTO graph_node_identifiers "
                    "(tenant_id, source_system, type_key, external_key, node_id, assigned_at) "
                    "VALUES (:other, 'sap', 'SUPPLIER', 'X', :node, now())"
                ),
                {"other": uuid4(), "node": node.id.value},
            )


# --------------------------------------------------------------------- ontology


async def test_a_property_change_validates_against_and_records_the_current_ontology(
    registry: EntityRegistry,
    ontologies: OntologyRegistry,
    core: OntologyPackageId,
    tenant: TenantId,
) -> None:
    node = (
        await registry.register(tenant, type_key="SUPPLIER", display_name="A", properties={})
    ).node
    v1 = node.validated_under
    with pytest.raises(OntologyError, match="unknown attribute acme_tier"):
        await registry.change_properties(tenant, node.id, {"acme_tier": "gold"})

    tier = EntityTypeExtension(
        "SUPPLIER", attributes=(attribute("acme_tier", AttributeType.STRING),)
    )
    v2 = await ontologies.publish(
        tenant_content(tenant, depends_on=(core,), extensions=(tier,)), published_by="tests"
    )
    changed = await registry.change_properties(tenant, node.id, {"acme_tier": "gold"})

    assert changed.validated_under == v2.package.id != v1
    assert (await registry.get(tenant, node.id)).properties["acme_tier"] == "gold"
