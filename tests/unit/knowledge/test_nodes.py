"""GraphNode: creation from the ontology, property changes, identity, merge and unmerge."""

from dataclasses import replace
from datetime import timedelta

import pytest

from tests.knowledge import CORE, attribute, published, tenant_content
from tests.support import T0
from tracer.modules.knowledge.domain.attributes import AttributeType
from tracer.modules.knowledge.domain.core_ontology import CORE_ONTOLOGY
from tracer.modules.knowledge.domain.identity import Alias, ExternalIdentifier, GraphNodeId
from tracer.modules.knowledge.domain.node_events import (
    AliasAdded,
    IdentifierAssigned,
    NodeCreated,
    NodeMerged,
    NodePropertiesChanged,
    NodeUnmerged,
)
from tracer.modules.knowledge.domain.nodes import GraphNode, NodeStatus
from tracer.modules.knowledge.domain.ontology import EntityTypeDefinition, OntologyError
from tracer.modules.knowledge.domain.resolved import ResolvedOntology
from tracer.shared.clock import FrozenClock
from tracer.shared.errors import BusinessRuleError, InvalidTransitionError, InvalidValueError
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

TENANT = TenantId.new()
COLD_ROOM = EntityTypeDefinition(
    "acme.COLD_ROOM",
    "Cold room",
    parent="WAREHOUSE",
    attributes=(attribute("max_celsius", AttributeType.INTEGER, required=True),),
)
ONTOLOGY = ResolvedOntology([CORE, published(tenant_content(TENANT, entity_types=(COLD_ROOM,)))])
SAP_1 = ExternalIdentifier("sap", "SUP-001")
USER = UserId.new()


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(T0)


def supplier(clock: FrozenClock, **changes: object) -> GraphNode:
    values: dict[str, object] = {
        "tenant_id": TENANT,
        "type_key": "SUPPLIER",
        "display_name": "Acme Components",
        "properties": {"country": "PK"},
        "ontology": ONTOLOGY,
        "clock": clock,
        "identifiers": [SAP_1],
        "aliases": [Alias("ACME Ltd.")],
    } | changes
    return GraphNode.create(**values)  # type: ignore[arg-type]


def committed(node: GraphNode) -> GraphNode:
    node.mark_events_committed()
    return node


class TestCreate:
    def test_a_valid_node_records_what_validated_it(self, clock: FrozenClock) -> None:
        node = supplier(clock)

        assert node.status is NodeStatus.ACTIVE
        assert node.validated_under == ONTOLOGY.snapshot_id
        assert node.identifiers == {SAP_1}
        assert node.aliases == {Alias("ACME Ltd.")}
        [event] = node.pending_events
        assert isinstance(event, NodeCreated)
        assert (event.node_id, event.validated_under) == (node.id, ONTOLOGY.snapshot_id)

    def test_a_subtype_accepts_inherited_attributes(self, clock: FrozenClock) -> None:
        node = supplier(
            clock,
            type_key="acme.COLD_ROOM",
            properties={"city": "Lahore", "storage_condition": "chilled", "max_celsius": 4},
        )
        assert node.properties["city"] == "Lahore"

    @pytest.mark.parametrize(
        ("type_key", "problem"),
        [
            ("SPACESHIP", "unknown entity type SPACESHIP"),
            ("FACILITY", "FACILITY is abstract"),
        ],
    )
    def test_unknown_and_abstract_types_are_refused(
        self, clock: FrozenClock, type_key: str, problem: str
    ) -> None:
        with pytest.raises(OntologyError, match=problem):
            supplier(clock, type_key=type_key, properties={})

    def test_a_deprecated_type_refuses_new_nodes(self, clock: FrozenClock) -> None:
        deprecated = published(
            replace(
                CORE_ONTOLOGY,
                entity_types=tuple(
                    replace(t, deprecated=True) if t.key == "SUPPLIER" else t
                    for t in CORE_ONTOLOGY.entity_types
                ),
            )
        )
        tenant_ontology = ResolvedOntology(
            [deprecated, published(tenant_content(TENANT, depends_on=(deprecated.id,)))]
        )
        with pytest.raises(OntologyError, match="deprecated"):
            supplier(clock, ontology=tenant_ontology)

    def test_invalid_and_missing_attributes_are_refused(self, clock: FrozenClock) -> None:
        with pytest.raises(OntologyError, match="risk_score"):
            supplier(clock, properties={"risk_score": "7"})
        with pytest.raises(OntologyError, match="max_celsius"):
            supplier(clock, type_key="acme.COLD_ROOM", properties={"city": "Lahore"})
        with pytest.raises(OntologyError, match="unknown attribute colour"):
            supplier(clock, properties={"colour": "red"})

    def test_another_tenants_ontology_is_refused(self, clock: FrozenClock) -> None:
        with pytest.raises(BusinessRuleError, match="its own tenant's ontology"):
            supplier(clock, tenant_id=TenantId.new())

    def test_properties_are_copied_and_read_only(self, clock: FrozenClock) -> None:
        given = {"country": "PK"}
        node = supplier(clock, properties=given)
        given["country"] = "DE"
        assert node.properties["country"] == "PK"
        with pytest.raises(TypeError):
            node.properties["country"] = "DE"  # type: ignore[index]

    def test_properties_must_be_plain_json(self, clock: FrozenClock) -> None:
        with pytest.raises(InvalidValueError, match="plain JSON"):
            supplier(clock, properties={"country": object()})


