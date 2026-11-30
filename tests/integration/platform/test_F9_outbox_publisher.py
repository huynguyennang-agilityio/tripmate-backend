"""F9 Worker, scheduler, and cleanup: cases F9-1 to F9-4, the outbox publisher.

EPIC-11 spec, section 2.5; architecture.md, section 10; data-model.md, section 6.2;
api-design.md, section 5.1 (the `event` message). One publish pass, `publish_outbox`, sends
the new events in `id` order to each trip's Redis channel and sets `published_at`
(tests/INTERFACE.md, section "F9: Worker, scheduler, and cleanup").
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from app.platform.modules import Registry
from tests.integration.platform.f9_support import (
    EVENT_TYPE,
    QUIET_WAIT,
    add_and_commit,
    broker_fixture,  # noqa: F401 (the fixture `broker`)
    engine_fixture,  # noqa: F401 (the fixture `engine`)
    listener_fixture,  # noqa: F401 (the fixture `listener`)
    messages,
    migrate,
    outbox_rows,
    psubscribe,
    queue_fixture,  # noqa: F401 (the fixture `queue`)
    redis_fixture,  # noqa: F401 (the fixture `redis`)
    step,
    subscribe,
    trip_channel,
    wait_for_messages,
)
from tests.support import unreachable_redis_url


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


async def _publish(engine, redis, broker) -> int:
    # Imported here, so each test fails on its own while the code does not exist yet.
    from app.platform.jobs import publish_outbox

    return await step(publish_outbox(engine, redis, broker, Registry()))


# --- F9-1 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_1_committed_event_is_published_to_its_trips_channel_and_published_at_is_set(
    engine, redis, broker, queue, listener
) -> None:
    trip_id = uuid.uuid4()
    record_id = str(uuid.uuid4())
    await subscribe(listener, trip_channel(trip_id))
    trip_seq = await add_and_commit(engine, trip_id, {"id": record_id, "version": 3})
    [before] = await outbox_rows(engine)
    assert before["published_at"] is None

    published = await _publish(engine, redis, broker)

    assert published == 1
    [(channel, message)] = await wait_for_messages(listener, 1)
    assert channel == trip_channel(trip_id)
    # The `event` message of api-design.md, section 5.1.
    assert message["type"] == "event"
    assert message["tripId"] == str(trip_id)
    assert message["seq"] == trip_seq == 1
    assert message["event"] == EVENT_TYPE
    assert message["id"] == record_id
    assert message["version"] == 3
    # `at` is the row's `created_at` (data-model.md, section 6.2), in ISO 8601 with its zone.
    at = datetime.fromisoformat(message["at"])
    assert at.tzinfo is not None, message["at"]
    assert abs(at - before["created_at"]) <= timedelta(milliseconds=1), message["at"]
    [after] = await outbox_rows(engine)
    assert after["published_at"] is not None


# --- F9-2 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_2_three_waiting_events_are_published_in_id_order(
    engine, redis, broker, queue, listener
) -> None:
    trip_a, trip_b = uuid.uuid4(), uuid.uuid4()
    await psubscribe(listener, "trip:*")
    # Three events of two trips, interleaved, each in its own transaction.
    await add_and_commit(engine, trip_a, {"id": "a-1", "version": 1})
    await add_and_commit(engine, trip_b, {"id": "b-1", "version": 1})
    await add_and_commit(engine, trip_a, {"id": "a-2", "version": 2})
    rows = await outbox_rows(engine)
    assert [row["trip_id"] for row in rows] == [trip_a, trip_b, trip_a]

    published = await _publish(engine, redis, broker)

    assert published == 3
    ours = {trip_channel(trip_a), trip_channel(trip_b)}
    received = await wait_for_messages(listener, 3, channels=ours)
    assert [message["id"] for _, message in received] == ["a-1", "b-1", "a-2"]
    assert [(channel, message["seq"]) for channel, message in received] == [
        (trip_channel(trip_a), 1),
        (trip_channel(trip_b), 1),
        (trip_channel(trip_a), 2),
    ]
    assert all(row["published_at"] is not None for row in await outbox_rows(engine))


# --- F9-3 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_3_publisher_that_runs_again_after_publishing_publishes_nothing_twice(
    engine, redis, broker, queue, listener
) -> None:
    trip_id = uuid.uuid4()
    await subscribe(listener, trip_channel(trip_id))
    await add_and_commit(engine, trip_id, {"id": "first", "version": 1})
    await add_and_commit(engine, trip_id, {"id": "second", "version": 1})
    assert await _publish(engine, redis, broker) == 2
    first_pass = await wait_for_messages(listener, 2)
    published_at = [row["published_at"] for row in await outbox_rows(engine)]

    again = await _publish(engine, redis, broker)

    assert again == 0
    assert await messages(listener, wait=QUIET_WAIT) == []
    assert [message["id"] for _, message in first_pass] == ["first", "second"]
    # The rows keep the time of their one publication.
    assert [row["published_at"] for row in await outbox_rows(engine)] == published_at

    # A new event after that is the only one the next pass publishes.
    await add_and_commit(engine, trip_id, {"id": "third", "version": 1})
    assert await _publish(engine, redis, broker) == 1
    [(_, message)] = await wait_for_messages(listener, 1)
    assert (message["id"], message["seq"]) == ("third", 3)
    assert await messages(listener, wait=QUIET_WAIT) == []


# --- F9-4 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_4_redis_that_does_not_answer_leaves_published_at_empty_until_the_next_sweep(
    engine, redis, broker, queue, listener
) -> None:
    from app.platform.jobs import create_broker, publish_outbox
    from app.platform.redis_client import create_redis

    trip_id = uuid.uuid4()
    await subscribe(listener, trip_channel(trip_id))
    await add_and_commit(engine, trip_id, {"id": "waiting", "version": 1})

    # Redis on a closed local port (tests/INTERFACE.md, "Environment of the test run").
    down_url = unreachable_redis_url()
    down_redis = create_redis(down_url)
    down_broker = create_broker(down_url)
    try:
        try:
            result = await step(publish_outbox(engine, down_redis, down_broker, Registry()))
        except Exception:
            result = 0
        assert result == 0
    finally:
        await down_redis.aclose()

    [row] = await outbox_rows(engine)
    assert row["published_at"] is None

    # The next sweep, with Redis answering, publishes the event.
    assert await _publish(engine, redis, broker) == 1
    [(channel, message)] = await wait_for_messages(listener, 1)
    assert channel == trip_channel(trip_id)
    assert (message["id"], message["seq"]) == ("waiting", 1)
    [row] = await outbox_rows(engine)
    assert row["published_at"] is not None
