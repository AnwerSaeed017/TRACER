"""Importing what a business system knows: again, changed, incomplete, at the same time."""

import asyncio
from decimal import Decimal
from time import perf_counter

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.world import World
from tracer.modules.knowledge.application.entity_resolver import Mention
from tracer.modules.knowledge.application.master_data import (
    Complete,
    EntityRow,
    ImportReport,
    RelationRow,
)
from tracer.modules.knowledge.domain.identity import ExternalIdentifier
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.platform.database.tenancy import every_tenant, work_for
from tracer.shared.identifiers import EvidenceId, TenantId

pytestmark = pytest.mark.integration

ORDERS = Complete("CUSTOMER_ORDER", frozenset({"REQUIRES"}))
STOCK = Complete("INVENTORY_LOT", frozenset({"LOT_OF"}))


def stock(lots: dict[str, int]) -> tuple[list[EntityRow], list[RelationRow]]:
    entities = [EntityRow(type_key="PRODUCT", key="NUT", name="Nut")]
    entities += [EntityRow(type_key="INVENTORY_LOT", key=lot, name=lot) for lot in lots]
    return entities, [
        RelationRow(
            type_key="LOT_OF",
            source=("INVENTORY_LOT", lot),
            target=("PRODUCT", "NUT"),
            attributes={"quantity": {"amount": str(n), "unit": "EACH"}},
        )
        for lot, n in lots.items()
    ]


async def load(
    world: World,
    entities: list[EntityRow],
    relations: list[RelationRow],
    *complete: Complete,
) -> ImportReport:
    return await world.container.master_data.run(
        world.tenant,
        source_system="shop",
        entities=entities,
        relations=relations,
        evidence=EvidenceId.new(),
        complete=complete,
    )


async def quantities(world: World) -> dict[str, Decimal]:
    nut = await node(world, "PRODUCT", "NUT")
    around = await world.neighbourhood(nut)
    return {
        around.nodes[e.source_id].display_name: Decimal(e.properties["quantity"]["amount"])
        for e in around.edges
        if e.relation_key == "LOT_OF"
    }


async def node(world: World, kind: str, key: str) -> GraphNode:
    found = await world.container.entity_registry.find_by_identifier(
        world.tenant, kind, ExternalIdentifier("shop", key)
    )
    assert found is not None
    return found


async def test_stock_that_ran_out_is_not_planned_with(world: World) -> None:
    await load(world, *stock({"L1": 40, "L2": 5}))
    report = await load(world, *stock({"L1": 0, "L2": 5}))
    assert (report.updated, report.problems) == (1, [])
    assert await quantities(world) == {"L1": 0, "L2": 5}


async def test_what_a_complete_list_no_longer_mentions_is_over(world: World) -> None:
    await load(world, *stock({"L1": 40, "L2": 5}), STOCK)
    report = await load(world, *stock({"L2": 5}), STOCK)
    assert (report.ended, report.unchanged) == (1, 3)
    assert await quantities(world) == {"L2": 5}

    def order(*keys: str) -> tuple[list[EntityRow], list[RelationRow]]:
        entities = [
            EntityRow(type_key="CUSTOMER_ORDER", key=k, name=k, attributes={"status": "open"})
            for k in keys
        ]
        return entities, [
            RelationRow(
                type_key="REQUIRES",
                source=("CUSTOMER_ORDER", k),
                target=("PRODUCT", "NUT"),
                attributes={"quantity": {"amount": "1", "unit": "EACH"}},
            )
            for k in keys
        ]

    await load(world, *order("O1", "O2"), ORDERS)
    report = await load(world, *order("O2"), ORDERS)
    assert report.ended == 1
    assert (await node(world, "CUSTOMER_ORDER", "O1")).properties["status"] == "shipped"
    assert (await node(world, "CUSTOMER_ORDER", "O2")).properties["status"] == "open"
    assert (await load(world, *order("O2"), ORDERS)).ended == 0  # once is enough

    # Only a part of the orders: nothing is concluded about the others.
    part = Complete("CUSTOMER_ORDER", ORDERS.relations, everything=False)
    assert (await load(world, *order("O3"), part)).ended == 0
    assert (await node(world, "CUSTOMER_ORDER", "O2")).properties["status"] == "open"


