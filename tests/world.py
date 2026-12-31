"""One tenant with the demo company, the ERP/WMS simulator, and a worker driven by hand."""

from datetime import timedelta
from email.message import EmailMessage
from typing import Any

import httpx2
from langgraph.checkpoint.memory import InMemorySaver

from tracer.bootstrap.composition_root import Container
from tracer.entrypoints.demo.company import SOURCE_SYSTEM, rows
from tracer.modules.governance.domain.access import Principal, Role
from tracer.modules.ingestion.application.email_intake import InboundEmail
from tracer.modules.knowledge.application.graph_explorer import Subgraph, Walk
from tracer.modules.knowledge.application.master_data import EntityRow, RelationRow
from tracer.modules.knowledge.domain.nodes import GraphNode
from tracer.modules.orchestration.adapters.langgraph_flow import LangGraphFlow
from tracer.modules.orchestration.application.runner import RunStatus, WorkflowRunner
from tracer.modules.supply_chain.domain.disruption_case import DisruptionCase
from tracer.platform.messaging.envelope import MessageContext
from tracer.shared.identifiers import EvidenceId, TenantId, UserId

SIMULATOR_TOKEN = "simulator-token"  # of the in-process simulator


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
        await self.load(*rows(self.container.clock.now()))

    async def load(self, entities: list[EntityRow], relations: list[RelationRow]) -> None:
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

    async def neighbourhood(self, node: GraphNode) -> Subgraph:
        return await self.container.graph_explorer.walk(
            self.tenant, Walk(seeds=frozenset({node.id}), max_depth=1)
        )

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
            method, path, headers={"Authorization": f"Bearer {SIMULATOR_TOKEN}"}, **options
        )
        response.raise_for_status()
        return response.json() if response.content else None

    async def operations(self) -> list[tuple[str, bool]]:
        return [(o["operation"], o["reversed"]) for o in await self.simulator("GET", "/operations")]


class Api:
    """The app over HTTP, called as one person at a time."""

    def __init__(self, world: World, client: httpx2.AsyncClient) -> None:
        self.world = world
        self._client = client
        self._tokens: dict[tuple[str, str], str] = {}

    async def token(self, role: Role, name: str, tenant: TenantId | None = None) -> str:
        return await self.world.container.access.issue_token(
            tenant or self.world.tenant, name=name, role=role
        )

    async def call(
        self, who: str | None, method: str, path: str, *, expect: int = 200, **options: Any
    ) -> Any:
        headers = options.pop("headers", {})
        if who is not None:
            headers["Authorization"] = f"Bearer {who}"
        response = await self._client.request(method, path, headers=headers, **options)
        assert response.status_code == expect, response.text
        return response.json() if response.content else None
