"""The assertion ledger, traversal and resolution against real PostgreSQL."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.knowledge import tenant_content
from tests.support import T0
from tracer.modules.knowledge.adapters.persistence.unit_of_work import (
    SqlAlchemyGraphUnitOfWork,
    SqlAlchemyOntologyUnitOfWork,
)
from tracer.modules.knowledge.application.assertion_ledger import (
    AssertionLedger,
    Outcome,
    Statement,
    StatementResult,
)
from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.application.entity_resolver import (
    Certainty,
    EntityResolver,
    Mention,
)
from tracer.modules.knowledge.application.graph_explorer import Direction, GraphExplorer, Walk
from tracer.modules.knowledge.application.ontology_registry import OntologyRegistry
from tracer.modules.knowledge.domain.assertions import AssertionStatus, Evidence, Stance
from tracer.modules.knowledge.domain.core_ontology import CORE_ONTOLOGY
from tracer.modules.knowledge.domain.identity import Alias, ExternalIdentifier, GraphNodeId
from tracer.modules.knowledge.domain.ontology import OntologyError
from tracer.shared.clock import FrozenClock
from tracer.shared.errors import InvalidValueError, NotFoundError
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

pytestmark = pytest.mark.integration

DAY = timedelta(days=1)


class Graph:
    """The knowledge services of one tenant, with short names for tests."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], ontologies: OntologyRegistry
    ) -> None:
        self.clock = FrozenClock(T0)
        self.tenant = TenantId.new()

        def uow() -> SqlAlchemyGraphUnitOfWork:
            return SqlAlchemyGraphUnitOfWork(sessions, self.clock)

        self.registry = EntityRegistry(uow, ontologies, self.clock)
        self.ledger = AssertionLedger(uow, ontologies, self.clock)
        self.explorer = GraphExplorer(uow, self.clock)
        self.resolver = EntityResolver(uow, ontologies)

    async def node(
        self, type_key: str, name: str, *keys: str, properties: dict[str, Any] | None = None
    ) -> GraphNodeId:
        result = await self.registry.register(
            self.tenant,
            type_key=type_key,
            display_name=name,
            properties=properties or {},
            identifiers=[ExternalIdentifier(*k.split(":")) for k in keys],
            aliases=[Alias(name)],
        )
        return result.node.id

    async def fact(
        self, source: GraphNodeId, relation: str, target: GraphNodeId, **options: Any
    ) -> StatementResult:
        options.setdefault("evidence", [Evidence(EvidenceId.new())])
        options.setdefault("properties", {})
        return await self.ledger.assert_fact(
            self.tenant,
            Statement(source_id=source, relation_key=relation, target_id=target, **options),
        )


@pytest.fixture
async def new_graph(
    sessions: async_sessionmaker[AsyncSession],
) -> Callable[[], Awaitable[Graph]]:
    ontologies = OntologyRegistry(lambda: SqlAlchemyOntologyUnitOfWork(sessions), FrozenClock(T0))
    core = (await ontologies.publish(CORE_ONTOLOGY, published_by="tests")).package.id

    async def build() -> Graph:
        graph = Graph(sessions, ontologies)
        content = tenant_content(graph.tenant, depends_on=(core,))
        await ontologies.publish(content, published_by="tests")
        return graph

    return build


@pytest.fixture
async def graph(new_graph: Callable[[], Awaitable[Graph]]) -> Graph:
    return await new_graph()


def lead_time(days: int) -> dict[str, Any]:
    return {"lead_time_days": days}


# ------------------------------------------------------------------------- ledger


async def test_a_changed_fact_answers_both_time_questions(graph: Graph) -> None:
    """What is true now? What did we believe before we learned of the change?"""
    supplier, product = await graph.node("SUPPLIER", "Acme"), await graph.node("PRODUCT", "P9")
    first = await graph.fact(supplier, "SUPPLIES", product, properties=lead_time(5))
    graph.clock.advance(DAY)
    second = await graph.fact(
        supplier, "SUPPLIES", product, properties=lead_time(9), valid_from=T0 + 10 * DAY
    )
    assert (first.outcome, second.outcome) == (Outcome.RECORDED, Outcome.REVISED)

    async def believed(**when: Any) -> list[int]:
        found = await graph.explorer.walk(
            graph.tenant, Walk(seeds=frozenset({supplier}), max_depth=1, **when)
        )
        return [e.properties["lead_time_days"] for e in found.edges]

    assert await believed(valid_at=T0 + 9 * DAY) == [5]
    assert await believed(valid_at=T0 + 10 * DAY) == [9]
    assert await believed(valid_at=T0 + 10 * DAY, known_at=T0) == [5]

    record = await graph.ledger.describe(graph.tenant, second.assertion.id)
    assert len(record.history) == 3  # the original, its remainder, the new one
    with pytest.raises(NotFoundError):
        await graph.ledger.describe(TenantId.new(), second.assertion.id)


