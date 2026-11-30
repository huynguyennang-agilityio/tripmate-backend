"""The worker process: `python -m app.worker`.

Checks the settings, scans the modules, then runs three things in one event loop until SIGTERM:

- the Taskiq worker, which runs the jobs the modules registered and the event handler jobs. A job is
  acknowledged on the Redis stream only after it ended; on SIGTERM running jobs get
  `WORKER_STOP_WAIT_SECONDS` to end, so the deploy's stop grace period must be longer, and a job
  cut off anyway is delivered again to a worker that starts;
- the outbox publisher, a pass every few seconds (`PUBLISH_SWEEP_SECONDS`), which is also how soon
  an event leaves after its commit;
- the daily cleanup.

PostgreSQL or Redis not answering never ends the process: each pass logs and tries again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from taskiq import AsyncBroker
from taskiq.receiver import Receiver

from app.platform.config import Settings, load_settings_or_exit
from app.platform.db import create_engine
from app.platform.jobs import (
    MAX_ASYNC_JOBS,
    RETRY_SECONDS,
    WORKER_STOP_WAIT_SECONDS,
    cleanup_loop,
    create_broker,
    ensure_queue_group,
    sweep_loop,
    wire_broker,
)
from app.platform.logging import Observability, configure_logging
from app.platform.modules import scan_modules
from app.platform.process import stop_on_signal
from app.platform.redis_client import create_redis

log = logging.getLogger(__name__)


async def _run_receiver(stop: asyncio.Event, broker: AsyncBroker) -> None:
    """The Taskiq worker; started again when Redis made it fail."""
    while not stop.is_set():
        try:
            await ensure_queue_group(broker)
            receiver = Receiver(
                broker,
                max_async_tasks=MAX_ASYNC_JOBS,
                propagate_exceptions=False,
                wait_tasks_timeout=WORKER_STOP_WAIT_SECONDS,
                run_startup=False,
            )
            await receiver.listen(stop)
        except Exception as error:
            log.warning("The job worker stopped (%s); starting it again", type(error).__name__)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=RETRY_SECONDS)


async def run(settings: Settings) -> None:
    configure_logging()
    registry = scan_modules()
    engine = create_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    redis = create_redis(settings.redis_url.get_secret_value())
    broker = create_broker(settings.redis_url.get_secret_value())
    observability = Observability(settings)
    stop = stop_on_signal()
    observability.start(engine, redis)
    wire_broker(broker, engine, registry, observability)
    # Started once below; the receiver never starts it again (it is made again after a failure).
    broker.is_worker_process = True
    try:
        await broker.startup()
        await asyncio.gather(
            _run_receiver(stop, broker),
            sweep_loop(stop, engine, redis, broker, registry, observability),
            cleanup_loop(stop, engine, redis, observability),
        )
    finally:
        # Each close runs even when an earlier one fails.
        try:
            await broker.shutdown()
        finally:
            try:
                await redis.aclose()
            finally:
                try:
                    await observability.shutdown()
                finally:
                    await engine.dispose()


def main() -> None:
    asyncio.run(run(load_settings_or_exit()))


if __name__ == "__main__":
    main()
