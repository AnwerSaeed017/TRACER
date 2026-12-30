"""The loop every background worker runs: work while there is some, look again after a pause."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Final

logger = logging.getLogger("tracer.worker")

ERROR_PAUSE: Final = timedelta(seconds=5)


async def work_until_stopped(
    name: str,
    once: Callable[[], Awaitable[object]],  # falsy: there was nothing to do
    stop: asyncio.Event,
    poll_interval: timedelta,
    error_pause: timedelta = ERROR_PAUSE,
) -> None:
    logger.info("worker started", extra={"worker": name})
    while not stop.is_set():
        try:
            pause = timedelta(0) if await once() else poll_interval
        except Exception:  # e.g. the database is away: a worker waits and looks again
            logger.exception("worker cannot continue; will try again", extra={"worker": name})
            pause = error_pause
        if pause:
            with contextlib.suppress(TimeoutError):  # asked to stop: wake at once
                await asyncio.wait_for(stop.wait(), pause.total_seconds())
    logger.info("worker stopped", extra={"worker": name})