class TestRebuild:
    def test_the_constructor_rechecks_merge_invariants(self, clock: FrozenClock) -> None:
        node = supplier(clock)
        state = {
            "node_id": node.id,
            "tenant_id": TENANT,
            "type_key": "SUPPLIER",
            "display_name": "Acme",
            "properties": {},
            "validated_under": node.validated_under,
            "identifiers": frozenset(),
            "aliases": frozenset(),
            "merges": (),
            "created_at": T0,
        }
        with pytest.raises(InvalidValueError, match="exactly when it is merged"):
            GraphNode(**state, status=NodeStatus.MERGED, merged_into=None)  # type: ignore[arg-type]
        with pytest.raises(InvalidValueError, match="unreversed merge record"):
            GraphNode(**state, status=NodeStatus.MERGED, merged_into=GraphNodeId.new())  # type: ignore[arg-type]
        with pytest.raises(InvalidValueError, match="into itself"):
            GraphNode(**state, status=NodeStatus.MERGED, merged_into=node.id)  # type: ignore[arg-type]


class TestChanges:
    def test_changing_properties_records_the_ontology_used(self, clock: FrozenClock) -> None:
        node = committed(supplier(clock))
        newer = ResolvedOntology([CORE, published(tenant_content(TENANT), version=2)])

        node.change_properties({"country": "DE"}, ontology=newer, clock=clock, display_name="Acme")

        assert (node.properties["country"], node.display_name) == ("DE", "Acme")
        assert node.validated_under == newer.snapshot_id
        [event] = node.pending_events
        assert isinstance(event, NodePropertiesChanged)

    def test_an_identical_change_is_a_no_op(self, clock: FrozenClock) -> None:
        node = committed(supplier(clock))
        node.change_properties({"country": "PK"}, ontology=ONTOLOGY, clock=clock)
        assert node.pending_events == ()

    def test_an_invalid_change_changes_nothing(self, clock: FrozenClock) -> None:
        node = committed(supplier(clock))
        with pytest.raises(OntologyError):
            node.change_properties({"country": "PAKISTAN"}, ontology=ONTOLOGY, clock=clock)
        assert node.properties["country"] == "PK"
        assert node.pending_events == ()

    def test_identifiers_and_aliases_are_added_once(self, clock: FrozenClock) -> None:
        node = committed(supplier(clock))
        portal = ExternalIdentifier("procurement-portal", "991")

        node.assign_identifier(portal, clock)
        node.assign_identifier(portal, clock)  # duplicate: no-op
        node.add_alias(Alias("Acme Components (Pvt) Ltd"), clock)
        node.add_alias(Alias("ACME Ltd."), clock)  # already there: no-op

        assert node.identifiers == {SAP_1, portal}
        assert [type(e) for e in node.pending_events] == [IdentifierAssigned, AliasAdded]


