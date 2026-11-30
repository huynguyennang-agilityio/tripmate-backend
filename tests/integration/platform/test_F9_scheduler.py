"""F9 Worker, scheduler, and cleanup: cases F9-7 and F9-8, the scheduler.

EPIC-11 spec, section 2.5; architecture.md, section 10. The scheduler wakes every minute, runs
each registered due-work query against PostgreSQL, and enqueues what is due on the Taskiq queue
in Redis; it keeps no timers of its own. The tests run one tick at a time with
`scheduler_tick` and read the queue (tests/INTERFACE.md, section "F9: Worker, scheduler, and
cleanup").
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from app.platform.modules import Registry
from tests.integration.platform.f9_support import (
    broker_fixture,  # noqa: F401 (the fixture `broker`)
    engine_fixture,  # noqa: F401 (the fixture `engine`)
    enqueued,
    execute,
    job_task_name,
    migrate,
    probe_table_fixture,  # noqa: F401 (the fixture `probe_table`)
    queue_fixture,  # noqa: F401 (the fixture `queue`)
    step,
)
from tests.support import real_redis_url

# The probe table the due-work query reads, set by each test.
PROBE: dict[str, str] = {}


async def start_trip(item: str) -> None:
    """The job the probe module registers; the tests only enqueue it."""


async def due_trips(session: Any) -> list[Any]:
    """The probe module's due-work query: one job for each probe row whose time has come."""
    from app.platform.jobs import DueJob

    # The table name is made by the test, never taken from input.
    rows = await session.execute(
        text(f"SELECT label FROM {PROBE['table']} WHERE due_at <= now() ORDER BY n")  # noqa: S608
    )
    return [DueJob(job=start_trip, kwargs={"item": row[0]}) for row in rows]


def _registry() -> Registry:
    """What the probe module registers at start-up: its job and its due-work query."""
    registry = Registry()
    registry.add_job(start_trip)
    registry.add_due_work(due_trips)
    return registry


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


@pytest.fixture(autouse=True)
def probe(probe_table: str) -> None:
    PROBE["table"] = probe_table


async def _tick(engine, broker, registry: Registry) -> int:
    # Imported here, so each test fails on its own while the code does not exist yet.
    from app.platform.jobs import scheduler_tick

    return await step(scheduler_tick(engine, broker, registry))


def _jobs(messages: list[Any]) -> list[tuple[str, list[Any], dict[str, Any]]]:
    return [(message.task_name, message.args, message.kwargs) for message in messages]


# --- F9-7 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_7_due_work_query_with_one_due_item_is_enqueued_at_the_schedulers_next_tick(
    engine, broker, queue
) -> None:
    from app.platform.jobs import SCHEDULER_TICK_SECONDS

    # The scheduler wakes every minute.
    assert SCHEDULER_TICK_SECONDS == 60
    table = PROBE["table"]
    await execute(
        engine,
        f"INSERT INTO {table} (label, due_at) VALUES "  # noqa: S608
        "('due-1', now() - interval '1 minute'), ('later-1', now() + interval '1 day')",
    )
    # Nothing is enqueued before the tick.
    assert await enqueued(queue) == []

    enqueued_count = await _tick(engine, broker, _registry())

    assert enqueued_count == 1
    assert _jobs(await enqueued(queue)) == [(job_task_name(start_trip), [], {"item": "due-1"})]


# --- F9-8 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_8_scheduler_that_restarts_while_work_is_due_enqueues_it_after_the_restart(
    engine, broker, queue
) -> None:
    from app.platform.jobs import create_broker

    table = PROBE["table"]
    await execute(
        engine,
        f"INSERT INTO {table} (label, due_at) VALUES ('due-1', now() + interval '1 day')",  # noqa: S608
    )
    # The first scheduler ticks while nothing is due yet, then stops.
    assert await _tick(engine, broker, _registry()) == 0
    assert await enqueued(queue) == []

    # While it is stopped, the work's time comes.
    await execute(
        engine,
        f"UPDATE {table} SET due_at = now() - interval '5 minutes' WHERE label = 'due-1'",  # noqa: S608
    )

    # A new scheduler, with nothing kept from the first: its own broker and its own scan.
    restarted = create_broker(real_redis_url())
    await restarted.startup()
    try:
        enqueued_count = await _tick(engine, restarted, _registry())
    finally:
        await restarted.shutdown()

    assert enqueued_count == 1
    assert _jobs(await enqueued(queue)) == [(job_task_name(start_trip), [], {"item": "due-1"})]
