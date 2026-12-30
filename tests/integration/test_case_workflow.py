"""A disruption from the first email to a carried-out plan, on a real database, against the
ERP/WMS simulator. Only the clock, the network and the waiting are replaced."""

from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

import httpx2
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.support import T0, make_settings
from tracer.bootstrap.composition_root import Container, build_container
from tracer.entrypoints.demo.company import SOURCE_SYSTEM, rows
from tracer.entrypoints.simulator.app import create_simulator
from tracer.modules.governance.domain.access import PermissionDeniedError, Principal, Role
from tracer.modules.ingestion.application.email_intake import InboundEmail
from tracer.modules.orchestration.adapters.langgraph_flow import LangGraphFlow
from tracer.modules.orchestration.application.runner import RunStatus, WorkflowRunner
from tracer.modules.reasoning.domain.recovery import Strategy
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.modules.supply_chain.domain.values import CaseStatus
from tracer.platform.messaging.envelope import MessageContext
from tracer.shared.clock import FrozenClock
from tracer.shared.errors import BusinessRuleError
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

pytestmark = pytest.mark.integration
TOKEN = "simulator-token"


class World:
    """One tenant with the demo company, a simulator, and a worker driven by hand."""

    def __init__(self, container: Container, simulator: httpx2.AsyncClient, tenant: TenantId):
        self.container = container
        self.tenant = tenant
        self._simulator = simulator
        self.checkpoints = InMemorySaver()
        self.restart_worker()
        self.planner = Principal(tenant, UserId.new(), "Petra", Role.PLANNER)
        self.approver = Principal(tenant, UserId.new(), "Amir", Role.APPROVER)
        self._emails = 0

    def restart_worker(self) -> None:
        self.runner = WorkflowRunner(
            self.container.runs,
            LangGraphFlow(self.container.workflow, self.checkpoints),
            self.container.clock,
        )

    async def load_company(self) -> None:
        entities, relations = rows(self.container.clock.now())
        report = await self.container.master_data.run(
            self.tenant,
            source_system=SOURCE_SYSTEM,
            entities=entities,
            relations=relations,
            evidence=EvidenceId.new(),
        )
        assert report.problems == []

    async def email(self, subject: str, body: str) -> DisruptionCase:
        self._emails += 1
        self.container.clock.advance(timedelta(minutes=1))  # type: ignore[attr-defined]
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = "ops@port", "desk@acme", subject
        message["Date"] = self.container.clock.now()
        message["Message-ID"] = f"<{self._emails}@port>"
        message.set_content(body)
        await self.container.email_intake.receive(
            InboundEmail(self.tenant, "port-mail", f"mail-{self._emails}", message.as_bytes()),
            MessageContext(),
        )
        await self.settle()
        page = await self.container.cases.list(self.tenant, limit=1)
        return page.cases[0]

    async def settle(self) -> None:
        """Deliver every event and run every due case until nothing is left to do."""
        while await self.container.outbox_dispatcher.dispatch_once() or (
            await self.runner.run_once()
        ):
            pass

    async def analysis(self, case: DisruptionCase) -> dict[str, Any]:
        return await self.container.analyses.read(self.tenant, case.id)

    async def status(self, case: DisruptionCase) -> RunStatus:
        view = await self.container.runs.view(self.tenant, case.id)
        assert view is not None
        return view.status

    async def approve(self, case: DisruptionCase, by: Principal | None = None) -> None:
        proposal = (await self.analysis(case))["proposal"]
        await self.container.decisions.approve(
            by or self.approver, case.id, proposal["fingerprint"]
        )
        await self.settle()

    async def simulator(self, method: str, path: str, **options: Any) -> Any:
        response = await self._simulator.request(
            method, path, headers={"Authorization": f"Bearer {TOKEN}"}, **options
        )
        response.raise_for_status()
        return response.json() if response.content else None

    async def operations(self) -> list[tuple[str, bool]]:
        return [(o["operation"], o["reversed"]) for o in await self.simulator("GET", "/operations")]