class TestMerge:
    def pair(self, clock: FrozenClock) -> tuple[GraphNode, GraphNode]:
        duplicate = committed(supplier(clock, identifiers=[ExternalIdentifier("portal", "9")]))
        survivor = committed(supplier(clock))
        return duplicate, survivor

    def test_a_merge_is_audited_and_keeps_identity(self, clock: FrozenClock) -> None:
        duplicate, survivor = self.pair(clock)
        evidence = EvidenceId.new()

        duplicate.merge_into(
            survivor,
            by=USER,
            reason="same tax id",
            evidence_ids=[evidence],
            descendant_depth=0,
            clock=clock,
        )

        assert (duplicate.status, duplicate.merged_into) == (NodeStatus.MERGED, survivor.id)
        assert duplicate.identifiers == {ExternalIdentifier("portal", "9")}  # kept, not moved
        [record] = duplicate.merges
        assert (record.sequence, record.merged_by, record.evidence_ids) == (
            1,
            USER,
            frozenset({evidence}),
        )
        [event] = duplicate.pending_events
        assert isinstance(event, NodeMerged)

    def test_a_merged_node_refuses_further_changes(self, clock: FrozenClock) -> None:
        duplicate, survivor = self.pair(clock)
        duplicate.merge_into(
            survivor, by=USER, reason="same", evidence_ids=[], descendant_depth=0, clock=clock
        )
        with pytest.raises(InvalidTransitionError, match="it is merged"):
            duplicate.add_alias(Alias("Other"), clock)
        with pytest.raises(InvalidTransitionError):
            duplicate.merge_into(
                survivor, by=USER, reason="again", evidence_ids=[], descendant_depth=0, clock=clock
            )

    def test_merge_rules(self, clock: FrozenClock) -> None:
        duplicate, survivor = self.pair(clock)
        carrier = committed(supplier(clock, type_key="CARRIER", properties={}))
        with pytest.raises(BusinessRuleError, match="into itself"):
            duplicate.merge_into(
                duplicate, by=USER, reason="x", evidence_ids=[], descendant_depth=0, clock=clock
            )
        with pytest.raises(BusinessRuleError, match="same type"):
            duplicate.merge_into(
                carrier, by=USER, reason="x", evidence_ids=[], descendant_depth=0, clock=clock
            )
        third = supplier(clock, identifiers=[])
        survivor.merge_into(
            third, by=USER, reason="x", evidence_ids=[], descendant_depth=0, clock=clock
        )
        with pytest.raises(BusinessRuleError, match="must be active"):
            duplicate.merge_into(
                survivor, by=USER, reason="x", evidence_ids=[], descendant_depth=0, clock=clock
            )
        assert duplicate.status is NodeStatus.ACTIVE
        assert duplicate.pending_events == ()

    def test_nodes_of_different_tenants_are_never_merged(self, clock: FrozenClock) -> None:
        duplicate, _ = self.pair(clock)
        other_tenant = TenantId.new()
        other_ontology = ResolvedOntology([CORE, published(tenant_content(other_tenant))])
        foreign = supplier(clock, tenant_id=other_tenant, ontology=other_ontology)
        with pytest.raises(BusinessRuleError, match="different tenants"):
            duplicate.merge_into(
                foreign, by=USER, reason="x", evidence_ids=[], descendant_depth=0, clock=clock
            )

    def test_unmerge_reverses_and_keeps_history(self, clock: FrozenClock) -> None:
        duplicate, survivor = self.pair(clock)
        duplicate.merge_into(
            survivor, by=USER, reason="same", evidence_ids=[], descendant_depth=0, clock=clock
        )
        clock.advance(timedelta(hours=1))
        reviewer = UserId.new()

        duplicate.unmerge(by=reviewer, reason="different legal entities", clock=clock)

        assert (duplicate.status, duplicate.merged_into) == (NodeStatus.ACTIVE, None)
        [record] = duplicate.merges
        assert record.reason == "same"  # original kept
        assert (record.reversed_by, record.reversed_at) == (reviewer, T0 + timedelta(hours=1))
        assert [type(e) for e in duplicate.pending_events] == [NodeMerged, NodeUnmerged]

        duplicate.merge_into(
            survivor, by=USER, reason="re-merged", evidence_ids=[], descendant_depth=0, clock=clock
        )
        assert [m.sequence for m in duplicate.merges] == [1, 2]

    def test_an_active_node_cannot_be_unmerged(self, clock: FrozenClock) -> None:
        duplicate, _ = self.pair(clock)
        with pytest.raises(InvalidTransitionError):
            duplicate.unmerge(by=USER, reason="x", clock=clock)
