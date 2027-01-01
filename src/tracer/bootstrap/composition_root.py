"""Build the object graph once, at start-up.

Every entry point (HTTP server, worker, CLI, test) calls ``build_container`` and receives
fully wired objects. Nothing else in the code base constructs its own dependencies, so
swapping an implementation (a real WMS for a mock, one model provider for another) is a
one-line change here.
"""

import os
import random
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from types import MappingProxyType

import httpx2
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tracer.modules.decisioning.adapters.persistence.repository import (
    SqlAlchemyDecisioningUnitOfWork,
    SqlAlchemyHoldStore,
)
from tracer.modules.decisioning.application.recovery_plans import RecoveryPlans
from tracer.modules.decisioning.application.supply_holds import SupplyHolds
from tracer.modules.execution.adapters.http_connector import Endpoint, HttpConnector
from tracer.modules.execution.adapters.persistence.repository import SqlAlchemyExecutionUnitOfWork
from tracer.modules.execution.application.plan_executor import PlanExecutor
from tracer.modules.execution.domain.values import TargetSystem
from tracer.modules.governance.adapters.identity.openid_connect import (
    OpenIdClient,
    OpenIdConnectProvider,
)
from tracer.modules.governance.adapters.persistence.store import SqlAlchemyGovernanceStore
from tracer.modules.governance.application.access_control import AccessControl
from tracer.modules.governance.application.single_sign_on import ProviderAccess, SingleSignOn
from tracer.modules.governance.domain.access import Role
from tracer.modules.ingestion.adapters.email.keyword_extractor import KeywordDisruptionExtractor
from tracer.modules.ingestion.adapters.email.parser import StandardLibraryEmailParser
from tracer.modules.ingestion.adapters.persistence.unit_of_work import (
    SqlAlchemyIngestionUnitOfWork,
)
from tracer.modules.ingestion.application.documents import (
    DocumentArchive,
    DocumentReader,
    DocumentText,
)
from tracer.modules.ingestion.application.email_intake import EmailIntake, ReceivesEmails
from tracer.modules.ingestion.application.intake import (
    DisruptionReportIntake,
    ReceivesDisruptionReports,
)
from tracer.modules.ingestion.domain.source_document import SourceDocumentId
from tracer.modules.knowledge.adapters.persistence.import_log import SqlAlchemyImportLog
from tracer.modules.knowledge.adapters.persistence.mapping_store import SqlAlchemyMappingStore
from tracer.modules.knowledge.adapters.persistence.unit_of_work import (
    SqlAlchemyGraphUnitOfWork,
    SqlAlchemyOntologyUnitOfWork,
)
from tracer.modules.knowledge.adapters.table_files import SpreadsheetReader
from tracer.modules.knowledge.application.assertion_ledger import AssertionLedger
from tracer.modules.knowledge.application.entity_registry import EntityRegistry
from tracer.modules.knowledge.application.entity_resolver import EntityResolver
from tracer.modules.knowledge.application.graph_explorer import GraphExplorer
from tracer.modules.knowledge.application.master_data import MasterDataImport
from tracer.modules.knowledge.application.ontology_registry import OntologyRegistry
from tracer.modules.knowledge.application.table_imports import TableImports
from tracer.modules.memory.adapters.persistence.store import SqlAlchemyEpisodeStore
from tracer.modules.memory.application.episodic_memory import EpisodicMemory
from tracer.modules.orchestration.adapters.messaging.wake_consumer import WakeCaseConsumer
from tracer.modules.orchestration.adapters.models.readers import (
    ModelColumnReader,
    ModelExplanationWriter,
    ModelSignalReader,
)
from tracer.modules.orchestration.adapters.persistence.store import (
    SqlAlchemyAnalysisStore,
    SqlAlchemyRunStore,
)
from tracer.modules.orchestration.application.case_decisions import CaseDecisions
from tracer.modules.orchestration.application.case_workflow import CaseServices, CaseWorkflow
from tracer.modules.orchestration.application.example import WorkedExample
from tracer.modules.orchestration.application.insights import Insights
from tracer.modules.orchestration.application.onboarding import Onboarding
from tracer.modules.orchestration.application.situation import SituationBuilder
from tracer.modules.reasoning.adapters.cp_sat_planner import CpSatPlanner
from tracer.modules.retrieval.adapters.messaging.index_consumer import IndexDocumentConsumer
from tracer.modules.retrieval.adapters.persistence.store import SqlAlchemyPassageStore
from tracer.modules.retrieval.application.evidence_index import EvidenceIndex
from tracer.modules.supply_chain.adapters.messaging.report_consumer import (
    DisruptionReportConsumer,
)
from tracer.modules.supply_chain.adapters.persistence.unit_of_work import (
    SqlAlchemySupplyChainUnitOfWork,
)
from tracer.modules.supply_chain.application.cases import DisruptionCases
from tracer.modules.supply_chain.application.detect_from_report import DetectDisruptionFromReport
from tracer.platform.configuration.settings import Settings, WebhookSource
from tracer.platform.database.engine import create_engine, create_session_factory
from tracer.platform.database.health import DatabaseHealthCheck
from tracer.platform.database.migrations import head_revision
from tracer.platform.database.tenancy import create_guarded_session_factory
from tracer.platform.messaging.dispatcher import DispatchPolicy, EventHandler, OutboxDispatcher
from tracer.platform.messaging.envelope import MessageContext
from tracer.platform.model_gateway.call_log import SqlAlchemyModelCallLog
from tracer.platform.model_gateway.gateway import ModelGateway, ModelProvider
from tracer.shared.clock import Clock, SystemClock
from tracer.shared.health import HealthCheck
from tracer.shared.identifiers import EvidenceId, TenantId

