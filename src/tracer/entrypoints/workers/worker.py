"""The worker process: ``tracer worker``. Loops side by side:

    outbox      deliver committed events to their consumers
    workflow    continue disruption cases that were woken up (several at once: planning runs in a
                thread and waits for the solver, so one large case does not hold up the others)

Run one or several; ``FOR UPDATE SKIP LOCKED`` keeps them from claiming the same work, and leases
let a surviving worker pick up what a dead one had claimed. Stop with Ctrl+C: the current work
finishes, then the loops exit. A hard kill is also safe; that is what the leases are for.
"""

import asyncio
from datetime import timedelta
from uuid import UUID

from tracer.bootstrap.composition_root import build_container
from tracer.bootstrap.workflow import open_workflow_runner
from tracer.platform.configuration.settings import Settings
from tracer.platform.worker_loop import work_until_stopped


async def run_worker(settings: Settings, stop: asyncio.Event | None = None) -> None:
    container = build_container(settings)
    stop = stop or asyncio.Event()
    try:
        async with open_workflow_runner(container) as runner, asyncio.TaskGroup() as loops:
            for name, once, seconds in (
                (
                    "outbox",
                    container.outbox_dispatcher.dispatch_once,
                    settings.outbox_poll_interval_seconds,
                ),
                *(
                    (f"workflow {n + 1}", runner.run_once, settings.workflow_poll_interval_seconds)
                    for n in range(settings.workflow_concurrency)
                ),
            ):
                loops.create_task(work_until_stopped(name, once, stop, timedelta(seconds=seconds)))
    except asyncio.CancelledError:  # Ctrl+C: asyncio.run cancels the main task
        stop.set()
    finally:
        await container.aclose()


async def replay_dead_event(settings: Settings, event_id: UUID, *, actor: str, reason: str) -> bool:
    container = build_container(settings)
    try:
        return await container.outbox_dispatcher.replay_dead(event_id, actor=actor, reason=reason)
    finally:
        await container.aclose()