@pytest.fixture
async def world(
    sessions: async_sessionmaker[AsyncSession], test_database_url: str
) -> AsyncIterator[World]:
    tenant = TenantId.new()
    client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_simulator(TOKEN)), base_url="http://simulator"
    )
    settings = make_settings(
        database_url=test_database_url,
        connectors=[
            {"tenant_id": str(tenant), "target": t, "base_url": "http://simulator", "token": TOKEN}
            for t in ("erp", "wms")
        ],
    )
    container = build_container(settings, FrozenClock(T0), connector_client=client)
    await container.ontology_registry.adopt_core(tenant, namespace="nwi", published_by="tests")
    await container.access.create_tenant("Northwind Industrial", tenant)
    world = World(container, client, tenant)
    await world.load_company()
    yield world
    await container.aclose()


CONGESTION = (
    "Port congestion at PORT-KHI",
    "Congestion at the Port of Karachi (PORT-KHI): the vessel queue is growing.\n"
    "Arrivals are delayed by 7 days. There is no strike.",
)


async def test_from_an_email_to_a_resolved_case(world: World) -> None:
    case = await world.email(*CONGESTION)
    analysis = await world.analysis(case)

    # Assess: every open shipment through the port, not the one through the other port.
    shipments = {s["label"]: s["delay_days"] for s in analysis["situation"]["shipments"]}
    assert shipments == {"SHIP-501": 7, "SHIP-502": 7, "SHIP-504": 7}
    late = {o["label"]: o for o in analysis["impact"]["orders"] if o["late_days"]}
    assert (late["ORD-101"]["late_days"], late["ORD-102"]["late_days"]) == (5, 2)
    assert late["ORD-101"]["without_disruption"] == 0

    # Investigate: the cause is supported by quotes, and the denied strike counts against it.
    assert analysis["diagnosis"]["cause"] == "port_congestion"
    quotes = [q for h in analysis["diagnosis"]["hypotheses"] for q in h["weakened_by"]]
    assert "There is no strike." in {q["quote"] for q in quotes}

    # Plan: better than doing nothing, and nothing was sent anywhere yet.
    options = {o["strategy"]: o for o in analysis["options"]["items"]}
    assert float(options["balanced"]["expected_total"]["amount"]) < float(
        options["do_nothing"]["expected_total"]["amount"]
    )
    assert analysis["explanation"]["written_by"] == "template"
    assert await world.status(case) is RunStatus.WAITING
    assert await world.operations() == []

    with pytest.raises(PermissionDeniedError):
        await world.container.decisions.approve(
            world.planner, case.id, analysis["proposal"]["fingerprint"]
        )
    await world.approve(case)

    resolved = await world.container.cases.get(world.tenant, case.id)
    assert resolved.status is CaseStatus.RESOLVED
    assert await world.status(case) is RunStatus.DONE
    sent = [name for name, _ in await world.operations()]
    assert len(sent) == len(analysis["proposal"]["actions"])
    [episode] = await world.container.memory.episodes(world.tenant)
    assert (episode.cause, episode.succeeded) == ("port_congestion", True)


async def test_the_next_similar_case_remembers(world: World) -> None:
    first = await world.email(*CONGESTION)
    await world.approve(first)
    second = await world.email("Delay at the port", "PORT-KHI congestion continues, delayed again.")
    analysis = await world.analysis(second)
    assert [s["case_id"] for s in analysis["similar"]] == [str(first.id)]
    # The first case's report is found through the graph: both affect the same port.
    assert {e["distance"] for e in analysis["evidence"]} == {0, 1}
    assert any("policy" in a for a in analysis["situation"]["assumptions"])
    assert any("other recovery plans" in a for a in analysis["situation"]["assumptions"])


async def test_a_lost_answer_and_a_dead_worker_execute_once(world: World) -> None:
    case = await world.email(*CONGESTION)
    await world.simulator("POST", "/faults", json={"fault": "lost_answer"})

    async def die(*_: Any, **__: Any) -> Any:
        raise RuntimeError("the machine lost power")

    remember, world.container.memory.remember = world.container.memory.remember, die  # type: ignore[method-assign]
    await world.approve(case)
    assert await world.status(case) is RunStatus.QUEUED  # it failed after executing; will retry
    before = await world.operations()

    world.container.memory.remember = remember  # type: ignore[method-assign]
    world.container.clock.advance(timedelta(minutes=1))  # type: ignore[attr-defined]
    world.restart_worker()
    await world.settle()
    assert await world.operations() == before
    assert await world.status(case) is RunStatus.DONE