_GROQ_URL = "https://api.groq.com/openai/v1"
IDENTITY_TIMEOUT_SECONDS = 10.0
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    clock: Clock
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    readiness_checks: tuple[HealthCheck, ...]
    webhook_sources: Mapping[str, WebhookSource]
    disruption_intake: ReceivesDisruptionReports
    email_intake: ReceivesEmails
    event_handlers: tuple[EventHandler, ...]
    outbox_dispatcher: OutboxDispatcher
    ontology_registry: OntologyRegistry
    entity_registry: EntityRegistry
    entity_resolver: EntityResolver
    assertion_ledger: AssertionLedger
    graph_explorer: GraphExplorer
    master_data: MasterDataImport
    onboarding: Onboarding
    documents: DocumentReader
    archive: DocumentArchive
    access: AccessControl
    single_sign_on: SingleSignOn
    cases: DisruptionCases
    plans: RecoveryPlans
    executor: PlanExecutor
    memory: EpisodicMemory
    insights: Insights
    workflow: CaseWorkflow
    example: WorkedExample
    decisions: CaseDecisions
    runs: SqlAlchemyRunStore
    analyses: SqlAlchemyAnalysisStore
    model_calls: SqlAlchemyModelCallLog
    http_clients: tuple[httpx2.AsyncClient, ...]

    async def aclose(self) -> None:
        """Release pooled connections. Called once when the process shuts down."""
        for client in self.http_clients:
            await client.aclose()
        await self.engine.dispose()


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def dispatch_policy(settings: Settings) -> DispatchPolicy:
    return DispatchPolicy(
        batch_size=settings.outbox_batch_size,
        lease=timedelta(seconds=settings.outbox_lease_seconds),
        max_attempts=settings.outbox_max_attempts,
        backoff_base=timedelta(seconds=settings.outbox_backoff_base_seconds),
        backoff_max=timedelta(seconds=settings.outbox_backoff_max_seconds),
    )


def model_providers(settings: Settings) -> tuple[ModelProvider, ...]:
    """The configured model, then its fallback. Empty: everything is deterministic."""
    return _providers(
        settings,
        (settings.agent_llm_provider, settings.agent_llm_model),
        (settings.fallback_llm_provider, settings.fallback_llm_model),
    )


def judge_providers(settings: Settings) -> tuple[ModelProvider, ...]:
    """The model that grades explanations in evaluations. Empty: nothing is graded."""
    judge = settings.judge_llm_provider
    if judge == settings.agent_llm_provider and not settings.allow_shared_llm_provider:
        return ()
    return _providers(settings, (judge, settings.judge_llm_model))