async def test_the_same_fact_again_only_adds_evidence(graph: Graph) -> None:
    supplier, product = await graph.node("SUPPLIER", "Acme"), await graph.node("PRODUCT", "P9")
    first = await graph.fact(supplier, "SUPPLIES", product)
    again = await graph.fact(supplier, "SUPPLIES", product, valid_from=T0)
    assert again.outcome is Outcome.CORROBORATED
    assert again.assertion.id == first.assertion.id
    record = await graph.ledger.describe(graph.tenant, first.assertion.id)
    assert len(record.evidence) == 2
    assert len(record.history) == 1


async def test_a_weaker_source_disputes_and_never_overwrites(graph: Graph) -> None:
    supplier, product = await graph.node("SUPPLIER", "Acme"), await graph.node("PRODUCT", "P9")
    verified = await graph.fact(
        supplier, "SUPPLIES", product, properties=lead_time(5), status=AssertionStatus.VERIFIED
    )
    guess = await graph.fact(
        supplier, "SUPPLIES", product, properties=lead_time(2),
        status=AssertionStatus.INFERRED, confidence=Decimal("0.9"),
    )  # fmt: skip
    assert guess.outcome is Outcome.DISPUTED
    assert guess.assertion.properties == lead_time(5)
    assert guess.assertion.supersedes == verified.assertion.id
    record = await graph.ledger.describe(graph.tenant, guess.assertion.id)
    assert {e.stance for e in record.evidence} == {Stance.SUPPORTS, Stance.CONTRADICTS}

    settled = await graph.fact(
        supplier, "SUPPLIES", product, properties=lead_time(2), status=AssertionStatus.VERIFIED
    )
    assert settled.outcome is Outcome.REVISED


async def test_retracted_facts_disappear_from_traversal_but_not_from_history(graph: Graph) -> None:
    supplier, product = await graph.node("SUPPLIER", "Acme"), await graph.node("PRODUCT", "P9")
    stated = (await graph.fact(supplier, "SUPPLIES", product)).assertion
    retracted = await graph.ledger.restate(
        graph.tenant, stated.id, AssertionStatus.RETRACTED,
        reason="wrong supplier", evidence=[Evidence(EvidenceId.new())],
    )  # fmt: skip
    walked = await graph.explorer.walk(graph.tenant, Walk(seeds=frozenset({supplier})))
    assert walked.edges == ()
    assert len((await graph.ledger.describe(graph.tenant, retracted.id)).history) == 2
    assert (await graph.fact(supplier, "SUPPLIES", product)).outcome is Outcome.RECORDED


async def test_concurrent_statements_leave_one_current_belief(
    graph: Graph, sessions: async_sessionmaker[AsyncSession]
) -> None:
    supplier, product = await graph.node("SUPPLIER", "Acme"), await graph.node("PRODUCT", "P9")
    results = await asyncio.gather(
        *(graph.fact(supplier, "SUPPLIES", product, properties=lead_time(7)) for _ in range(2))
    )
    assert sorted(r.outcome for r in results) == [Outcome.CORROBORATED, Outcome.RECORDED]
    async with sessions() as session:
        assert await session.scalar(text("SELECT count(*) FROM graph_edges")) == 1


async def test_the_ontology_and_the_database_guard_the_ledger(
    graph: Graph, sessions: async_sessionmaker[AsyncSession]
) -> None:
    supplier, product = await graph.node("SUPPLIER", "Acme"), await graph.node("PRODUCT", "P9")
    with pytest.raises(OntologyError, match="cannot start at PRODUCT"):
        await graph.fact(product, "SUPPLIES", supplier)
    with pytest.raises(OntologyError, match="unknown relation"):
        await graph.fact(supplier, "BEFRIENDS", product)
    with pytest.raises(InvalidValueError, match="evidence"):
        await graph.fact(supplier, "SUPPLIES", product, evidence=[])
    await graph.fact(supplier, "SUPPLIES", product)
    for change in ("UPDATE graph_edges SET properties = '{}'", "DELETE FROM graph_edges"):
        async with sessions() as session:
            with pytest.raises(DBAPIError, match="append-only"):
                await session.execute(text(change))


# ---------------------------------------------------------------------- traversal