async def test_a_refusal_is_reversed_and_a_person_plans_again(world: World) -> None:
    case = await world.email(*CONGESTION)
    decisions = world.container.decisions
    actions = [
        a["parameters"]["operation"] for a in (await world.analysis(case))["proposal"]["actions"]
    ]
    await world.simulator("POST", "/faults", json={"fault": "refused", "operation": actions[-1]})
    await world.approve(case)
    analysis = await world.analysis(case)
    assert analysis["execution"]["result"] == "reversed"
    assert all(undone for _, undone in await world.operations())
    assert await world.status(case) is RunStatus.WAITING

    world.container.clock.advance(timedelta(minutes=5))  # type: ignore[attr-defined]
    await decisions.replan(
        world.planner,
        case.id,
        max_spend=None,
        excluded_suppliers=frozenset(),
        protected_orders=frozenset(o["id"] for o in analysis["impact"]["orders"]),
    )
    await world.approve(case)
    assert (await world.analysis(case))["execution"]["result"] == "completed"


async def test_changed_data_sends_an_approved_plan_back_to_planning(world: World) -> None:
    case = await world.email(*CONGESTION)
    entities, relations = rows(T0)
    fewer = [
        r if r.source[1] != "LOT-A2" or r.type_key != "LOT_OF"
        else type(r)(type_key=r.type_key, source=r.source, target=r.target,
                     attributes={"quantity": {"amount": "12", "unit": "EACH"},
                                 "safety_stock": {"amount": "10", "unit": "EACH"}})
        for r in relations
    ]  # fmt: skip
    await world.container.master_data.run(
        world.tenant, source_system=SOURCE_SYSTEM, entities=entities, relations=fewer,
        evidence=EvidenceId.new(),
    )  # fmt: skip
    before = (await world.analysis(case))["proposal"]["fingerprint"]
    assert "transfer_stock" in str((await world.analysis(case))["proposal"]["actions"])
    await world.approve(case)
    analysis = await world.analysis(case)
    assert await world.operations() == []
    assert "data changed after the approval" in analysis["options"]["because"]
    assert analysis["proposal"]["fingerprint"] != before
    assert await world.status(case) is RunStatus.WAITING


async def test_limits_are_respected_and_other_options_can_be_chosen(world: World) -> None:
    case = await world.email(*CONGESTION)
    decisions = world.container.decisions
    await decisions.replan(
        world.planner, case.id, max_spend=Decimal(150), excluded_suppliers=frozenset(),
        protected_orders=frozenset(),
    )  # fmt: skip
    analysis = await world.analysis(case)
    assert all(float(o["spend"]["amount"]) <= 150 for o in analysis["options"]["items"])
    await decisions.choose(world.planner, case.id, Strategy.DO_NOTHING)
    proposal = (await world.analysis(case))["proposal"]
    assert proposal["strategy"] == "do_nothing"
    assert {a["kind"] for a in proposal["actions"]} == {"notify_customer"}
    with pytest.raises(BusinessRuleError, match="no 'cautious' option"):
        await decisions.choose(world.planner, case.id, Strategy.CAUTIOUS)


async def test_a_dismissed_case_ends_its_workflow(world: World) -> None:
    case = await world.email(*CONGESTION)
    await world.container.decisions.dismiss(world.planner, case.id, "false alarm")
    await world.settle()
    assert await world.status(case) is RunStatus.DONE


async def test_a_report_about_nothing_known_says_so(world: World) -> None:
    case = await world.email("Shipment SHIP-999 delayed", "SHIP-999 is delayed by 3 days.")
    analysis = await world.analysis(case)
    [unresolved, unknown] = analysis["situation"]["gaps"]
    assert unresolved.startswith("'SHIP-999' (shipment) is ambiguous")  # proposed, never picked
    assert "impact is unknown" in unknown
    assert analysis["proposal"] is None
    assert await world.status(case) is RunStatus.WAITING
