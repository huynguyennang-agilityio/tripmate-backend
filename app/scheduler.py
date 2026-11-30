"""The scheduler process: `python -m app.scheduler`.

Checks the settings, scans the modules, then wakes every `SCHEDULER_TICK_SECONDS`, runs the
registered due-work queries, and enqueues what is due. It keeps no timers of its own: what is
due is read from PostgreSQL at each tick. A failing tick is logged and tried again at the next.
"""

from __future__ import annotations

import asyncio

from app.platform.config import Settings, load_settings_or_exit
from app.platform.db import create_engine
from app.platform.jobs import create_broker, tick_loop
from app.platform.logging import Observability, configure_logging
from app.platform.modules import scan_modules
from app.platform.process import stop_on_signal
from app.platform.redis_client import create_redis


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
    try:
        await broker.startup()
        await tick_loop(stop, engine, redis, broker, registry, observability)
    finally:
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