async def test_a_walk_follows_only_the_given_relations_and_directions(graph: Graph) -> None:
    """supplier <-SENT_BY- shipment -CARRIES-> product <-REQUIRES- order; and a sibling product
    of the same supplier that this shipment does not carry."""
    supplier = await graph.node("SUPPLIER", "Acme")
    shipment = await graph.node("SHIPMENT", "SH-1")
    product, other = await graph.node("PRODUCT", "P9"), await graph.node("PRODUCT", "P10")
    order = await graph.node("CUSTOMER_ORDER", "SO-1")
    quantity = {"quantity": {"amount": "10", "unit": "EACH"}}
    await graph.fact(shipment, "SENT_BY", supplier)
    await graph.fact(shipment, "CARRIES", product, properties=quantity)
    await graph.fact(order, "REQUIRES", product, properties=quantity)
    await graph.fact(supplier, "SUPPLIES", other)

    impact = {"SENT_BY": Direction.IN, "CARRIES": Direction.OUT, "REQUIRES": Direction.IN}
    found = await graph.explorer.walk(
        graph.tenant, Walk(seeds=frozenset({supplier}), follow=impact, max_depth=5)
    )
    assert dict(found.depth) == {supplier: 0, shipment: 1, product: 2, order: 3}
    assert [e.relation_key for e in found.path_to(order)] == ["SENT_BY", "CARRIES", "REQUIRES"]
    assert [n.display_name for n in found.of_type("CUSTOMER_ORDER")] == ["SO-1"]

    shallow = await graph.explorer.walk(
        graph.tenant, Walk(seeds=frozenset({supplier}), follow=impact, max_depth=2)
    )
    assert order not in shallow.nodes


async def test_cycles_end_and_tenants_are_separate(
    graph: Graph, new_graph: Callable[[], Awaitable[Graph]]
) -> None:
    sites = [await graph.node("WAREHOUSE", f"W{i}") for i in range(3)]
    for here, there in zip(sites, [*sites[1:], sites[0]], strict=True):
        await graph.fact(here, "PART_OF", there)
    found = await graph.explorer.walk(graph.tenant, Walk(seeds=frozenset(sites[:1]), max_depth=8))
    assert len(found.nodes) == 3
    assert len(found.edges) == 3

    stranger = await new_graph()
    with pytest.raises(NotFoundError):
        await stranger.explorer.walk(stranger.tenant, Walk(seeds=frozenset(sites[:1])))


async def test_a_merged_node_keeps_its_edges_under_the_survivor(graph: Graph) -> None:
    kept, duplicate = await graph.node("SUPPLIER", "Acme"), await graph.node("SUPPLIER", "ACME")
    product = await graph.node("PRODUCT", "P9")
    await graph.fact(duplicate, "SUPPLIES", product)
    await graph.registry.merge(
        graph.tenant, duplicate, into=kept, by=UserId.new(), reason="same firm",
        evidence_ids=[EvidenceId.new()],
    )  # fmt: skip
    for seed in (kept, product, duplicate):
        found = await graph.explorer.walk(graph.tenant, Walk(seeds=frozenset({seed}), max_depth=2))
        assert set(found.nodes) == {kept, product}
        assert [e.source_id for e in found.edges] == [kept]
    # The fact is recognised as the one already stated about the duplicate.
    assert (await graph.fact(kept, "SUPPLIES", product)).outcome is Outcome.CORROBORATED


# --------------------------------------------------------------------- resolution


async def test_mentions_resolve_from_certain_to_uncertain(graph: Graph) -> None:
    acme = await graph.node("SUPPLIER", "Acme Components", "sap:SUP-1", "portal:77")
    other = await graph.node("SUPPLIER", "Apex Metals", "portal:SUP-1")
    port = await graph.node("PORT", "Karachi Port")

    async def resolve(
        text: str, type_key: str = "SUPPLIER", system: str | None = None
    ) -> tuple[Certainty, list[GraphNodeId]]:
        found = await graph.resolver.resolve(graph.tenant, Mention(text, type_key, system))
        return found.certainty, [n.id for n in found.candidates]

    assert await resolve("SUP-1", system="sap") == (Certainty.RESOLVED, [acme])
    certainty, both = await resolve("SUP-1")  # two systems use the key for different suppliers
    assert certainty is Certainty.AMBIGUOUS
    assert set(both) == {acme, other}
    assert await resolve("77", system="sap") == (Certainty.RESOLVED, [acme])
    assert await resolve("ACME  components") == (Certainty.RESOLVED, [acme])
    assert await resolve("Acme Componnents") == (Certainty.AMBIGUOUS, [acme])
    assert await resolve("Karachi Port", "PORT") == (Certainty.RESOLVED, [port])
    assert await resolve("Karachi Port") == (Certainty.UNKNOWN, [])  # not a supplier
    assert await resolve("Zenith") == (Certainty.UNKNOWN, [])
    assert (await resolve("compon"))[0] is Certainty.AMBIGUOUS  # a part finds, never decides
    assert await resolve("100%") == (Certainty.UNKNOWN, [])
    assert await resolve("!!!") == (Certainty.UNKNOWN, [])


