"""F9 Worker, scheduler, and cleanup: cases F9-5 and F9-6, event handlers as jobs.

EPIC-11 spec, section 2.5; architecture.md, sections 5.2 and 10. Handlers that modules register
for an event type run as Taskiq jobs, one per event and handler, and are idempotent. The
publish pass enqueues the jobs on the Taskiq queue in Redis; the tests read them there and run
them with `run_event_handler`, as the worker would (tests/INTERFACE.md, section "F9: Worker,
scheduler, and cleanup").
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.platform.modules import Registry
from tests.integration.platform.f9_support import (
    EVENT_TYPE,
    add_and_commit,
    broker_fixture,  # noqa: F401 (the fixture `broker`)
    engine_fixture,  # noqa: F401 (the fixture `engine`)
    enqueued,
    fetch,
    handler_name,
    migrate,
    outbox_rows,
    probe_table_fixture,  # noqa: F401 (the fixture `probe_table`)
    queue_fixture,  # noqa: F401 (the fixture `queue`)
    redis_fixture,  # noqa: F401 (the fixture `redis`)
    step,
)

OTHER_TYPE = "settlement.changed"

# The probe table the handlers write into, set by each test.
PROBE: dict[str, str] = {}


async def _record(label: str, session: Any, event: Any) -> None:
    # The table name is made by the test, never taken from input.
    await session.execute(
        text(f"INSERT INTO {PROBE['table']} (label, event_id) VALUES (:label, :event_id)"),  # noqa: S608
        {"label": f"{label}:{event.payload['id']}", "event_id": event.id},
    )


async def readiness_handler(session: Any, event: Any) -> None:
    """Writes one row each time it runs: it is not idempotent by itself."""
    await _record("readiness", session, event)


async def itinerary_handler(session: Any, event: Any) -> None:
    await _record("itinerary", session, event)


async def other_type_handler(session: Any, event: Any) -> None:
    await _record("other", session, event)


def _registry() -> Registry:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, readiness_handler)
    registry.add_event_handler(EVENT_TYPE, itinerary_handler)
    registry.add_event_handler(OTHER_TYPE, other_type_handler)
    return registry


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


@pytest.fixture(autouse=True)
def probe(probe_table: str) -> None:
    PROBE["table"] = probe_table


async def _publish(engine, redis, broker, registry: Registry) -> int:
    # Imported here, so each test fails on its own while the code does not exist yet.
    from app.platform.jobs import publish_outbox

    return await step(publish_outbox(engine, redis, broker, registry))


async def _probe_rows(engine) -> list[tuple[str, int]]:
    rows = await fetch(engine, f"SELECT label, event_id FROM {PROBE['table']} ORDER BY n")  # noqa: S608
    return [(row[0], row[1]) for row in rows]


def _handler_jobs(messages: list[Any]) -> list[dict[str, Any]]:
    return [message.kwargs for message in messages]


# --- F9-5 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_5_event_with_two_registered_handlers_gives_one_job_per_handler(
    engine, redis, broker, queue
) -> None:
    trip_id = uuid.uuid4()
    await add_and_commit(engine, trip_id, {"id": "expense-1", "version": 1})
    [row] = await outbox_rows(engine)
    assert await enqueued(queue) == []

    assert await _publish(engine, redis, broker, _registry()) == 1

    messages = await enqueued(queue)
    jobs = _handler_jobs(messages)
    # Two jobs, one for each handler of the event's type; none for the other type's handler.
    assert len(jobs) == 2, jobs
    assert sorted(job["handler"] for job in jobs) == sorted(
        [handler_name(readiness_handler), handler_name(itinerary_handler)]
    )
    assert [job["event_id"] for job in jobs] == [row["id"], row["id"]]
    # One Taskiq task runs every handler's job.
    assert len({message.task_name for message in messages}) == 1
    # Enqueueing a job runs nothing yet.
    assert await _probe_rows(engine) == []

    # A pass with nothing new enqueues nothing more.
    assert await _publish(engine, redis, broker, _registry()) == 0
    assert len(await enqueued(queue)) == 2

    # Each job runs its own handler for the event.
    from app.platform.jobs import run_event_handler

    for job in jobs:
        await step(run_event_handler(engine, _registry(), **job))
    assert sorted(await _probe_rows(engine)) == [
        ("itinerary:expense-1", row["id"]),
        ("readiness:expense-1", row["id"]),
    ]


# --- F9-6 ---------------------------------------------------------------------------------

# What `guarded_handler` was given, one entry per call.
seen_events: list[dict[str, Any]] = []


async def guarded_handler(session: Any, event: Any) -> None:
    """Re-checks the database before acting (architecture.md, section 10): it writes its row
    only when no row for the event it is given exists yet. The platform keeps no record of
    handled jobs; the handler is responsible (product owner, F9-6)."""
    seen_events.append(
        {
            "id": event.id,
            "trip_id": event.trip_id,
            "trip_seq": event.trip_seq,
            "type": event.type,
            "payload": event.payload,
        }
    )
    # The table name is made by the test, never taken from input.
    await session.execute(
        text(
            f"INSERT INTO {PROBE['table']} (label, event_id) "  # noqa: S608
            f"SELECT :label, :event_id WHERE NOT EXISTS "
            f"(SELECT 1 FROM {PROBE['table']} WHERE event_id = :event_id)"
        ),
        {"label": f"guarded:{event.payload['id']}", "event_id": event.id},
    )


@pytest.mark.asyncio
async def test_F9_6_handler_job_that_runs_twice_for_one_event_changes_nothing_the_second_time(
    engine, redis, broker, queue
) -> None:
    from app.platform.jobs import run_event_handler

    seen_events.clear()
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, guarded_handler)
    trip_id = uuid.uuid4()
    payload = {"id": "expense-1", "version": 1}
    await add_and_commit(engine, trip_id, payload)
    assert await _publish(engine, redis, broker, registry) == 1
    [job] = _handler_jobs(await enqueued(queue))
    [row] = await outbox_rows(engine)
    assert job == {"event_id": row["id"], "handler": handler_name(guarded_handler)}

    await step(run_event_handler(engine, registry, **job))
    after_first_run = await _probe_rows(engine)
    assert after_first_run == [("guarded:expense-1", row["id"])]

    # The same job again, for the same event and handler.
    await step(run_event_handler(engine, registry, **job))

    # Exactly one row: the second run changed nothing.
    assert await _probe_rows(engine) == after_first_run
    # Both runs gave the handler the same event.
    expected = {
        "id": row["id"],
        "trip_id": trip_id,
        "trip_seq": 1,
        "type": EVENT_TYPE,
        "payload": payload,
    }
    assert seen_events == [expected, expected]
