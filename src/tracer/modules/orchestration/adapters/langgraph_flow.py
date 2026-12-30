"""LangGraph decides which step runs next and checkpoints where a case is.

The nodes are thin on purpose: read the ids from the state, call one use case, return the next
step. Business data never lives in the state, so a checkpoint can always be thrown away.

    assess -> investigate -> plan -> explain -> decide <-(woken up)-+
                              ^                   |                 |
                              +-- data changed -- execute -> learn -+-> END
"""

from collections.abc import Awaitable, Callable
from typing import Any, Final, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from tracer.modules.orchestration.application.case_workflow import CaseWorkflow, Step
from tracer.modules.orchestration.application.runner import Observe
from tracer.shared.identifiers import DisruptionCaseId, TenantId

MAX_STEPS_PER_WAKE: Final = 50


class CaseState(TypedDict):
    tenant_id: str
    case_id: str
    next: str
    pause: bool  # wait for a wake-up before looking at the decision again
    because: str | None  # why planning starts again


class LangGraphFlow:
    def __init__(self, workflow: CaseWorkflow, checkpointer: BaseCheckpointSaver[Any]) -> None:
        self._workflow = workflow
        self._checkpointer = checkpointer

    async def advance(
        self, tenant_id: TenantId, case_id: DisruptionCaseId, observe: Observe
    ) -> bool:
        graph = self._graph(tenant_id, case_id, observe)
        config: Any = {
            "configurable": {"thread_id": str(case_id)},
            "recursion_limit": MAX_STEPS_PER_WAKE,
        }
        before = await graph.aget_state(config)
        given: Any
        if not before.values:
            given = CaseState(
                tenant_id=str(tenant_id), case_id=str(case_id), next="", pause=False, because=None
            )
        elif before.interrupts:
            given = Command(resume=True)
        elif before.next:
            given = None  # the worker died between two steps: go on from the last checkpoint
        else:
            return False
        await graph.ainvoke(given, config, durability="sync")
        return bool((await graph.aget_state(config)).next)

    def _graph(self, tenant: TenantId, case: DisruptionCaseId, observe: Observe) -> Any:
        flow = self._workflow

        def simple(
            step: Step, work: Callable[[TenantId, DisruptionCaseId], Awaitable[Step]]
        ) -> Callable[[CaseState], Awaitable[dict[str, Any]]]:
            async def node(_: CaseState) -> dict[str, Any]:
                following = await observe(step, lambda: work(tenant, case))
                return {"next": following.value, "pause": False}

            return node

        async def plan(state: CaseState) -> dict[str, Any]:
            following = await observe(
                Step.PLAN, lambda: flow.plan(tenant, case, because=state["because"])
            )
            return {"next": following.value, "because": None}

        async def decide(state: CaseState) -> dict[str, Any]:
            if state["pause"]:
                interrupt("waiting for a decision")
            following = await observe(Step.DECIDE, lambda: flow.decide(tenant, case))
            return {"next": following.value, "pause": following is Step.DECIDE}

        async def execute(_: CaseState) -> dict[str, Any]:
            following, because = await observe(Step.EXECUTE, lambda: flow.execute(tenant, case))
            return {"next": following.value, "because": because, "pause": True}

        async def learn(_: CaseState) -> dict[str, Any]:
            following = await observe(Step.LEARN, lambda: flow.learn(tenant, case))
            return {"next": following.value, "pause": True}

        nodes: dict[Step, Any] = {
            Step.ASSESS: simple(Step.ASSESS, flow.assess),
            Step.INVESTIGATE: simple(Step.INVESTIGATE, flow.investigate),
            Step.PLAN: plan,
            Step.EXPLAIN: simple(Step.EXPLAIN, flow.explain),
            Step.DECIDE: decide,
            Step.EXECUTE: execute,
            Step.LEARN: learn,
        }
        graph = StateGraph(CaseState)
        targets: dict[Any, str] = {s.value: s.value for s in nodes} | {Step.END.value: END}
        for step, node in nodes.items():
            graph.add_node(step.value, node)
            graph.add_conditional_edges(step.value, lambda state: state["next"], targets)
        graph.add_edge(START, Step.ASSESS.value)
        return graph.compile(checkpointer=self._checkpointer)