async def test_a_mention_never_replaces_what_is_known(world: World) -> None:
    unit = {"unit_of_measure": "EACH"}
    bolt = EntityRow(type_key="PRODUCT", key="B1", name="Hex bolt", attributes=unit)
    await load(world, [bolt], [])
    mention = EntityRow(type_key="PRODUCT", key="B1", name="B1", mentioned=True)
    other = EntityRow(type_key="PRODUCT", key="B2", name="B2", mentioned=True)
    report = await load(world, [mention, other], [])
    assert (report.created, report.unchanged) == (1, 1)
    assert (await node(world, "PRODUCT", "B1")).display_name == "Hex bolt"

    # Its own list says later what B2 is called: from then on emails can call it that.
    await load(world, [EntityRow(type_key="PRODUCT", key="B2", name="Wing nut")], [])
    found = await world.container.entity_registry.find_by_alias(world.tenant, "wing nut")
    assert found.unique is not None


async def test_two_imports_at_the_same_time_agree(world: World) -> None:
    lots = {f"L{n}": n for n in range(1, 120)}
    reports = await asyncio.gather(*(load(world, *stock(lots)) for _ in range(3)))
    assert [r.problems for r in reports] == [[], [], []]
    assert await quantities(world) == lots


async def test_one_bad_row_does_not_stop_the_others(world: World) -> None:
    entities, relations = stock({"L1": 40, "L2": -5})
    entities.append(EntityRow(type_key="PRODUCT", key="", name="no key"))
    report = await load(world, entities, relations)
    assert report.rejected == 2
    assert await quantities(world) == {"L1": 40}


async def test_the_number_of_statements_does_not_grow_with_the_file(world: World) -> None:
    """The time a file takes grows with its size, the number of round trips only per 500 rows."""
    statements: list[str] = []

    def count(_c: object, _cursor: object, statement: str, *_: object) -> None:
        statements.append(statement)

    event.listen(world.container.engine.sync_engine, "before_cursor_execute", count)
    needed = []
    for size, amount in ((50, 1), (400, 1), (400, 2)):  # new, more, all changed
        statements.clear()
        await load(world, *stock({f"L{n}": amount for n in range(size)}), STOCK)
        needed.append(len(statements))
    assert max(needed) < 2 * min(needed)  # for eight times as many rows


async def test_a_new_companys_names_can_be_searched_right_after_its_import(
    newcomer: World, engine: AsyncEngine
) -> None:
    """PostgreSQL has counted the first company's rows and not yet the second one's. It then
    compared each name once per supplier, 16 million times, and gave up after five seconds."""
    container, other = newcomer.container, TenantId.new()

    def suppliers(count: int) -> list[EntityRow]:
        return [
            EntityRow(type_key="SUPPLIER", key=f"S-{i}", name=f"Hanse Textiles Group {i}")
            for i in range(count)
        ]

    await newcomer.load(suppliers(1000), [])
    async with engine.begin() as connection:
        await connection.execute(text("ANALYZE graph_node_aliases, graph_nodes"))
    with every_tenant():
        await container.ontology_registry.adopt_core(other, namespace="own", published_by="tests")
    await container.access.create_tenant("Second", other)
    work_for(other.value)
    await container.master_data.run(
        other, source_system="erp", entities=suppliers(4000), relations=[],
        evidence=EvidenceId.new(),
    )  # fmt: skip
    began = perf_counter()
    found = await container.entity_resolver.resolve(
        other, Mention("Hanse Tetxiles Group 77", "SUPPLIER")
    )
    assert perf_counter() - began < 1
    assert "Hanse Textiles Group 77" in {n.display_name for n in found.candidates}