async def test_a_batch_answers_exactly_like_one_statement_after_the_other(
    new_graph: Callable[[], Awaitable[Graph]],
) -> None:
    async def play(graph: Graph, *, together: bool) -> tuple[list[str], list[tuple[str, Any]]]:
        maker = await graph.node("SUPPLIER", "Maker", "erp:M")
        old = await graph.node("SUPPLIER", "Old name", "erp:O")
        products = [await graph.node("PRODUCT", f"P{n}", f"erp:P{n}") for n in range(4)]
        await graph.fact(maker, "SUPPLIES", products[0], properties=lead_time(5))
        await graph.fact(old, "SUPPLIES", products[1], properties=lead_time(5))
        await graph.registry.merge(
            graph.tenant, old, into=maker, by=UserId.new(), reason="same company",
            evidence_ids=[EvidenceId.new()],
        )  # fmt: skip
        verified = await graph.fact(maker, "SUPPLIES", products[2], properties=lead_time(9))
        await graph.ledger.restate(
            graph.tenant, verified.assertion.id, AssertionStatus.VERIFIED,
            reason="asked them", evidence=[Evidence(EvidenceId.new())],
        )  # fmt: skip
        file = [
            (maker, products[0], lead_time(5)),  # known
            (maker, products[1], lead_time(5)),  # known under the merged name
            (maker, products[2], lead_time(3)),  # against something stronger
            (maker, products[3], lead_time(1)),  # new
            (maker, products[3], lead_time(1)),  # the same row twice
            (maker, products[0], lead_time(7)),  # changed ...
            (maker, products[0], lead_time(5)),  # ... and back: the last row counts
            (products[0], maker, {}),  # nonsense: a product supplies nobody
        ]
        statements = [
            Statement(source_id=a, relation_key="SUPPLIES", target_id=b, properties=p,
                      evidence=[Evidence(EvidenceId.new())])
            for a, b, p in file
        ]  # fmt: skip
        outcomes: list[str] = []
        if together:
            for result in await graph.ledger.assert_facts(graph.tenant, statements):
                refused = isinstance(result, OntologyError)
                outcomes.append("refused" if refused else str(getattr(result, "outcome", result)))
        else:
            for statement in statements:
                try:
                    result = await graph.ledger.assert_fact(graph.tenant, statement)
                    outcomes.append(str(result.outcome))
                except OntologyError:
                    outcomes.append("refused")
        found = await graph.explorer.walk(graph.tenant, Walk(seeds=frozenset({maker}), max_depth=1))
        now = sorted(
            (
                (f"{products.index(e.target_id)} {e.status}", dict(e.properties))
                for e in found.edges
            ),
            key=str,
        )
        return outcomes, now

    assert await play(await new_graph(), together=True) == await play(
        await new_graph(), together=False
    )


async def test_a_text_is_read_with_the_names_and_codes_this_company_uses(graph: Graph) -> None:
    """No code here follows a pattern of ours, and two of the names contain each other."""
    await graph.node("SUPPLIER", "Müller Pumpen GmbH", "sap:0000104711")
    await graph.node("PORT", "Port of Colombo", "tms:LKCMB")
    await graph.node("WAREHOUSE", "Colombo", "wms:C1/A")
    await graph.node("SHIPMENT", "Container MSKU7081", "tms:MSKU7081/2")
    await graph.node("PRODUCT", "Valve", "sap:14", "shop:V-2.5b")
    await graph.node("SUPPLIER", "Delta", "sap:900001")
    await graph.node("SUPPLIER", "delta", "sap:900002")

    async def named(text: str) -> list[tuple[str, str]]:
        types = ("SUPPLIER", "SHIPMENT", "PRODUCT", "PORT", "FACILITY")
        found = await graph.resolver.named_in(graph.tenant, text, types)
        return [(type_key, key) for type_key, _, key in found]

    assert await named(
        "Congestion at the port of\nColombo: msku7081/2 waits. MÜLLER Pumpen GmbH (0000104711)"
        " needs V-2.5b in Colombo."
    ) == [
        ("PORT", "LKCMB"),
        ("SHIPMENT", "MSKU7081/2"),
        ("SUPPLIER", "0000104711"),
        ("SUPPLIER", "0000104711"),
        ("PRODUCT", "V-2.5b"),
        ("FACILITY", "C1/A"),
    ]
    # An ordinary word, a small number, a name two suppliers share, a name across two sentences.
    assert await named("A valve is 14 days late. Delta says no. Port of. Colombo") == [
        ("FACILITY", "C1/A")
    ]
