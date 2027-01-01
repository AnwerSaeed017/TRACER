"""How fast and how right the parts without a language model are, each on its own.

    uv run pytest tests/evaluation/parts.py -s        about a minute, needs TEST_DATABASE_URL

The company is generated (tests/deployment.py), at two sizes, so that growth shows. The result is
printed and written to ``tests/evaluation/parts.json``. Times are of this machine.
"""

import json
import random
import statistics
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from tests.deployment import company
from tests.evaluation.__main__ import random_network
from tests.integration.conftest import (  # noqa: F401  # a new, empty company
    alembic_config,
    engine,
    migrated,
    newcomer,
    sessions,
    test_database_url,
)
from tests.networks import network, offer, order, production, shipment, usd
from tests.support import T0
from tests.world import World
from tracer.modules.knowledge.application.entity_resolver import Certainty, Mention
from tracer.modules.knowledge.application.graph_explorer import Direction, Walk
from tracer.modules.knowledge.application.master_data import EntityRow, RelationRow
from tracer.modules.memory.domain.episode import Episode, recall
from tracer.modules.reasoning.adapters.cp_sat_planner import CpSatPlanner
from tracer.modules.reasoning.domain.abduction import Observation, diagnose
from tracer.modules.reasoning.domain.causes import SIGNALS
from tracer.modules.reasoning.domain.counterfactual import attribute
from tracer.modules.reasoning.domain.deduction import evaluate, net
from tracer.modules.reasoning.domain.induction import Experience, PatternStatus, find_patterns
from tracer.modules.reasoning.domain.network import Disruption, Network, WorkCenter
from tracer.modules.reasoning.domain.recovery import (
    DEFAULT_SCENARIOS,
    Limits,
    assess,
    do_nothing,
    find_options,
)
from tracer.modules.retrieval.adapters.persistence.store import SqlAlchemyPassageStore
from tracer.modules.retrieval.application.evidence_index import EvidenceIndex, Question
from tracer.modules.retrieval.domain.context import (
    ContextItem,
    ContextOverflowError,
    compile_context,
)
from tracer.modules.retrieval.domain.passages import Passage, passage_id
from tracer.shared.identifiers import DisruptionCaseId, EvidenceId

RESULTS = Path(__file__).with_name("parts.json")
FOUND: dict[str, Any] = {}
rng = random.Random(11)  # noqa: S311


@pytest.fixture(scope="module", autouse=True)
def report() -> Iterator[None]:
    yield
    FOUND["measured_at"] = datetime.now(UTC).isoformat(timespec="minutes")
    text = json.dumps(FOUND, indent=2, sort_keys=True)
    RESULTS.write_text(text + "\n", encoding="utf-8", newline="\n")
    print("\n" + text)  # noqa: T201


@pytest.fixture(autouse=True)
def same_draws() -> None:
    """Each part draws the same whether it runs alone or after the others."""
    rng.seed(11)


@contextmanager
def seconds(into: dict[str, Any], name: str) -> Iterator[None]:
    started = time.perf_counter()
    yield
    into[name] = round(time.perf_counter() - started, 3)


async def median_ms(calls: AsyncIterator[Callable[[], Awaitable[Any]]]) -> dict[str, float]:
    taken = []
    async for call in calls:
        started = time.perf_counter()
        await call()
        taken.append((time.perf_counter() - started) * 1000)
    taken.sort()
    return {
        "median_ms": round(statistics.median(taken), 1),
        "slowest_of_20_ms": round(taken[int(len(taken) * 0.95)], 1),
    }


async def each(*calls: Callable[[], Awaitable[Any]]) -> AsyncIterator[Callable[[], Awaitable[Any]]]:
    for call in calls:
        yield call


def typo(name: str) -> str:
    """Two neighbouring letters or digits change places, as fingers do."""
    places = [i for i in range(len(name) - 1) if name[i].isalnum() and name[i + 1].isalnum()]
    places = [i for i in places if name[i] != name[i + 1]]
    i = rng.choice(places)
    return name[:i] + name[i + 1] + name[i] + name[i + 2 :]


