"""The code agent's own F9 tests: the loops of the worker and the queue gauges."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.platform.modules import Registry
from tests.integration.platform.f9_support import (
    EVENT_TYPE,
    add_and_commit,
    broker_fixture,  # noqa: F401 (the fixture `broker`)
    engine_fixture,  # noqa: F401 (the fixture `engine`)
    enqueued,
    migrate,
    outbox_rows,
    queue_fixture,  # noqa: F401 (the fixture `queue`)
    redis_fixture,  # noqa: F401 (the fixture `redis`)
    step,
)


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


class _Observed:
    def __init__(self) -> None:
        self.state: tuple[int, float] | None = None

    def set_queue_state(self, depth: int, age: float) -> None:
        self.state = (depth, age)


async def handler(session: object, event: object) -> None:
    return None


@pytest.mark.asyncio
async def test_F9_sweep_loop_publishes_and_stops_when_told(engine, redis, broker, queue) -> None:
    from app.platform.jobs import sweep_loop

    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, handler)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    stop = asyncio.Event()
    task = asyncio.create_task(sweep_loop(stop, engine, redis, broker, registry))
    for _ in range(50):
        if all(row["published_at"] for row in await outbox_rows(engine)):
            break
        await asyncio.sleep(0.1)
    stop.set()
    await step(task)
    assert all(row["published_at"] for row in await outbox_rows(engine))
    assert len(await enqueued(queue)) == 1


@pytest.mark.asyncio
async def test_F9_queue_state_reports_depth_and_age_of_oldest_job(
    engine, redis, broker, queue
) -> None:
    from app.platform.jobs import report_queue_state

    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, handler)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    await add_and_commit(engine, uuid.uuid4(), {"id": "y", "version": 1})
    from app.platform.jobs import publish_outbox

    await step(publish_outbox(engine, redis, broker, registry))
    seen = _Observed()
    await step(report_queue_state(redis, seen))  # type: ignore[arg-type]
    assert seen.state is not None
    depth, age = seen.state
    assert depth == 2
    assert 0 <= age < 30