def _providers(settings: Settings, *wanted: tuple[str, str]) -> tuple[ModelProvider, ...]:
    known = {
        "groq": (_GROQ_URL, settings.groq_api_key.get_secret_value()),
        "gemini": (_GEMINI_URL, settings.gemini_api_key.get_secret_value()),
        "ollama": (f"{settings.ollama_base_url.rstrip('/')}/v1", "ollama"),
    }
    return tuple(
        ModelProvider(name, known[name][0], model, known[name][1])
        for name, model in wanted
        if name != "none" and model and known[name][1]
    )


def build_container(
    settings: Settings,
    clock: Clock | None = None,
    *,
    worker_id: str | None = None,
    jitter: Callable[[float, float], float] = random.uniform,
    connector_client: httpx2.AsyncClient | None = None,  # tests: a simulator in this process
    identity_client: httpx2.AsyncClient | None = None,  # tests: a provider in this process
) -> Container:
    clock = clock or SystemClock()
    engine = create_engine(settings)
    # Everything below works for one tenant and cannot see another one's rows, except the four
    # that must look across tenants: whose token is this, which event or case is due, what did all
    # model calls cost today.
    sessions = create_guarded_session_factory(engine)
    system_sessions = create_session_factory(engine)

    def ingestion_unit_of_work(context: MessageContext) -> SqlAlchemyIngestionUnitOfWork:
        return SqlAlchemyIngestionUnitOfWork(sessions, clock, context)

    def supply_chain_unit_of_work(context: MessageContext) -> SqlAlchemySupplyChainUnitOfWork:
        return SqlAlchemySupplyChainUnitOfWork(sessions, clock, context)

    def graph_unit_of_work() -> SqlAlchemyGraphUnitOfWork:
        return SqlAlchemyGraphUnitOfWork(sessions, clock)

    disruption_intake = DisruptionReportIntake(ingestion_unit_of_work, clock)
    ontology_registry = OntologyRegistry(lambda: SqlAlchemyOntologyUnitOfWork(sessions), clock)
    parser = StandardLibraryEmailParser()

    # Graph writes validate against the tenant's current ontology, read through the registry.
    entity_registry = EntityRegistry(graph_unit_of_work, ontology_registry, clock)
    entity_resolver = EntityResolver(graph_unit_of_work, ontology_registry)
    # The extractor is a seam: a model-based one would replace the keyword baseline here.
    email_intake = EmailIntake(
        parser, KeywordDisruptionExtractor(), entity_resolver, disruption_intake
    )
    assertion_ledger = AssertionLedger(graph_unit_of_work, ontology_registry, clock)
    graph_explorer = GraphExplorer(graph_unit_of_work, clock)
    imports = SqlAlchemyImportLog(sessions)
    master_data = MasterDataImport(entity_registry, assertion_ledger, imports, clock)

    documents = DocumentReader(ingestion_unit_of_work, parser)
    archive = DocumentArchive(ingestion_unit_of_work, clock)

    async def read_document(tenant_id: TenantId, document_id: EvidenceId) -> DocumentText | None:
        found = await documents.read(tenant_id, [SourceDocumentId(document_id.value)])
        return found[0] if found else None

    evidence = EvidenceIndex(lambda: SqlAlchemyPassageStore(sessions), read_document)
    access = AccessControl(SqlAlchemyGovernanceStore(system_sessions), clock)
    identity_client = identity_client or httpx2.AsyncClient(timeout=IDENTITY_TIMEOUT_SECONDS)
    single_sign_on = SingleSignOn(
        access,
        {
            p.name: (
                ProviderAccess(
                    label=p.label,
                    tenant_id=TenantId(p.tenant_id),
                    roles={group: Role(role) for group, role in p.roles.items()},
                ),
                OpenIdConnectProvider(
                    identity_client,
                    OpenIdClient(
                        issuer=p.issuer,
                        client_id=p.client_id,
                        client_secret=p.client_secret.get_secret_value(),
                        scope=p.scope,
                        groups_claim=p.groups_claim,
                    ),
                    clock,
                ),
            )
            for p in settings.identity_providers
        },
    )
    cases = DisruptionCases(supply_chain_unit_of_work, clock)
    plans = RecoveryPlans(lambda: SqlAlchemyDecisioningUnitOfWork(sessions, clock), clock)
    holds = SupplyHolds(SqlAlchemyHoldStore(sessions), clock)
    memory = EpisodicMemory(SqlAlchemyEpisodeStore(sessions))
    runs = SqlAlchemyRunStore(system_sessions, clock)
    analyses = SqlAlchemyAnalysisStore(sessions, clock)

    connector_client = connector_client or httpx2.AsyncClient(
        timeout=settings.connector_timeout_seconds
    )
    executor = PlanExecutor(
        lambda: SqlAlchemyExecutionUnitOfWork(sessions, clock),
        HttpConnector(
            connector_client,
            {
                (TenantId(c.tenant_id), TargetSystem(c.target)): Endpoint(
                    c.base_url, c.token.get_secret_value()
                )
                for c in settings.connectors
            },
        ),
        clock,
    )
    model_client = httpx2.AsyncClient(timeout=settings.llm_timeout_seconds)
    providers = model_providers(settings)
    model_calls = SqlAlchemyModelCallLog(system_sessions)
    gateway = ModelGateway(
        model_client,
        providers,
        model_calls,
        clock,
        daily_token_budget=settings.llm_daily_token_budget,
    )
    planner = CpSatPlanner(settings.planner_time_limit_seconds)
    workflow = CaseWorkflow(
        CaseServices(
            cases=cases,
            situations=SituationBuilder(
                entity_resolver, graph_explorer, imports, holds, analyses, access, clock
            ),
            evidence=evidence,
            memory=memory,
            planner=planner,
            plans=plans,
            holds=holds,
            executor=executor,
            registry=entity_registry,
            ledger=assertion_ledger,
            analyses=analyses,
            clock=clock,
            signal_reader=ModelSignalReader(gateway) if providers else None,
            explanation_writer=ModelExplanationWriter(gateway) if providers else None,
        )
    )

    # Every in-process event subscriber. A new consumer is one line here.
    handlers: tuple[EventHandler, ...] = (
        # Indexed first, so the evidence can be found by the time the case is investigated.
        IndexDocumentConsumer(evidence),
        DisruptionReportConsumer(DetectDisruptionFromReport(supply_chain_unit_of_work, clock)),
        WakeCaseConsumer(runs),
    )

    return Container(
        settings=settings,
        clock=clock,
        engine=engine,
        session_factory=system_sessions,
        readiness_checks=(DatabaseHealthCheck(engine, head_revision(settings.migrations_dir)),),
        webhook_sources=MappingProxyType({s.name: s for s in settings.webhook_sources}),
        disruption_intake=disruption_intake,
        email_intake=email_intake,
        event_handlers=handlers,
        outbox_dispatcher=OutboxDispatcher(
            system_sessions,
            clock,
            handlers,
            dispatch_policy(settings),
            worker_id or default_worker_id(),
            jitter,
        ),
        ontology_registry=ontology_registry,
        entity_registry=entity_registry,
        entity_resolver=entity_resolver,
        assertion_ledger=assertion_ledger,
        graph_explorer=graph_explorer,
        master_data=master_data,
        onboarding=Onboarding(
            TableImports(
                master_data,
                entity_registry,
                graph_explorer,
                SqlAlchemyMappingStore(sessions),
                imports,
                clock,
            ),
            SpreadsheetReader(),
            archive,
            access,
            ModelColumnReader(gateway) if providers else None,
        ),
        documents=documents,
        archive=archive,
        access=access,
        single_sign_on=single_sign_on,
        cases=cases,
        plans=plans,
        executor=executor,
        memory=memory,
        insights=Insights(memory, graph_explorer),
        workflow=workflow,
        example=WorkedExample(planner, clock),
        decisions=CaseDecisions(workflow, cases, plans, executor, access, runs),
        runs=runs,
        analyses=analyses,
        model_calls=model_calls,
        http_clients=(connector_client, model_client, identity_client),
    )