FIRST = ("Karachi", "Milano", "Anatolia", "Hanse", "Lakeside", "Sakura", "Andes", "Delta", "Punjab")
SECOND = ("Bearings", "Pumps", "Valves", "Castings", "Motors", "Textiles", "Chemicals", "Tools")
LAST = ("Ltd", "GmbH", "Trading", "Industries", "& Sons", "Works", "Group")


@pytest.mark.parametrize("orders", [400, 4000])
async def test_ontology_and_graph(newcomer: World, orders: int) -> None:  # noqa: F811
    size: dict[str, Any] = {}
    FOUND.setdefault("graph", {})[f"{orders} orders"] = size
    entities, relations = company(orders, T0, random.Random(7))  # noqa: S311
    names = [f"{a} {b} {c}" for a in FIRST for b in SECOND for c in LAST]
    rows = [
        EntityRow(type_key=e["type"], key=e["key"], name=e["name"], attributes=e["attributes"])
        for e in entities
    ]
    rows += [
        EntityRow(type_key="SUPPLIER", key=f"V-{i:03}", name=name) for i, name in enumerate(names)
    ]
    links = [
        RelationRow(
            type_key=r["type"], attributes=r["attributes"],
            source=(r["from"]["type"], r["from"]["key"]), target=(r["to"]["type"], r["to"]["key"]),
        )
        for r in relations
    ]  # fmt: skip
    size["things"], size["connections"] = len(rows), len(links)
    with seconds(size, "import_seconds"):
        await newcomer.load(rows, links)

    c, tenant = newcomer.container, newcomer.tenant
    ontology = await c.ontology_registry.resolve_for_tenant(tenant)
    checks: dict[str, Any] = {}
    FOUND["ontology"] = checks
    many = [(e["type"], e["attributes"]) for e in entities] * (20_000 // len(entities) + 1)
    with seconds(checks, "seconds_for_20000_things_checked"):
        wrong = [p for t, a in many[:20_000] if (p := ontology.validate_properties(t, a))]
    assert not wrong
    checks["resolve"] = await median_ms(
        each(*[lambda: c.ontology_registry.resolve_for_tenant(tenant)] * 40)
    )

    # A port, its shipments, their products and the orders that need them.
    follow = {"PASSES_THROUGH": Direction.IN, "CARRIES": Direction.OUT, "REQUIRES": Direction.IN}
    ports = []
    for n in range(40):
        port = await c.entity_resolver.resolve(tenant, Mention(f"PORT-{n:02}", "PORT"))
        assert port.node is not None
        ports.append(port.node.id)
    walks = [Walk(seeds=frozenset({p}), follow=follow, max_depth=3) for p in ports]
    size["walk"] = await median_ms(
        each(*[lambda w=w: c.graph_explorer.walk(tenant, w) for w in walks])
    )
    graphs = [await c.graph_explorer.walk(tenant, w) for w in walks]
    size["walk"]["connections_median"] = statistics.median(len(g.edges) for g in graphs)

    asked = [Mention(e["key"], e["type"]) for e in rng.sample(entities, 200)]
    size["resolve_codes"] = await median_ms(
        each(*[lambda m=m: c.entity_resolver.resolve(tenant, m) for m in asked])
    )
    # In a sentence, as the system writes a code and as people do ("SHIP 0012").
    shipments = rng.sample(range(orders // 5), k=min(200, orders // 5))
    read = {"asked": len(shipments), "as_written": 0, "spaced": 0}
    size["codes_recognised_in_a_sentence"] = read
    for n in shipments:
        for how, code in (("as_written", f"SHIP-{n:04}"), ("spaced", f"SHIP {n:04}")):
            text = f"Please note that {code} is delayed by 6 days."
            told = await c.entity_resolver.named_in(tenant, text, ["SHIPMENT"])
            read[how] += [key for _, _, key in told] == [f"SHIP-{n:04}"]
    outcome = {
        "asked": 0,
        "right_one_suggested": 0,
        "suggested_first": 0,
        "taken_without_asking": 0,
    }
    for name in rng.sample(names, 200):
        found = await c.entity_resolver.resolve(tenant, Mention(typo(name), "SUPPLIER"))
        labels = [n.display_name for n in found.candidates]
        outcome["asked"] += 1
        outcome["right_one_suggested"] += name in labels
        outcome["suggested_first"] += labels[:1] == [name]
        outcome["taken_without_asking"] += found.certainty is Certainty.RESOLVED
    size["names_with_a_typing_mistake"] = outcome


async def test_retrieval(newcomer: World, sessions: Any) -> None:  # noqa: F811
    """Reports that differ in little but the code: can the one about this shipment be found?"""
    what = (
        "is delayed at the port",
        "waits for a berth",
        "is held by customs",
        "missed its vessel",
    )
    store, tenant = SqlAlchemyPassageStore(sessions), newcomer.tenant
    documents = {f"SHIP-{n:04}": EvidenceId.new() for n in range(2000)}
    passages = [
        Passage(
            id=passage_id(document, 0), document_id=document, ordinal=0, source_name="mail",
            title="Delay", received_at=T0 - timedelta(hours=n),
            text=f"Dear customer, shipment {code} from {rng.choice(FIRST)} {rng.choice(SECOND)} "
            f"{rng.choice(what)}. We expect a delay of {rng.randint(2, 20)} days and will report.",
        )
        for n, (code, document) in enumerate(documents.items())
    ]  # fmt: skip
    for start in range(0, len(passages), 500):
        await store.save(tenant, passages[start : start + 500])
    index: EvidenceIndex = newcomer.container.workflow._s.evidence
    result: dict[str, Any] = {"reports": len(passages)}
    FOUND["retrieval"] = result
    codes = rng.sample(sorted(documents), 100)
    for name, change in (
        ("exact_code", str),
        ("code_without_its_hyphen", lambda c: c.replace("-", " ")),
    ):
        first = among = 0
        for code in codes:
            question = Question(text=f"Shipment {change(code)} is delayed", near={})
            found = await index.search(tenant, question, limit=12)
            ids = [p.document_id for p in found]
            first += ids[:1] == [documents[code]]
            among += documents[code] in ids
        result[name] = {"asked": len(codes), "first": first, "among_the_12_read": among}
    # In a case, the graph says which reports belong to it: these always come first.
    near = {documents[codes[0]]: 0}
    found = await index.search(tenant, Question(text="Something is late", near=near), limit=12)
    assert found[0].document_id == documents[codes[0]]
    ask = [Question(text=f"Shipment {c} is delayed", near={}) for c in codes]
    result["search"] = await median_ms(
        each(*[lambda q=q: index.search(tenant, q, limit=12) for q in ask])
    )


def test_context() -> None:
    """Random cases, many with more evidence than fits."""
    kept = refused = shown = offered = over = 0
    taken = []
    for _ in range(500):
        facts = [
            ContextItem("late " * rng.randint(3, 40), "graph") for _ in range(rng.randint(3, 120))
        ]
        texts = [
            ContextItem("report " * rng.randint(5, 150), "d", untrusted=True)
            for _ in range(rng.randint(0, 40))
        ]
        started = time.perf_counter()
        try:
            context = compile_context(critical=facts, ranked=texts, max_tokens=3000)
        except ContextOverflowError:
            refused += 1
            continue
        taken.append((time.perf_counter() - started) * 1000)
        kept += all(f"[F{i}] {f.text}" in context.text for i, f in enumerate(facts, 1))
        over += context.estimated_tokens > 3000
        shown += len(texts) - context.omitted
        offered += len(texts)
    FOUND["context"] = {
        "cases": 500, "with_every_fact": kept, "refused_because_facts_do_not_fit": refused,
        "over_the_budget": over, "evidence_offered": offered, "evidence_shown": shown,
        "median_ms": round(statistics.median(taken), 2),
    }  # fmt: skip


async def test_memory(newcomer: World) -> None:  # noqa: F811
    memory, tenant = newcomer.container.memory, newcomer.tenant
    kinds = ("port_congestion", "shipment_delay", "supplier_failure", "quality_issue")
    causes = ("labour_dispute", "port_congestion", "weather", "unknown")
    things = [f"thing-{n}" for n in range(300)]

    def episode(**known: Any) -> Episode:
        return Episode(**{
            "case_id": DisruptionCaseId.new(), "tenant_id": tenant, "kind": rng.choice(kinds),
            "cause": rng.choice(causes), "entity_ids": frozenset(rng.sample(things, 6)),
            "actions": frozenset({"transfer"}), "strategy": "balanced", "succeeded": True,
            "predicted_cost": Decimal(100), "predicted_late_orders": 0,
            "late_orders_if_nothing": 2, "currency": "USD", "summary": "Carried out",
            "happened_at": T0 - timedelta(days=rng.randint(0, 700)), **known,
        })  # fmt: skip

    first, shown = [], []
    for _ in range(20):  # one draw says little: 20 companies, 100 questions each
        past = [episode() for _ in range(1000)]
        found = top = 0
        for one in rng.sample(past, 100):  # same parties but one, same kind, cause unknown
            now = frozenset([*sorted(one.entity_ids)[1:], "something new"])
            best = recall(past, kind=one.kind, cause="unknown", entity_ids=now, now=T0, limit=3)
            top += best[0].episode.case_id == one.case_id
            found += one.case_id in {r.episode.case_id for r in best}
        first.append(top)
        shown.append(found)
    for one in past:
        await memory.remember(one)

    async def ask() -> Any:
        return await memory.similar(
            tenant, kind=kinds[0], cause="weather", entity_ids=frozenset(things[:6]), now=T0
        )

    timing = await median_ms(each(*[ask] * 40))
    FOUND["memory"] = {
        "episodes": len(past),
        "right_one_first_of_100": {"lowest": min(first), "highest": max(first)},
        "right_one_among_the_3_shown_of_100": {"lowest": min(shown), "highest": max(shown)},
    } | timing


def test_induction() -> None:
    """Histories in which an action helps, or does nothing at all: how often is a rule claimed?"""

    def claimed(cases: int, with_it: float, without: float) -> int:
        times = 0
        for _ in range(300):
            seen = []
            for n in range(cases):
                acts = rng.random() < 0.5
                seen.append(
                    Experience(
                        happened_at=T0 + timedelta(hours=n), context=frozenset({"kind:delay"}),
                        actions=frozenset({"buy"} if acts else ()),
                        succeeded=rng.random() < (with_it if acts else without),
                    )
                )  # fmt: skip
            times += any(p.status is PatternStatus.SUPPORTED for p in find_patterns(seen))
        return round(times / 3)

    FOUND["induction_percent_of_300_histories_with_a_claimed_rule"] = {
        f"{n} cases": {
            "no effect (60 % either way)": claimed(n, 0.6, 0.6),
            "strong effect (90 % instead of 50 %)": claimed(n, 0.9, 0.5),
            "weak effect (70 % instead of 60 %)": claimed(n, 0.7, 0.6),
        }
        for n in (20, 60, 200)
    }


def test_reasoning() -> None:
    result: dict[str, Any] = {}
    FOUND["reasoning"] = result
    for orders, shipments in ((40, 25), (400, 250)):
        world, disruption = random_network(random.Random(5), orders, shipments)  # noqa: S311
        for name, work in (
            ("deduction", lambda n=world, d=disruption: evaluate(n, d, net(n, d))),
            ("counterfactual", lambda n=world, d=disruption: attribute(n, d)),
        ):
            taken = []
            for _ in range(5):
                started = time.perf_counter()
                work()
                taken.append((time.perf_counter() - started) * 1000)
            result[f"{name}, {orders} orders"] = {"median_ms": round(statistics.median(taken), 1)}
    signals = [Observation(signal=s.key, evidence_id=str(uuid4()), quote="x") for s in SIGNALS[:8]]
    started = time.perf_counter()
    for _ in range(100):
        diagnose("shipment_delay", signals)
    result["abduction, 8 signals"] = {"median_ms": round((time.perf_counter() - started) * 10, 2)}


def workshop(draw: random.Random, orders: int) -> tuple[Network, Disruption]:
    """One production for each order, two each day on every line, and the lines are nearly full."""
    lines, components = max(1, orders // 20), max(3, orders // 6)
    made, wanted, day_of = [], [], [0] * lines
    for i in range(orders):
        line = i % lines
        starts, day_of[line] = day_of[line] // 2 + 1, day_of[line] + 1
        quantity, part = draw.randint(5, 30), f"part{draw.randrange(components)}"
        made.append(
            production(f"M{i}", f"product{i}", quantity, {part: quantity}, starts=starts, days=1,
                       uses=f"line{line}")
        )  # fmt: skip
        wanted.append(
            order(f"O{i}", {f"product{i}": quantity}, starts + 3, draw.choice([50, 100, 300, 900]))
        )
    names = {p for m in made for p in (m.product_id, *m.needs)}
    needs = {p: sum(int(m.needs.get(p, 0)) for m in made) for p in names}
    parts = [p for p in sorted(names) if p.startswith("part")]
    world = network(
        products={p: p for p in names}, units=dict.fromkeys(names, "EACH"),
        shipments=tuple(
            shipment(f"S-{p}", needs[p], 1, product=p, expedite_cost=usd(draw.randint(200, 3000)),
                     expedite_days_saved=draw.randint(2, 8))
            for p in parts
        ),
        orders=tuple(wanted), productions=tuple(made),
        offers=tuple(offer("near", draw.randint(5, 25), 4, product=p) for p in parts),
        work_centers=tuple(WorkCenter(id=f"line{i}", label=f"line{i}", lanes=2)
                           for i in range(lines)),
    )  # fmt: skip
    late = draw.sample(parts, len(parts) // 3)
    return world, Disruption({f"S-{p}": draw.randint(5, 15) for p in late})


def test_machines() -> None:
    """How a queue at the machines grows, and what a plan is worth that forgets about it."""
    result: dict[str, Any] = {}
    FOUND["machines"] = result
    for orders in (40, 400, 4000):
        world, late = workshop(random.Random(orders), orders)  # noqa: S311
        with seconds(result, f"who gets what and when, {orders} productions"):
            evaluate(world, late, net(world, late))
    totals, taken, proven, rounds = Counter[str](), [], 0, 8
    for i in range(rounds):
        world, late = workshop(random.Random(i), 40)  # noqa: S311
        started = time.perf_counter()
        best = find_options(CpSatPlanner(), world, late, DEFAULT_SCENARIOS, Limits())[0]
        taken.append(time.perf_counter() - started)
        proven += best.proven_optimal
        blind = replace(world, work_centers=(), bookings=())
        guess = find_options(CpSatPlanner(), blind, late, DEFAULT_SCENARIOS, Limits())[0]
        real = assess(
            world, late, DEFAULT_SCENARIOS, guess.strategy, guess.flows, guess.expedited,
            guess.cancelled, guess.moves,
        )  # fmt: skip
        idle = do_nothing(world, late, DEFAULT_SCENARIOS)
        for name, option in (("nothing", idle), ("told", guess), ("blind", real), ("plan", best)):
            totals[name] += int(option.expected_total.amount)
    result["plans for 40 productions on 2 lines"] = {
        "rounds": rounds,
        "median_seconds": round(statistics.median(taken), 1),
        "slowest_seconds": round(max(taken), 1),
        "proven_best": proven,
        "average_cost": {
            "doing_nothing": totals["nothing"] // rounds,
            "a_plan_that_forgets_the_machines_promises": totals["told"] // rounds,
            "and_really_costs": totals["blind"] // rounds,
            "planner": totals["plan"] // rounds,
        },
    }
    assert totals["plan"] <= totals["nothing"]
