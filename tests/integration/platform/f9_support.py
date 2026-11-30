"""Helpers of the F9 background work tests (tests/INTERFACE.md, section "F9: Worker, scheduler,
and cleanup").

The tests call the background work as awaitable functions of `app.platform.jobs`, one pass at a
time, against the real PostgreSQL and Redis: one publish pass of the outbox, one run of a
handler's job, one tick of the scheduler, one cleanup. They pass a `Registry` they build
themselves. They see what was enqueued by reading the Taskiq queue in Redis (the stream
`QUEUE_NAME` of a `taskiq_redis.RedisStreamBroker`), and what was published by subscribing to the
trip's channel.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from tests.support import database_engine, real_database_url, real_redis_url, run_alembic

# A step that waits longer than this has hung.
STEP_TIMEOUT = 30.0

# How long a test waits for a message that must not come.
QUIET_WAIT = 1.0

EVENT_TYPE = "expense.changed"


def _output(result: Any) -> str:
    return (
        f"exit code {result.returncode}\n--- stdout\n{result.stdout}\n--- stderr\n{result.stderr}"
    )


def migrate() -> None:
    """Bring the database of TEST_DATABASE_URL to the head migration (as in F8)."""
    result = run_alembic(real_database_url(), "upgrade", "head")
    assert result.returncode == 0, _output(result)


def trip_channel(trip_id: uuid.UUID) -> str:
    """The trip's Redis channel (tests/INTERFACE.md, F9)."""
    return f"trip:{trip_id}"


def handler_name(handler: Any) -> str:
    """How a handler's job names its handler (tests/INTERFACE.md, F9)."""
    return f"{handler.__module__}.{handler.__qualname__}"


def job_task_name(job: Any) -> str:
    """The Taskiq task name of a job a module registered (tests/INTERFACE.md, F9)."""
    return f"{job.__module__}:{job.__name__}"


async def step(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, timeout=STEP_TIMEOUT)


@pytest.fixture(name="engine")
async def engine_fixture() -> AsyncIterator[Any]:
    async with database_engine(real_database_url()) as engine:
        yield engine


@pytest.fixture(name="redis")
async def redis_fixture() -> AsyncIterator[Redis]:
    """The app's Redis client on the real Redis."""
    from app.platform.redis_client import create_redis

    client = create_redis(real_redis_url())
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture(name="queue")
async def queue_fixture() -> AsyncIterator[Redis]:
    """A Redis client of the test's own; the Taskiq stream is deleted before and after the test."""
    from app.platform.jobs import QUEUE_NAME

    client = Redis.from_url(real_redis_url())
    await client.delete(QUEUE_NAME)
    try:
        yield client
    finally:
        await client.delete(QUEUE_NAME)
        await client.aclose()


@pytest.fixture(name="broker")
async def broker_fixture() -> AsyncIterator[Any]:
    """The app's Taskiq broker on the real Redis, started: a stream broker, which acks jobs."""
    from taskiq_redis import RedisStreamBroker

    from app.platform.jobs import QUEUE_NAME, create_broker

    made = create_broker(real_redis_url())
    assert isinstance(made, RedisStreamBroker), (
        f"create_broker gave a {type(made).__name__}, not a taskiq_redis.RedisStreamBroker"
    )
    assert made.queue_name == QUEUE_NAME
    await made.startup()
    try:
        yield made
    finally:
        await made.shutdown()


async def enqueued(queue: Redis) -> list[Any]:
    """The Taskiq messages waiting in the queue, oldest first."""
    from taskiq import TaskiqMessage

    from app.platform.jobs import QUEUE_NAME

    # XRANGE gives the stream's entries oldest first; RedisStreamBroker.kick writes the
    # message in the field `data`.
    entries = await queue.xrange(QUEUE_NAME, "-", "+")
    return [TaskiqMessage.model_validate_json(fields[b"data"]) for _entry_id, fields in entries]


@pytest.fixture(name="listener")
async def listener_fixture() -> AsyncIterator[Any]:
    """A Redis pub/sub connection of the test's own."""
    client = Redis.from_url(real_redis_url())
    pubsub = client.pubsub()
    try:
        yield pubsub
    finally:
        await pubsub.aclose()
        await client.aclose()


async def subscribe(pubsub: Any, *channels: str) -> None:
    await pubsub.subscribe(*channels)
    await _confirm(pubsub, len(channels))


async def psubscribe(pubsub: Any, pattern: str) -> None:
    await pubsub.psubscribe(pattern)
    await _confirm(pubsub, 1)


async def _confirm(pubsub: Any, count: int) -> None:
    confirmed = 0
    deadline = time.monotonic() + STEP_TIMEOUT
    while confirmed < count:
        assert time.monotonic() < deadline, "Redis did not confirm the subscription"
        message = await pubsub.get_message(timeout=1.0)
        if message and message["type"] in ("subscribe", "psubscribe"):
            confirmed += 1


async def messages(
    pubsub: Any, *, wait: float, channels: set[str] | None = None
) -> list[tuple[str, dict[str, Any]]]:
    """Every message that arrives within `wait` seconds, as (channel, JSON), in arrival order.

    With `channels`, messages of other channels (another test's trips) are left out.
    """
    received: list[tuple[str, dict[str, Any]]] = []
    deadline = time.monotonic() + wait
    while (left := deadline - time.monotonic()) > 0:
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=min(left, 0.2))
        if not message or message["type"] not in ("message", "pmessage"):
            continue
        channel = message["channel"]
        channel = channel.decode() if isinstance(channel, bytes) else channel
        if channels is not None and channel not in channels:
            continue
        data = message["data"]
        received.append((channel, json.loads(data.decode() if isinstance(data, bytes) else data)))
    return received


async def wait_for_messages(
    pubsub: Any, count: int, *, channels: set[str] | None = None
) -> list[tuple[str, dict[str, Any]]]:
    """The first `count` messages; fails when they do not all come within STEP_TIMEOUT."""
    received: list[tuple[str, dict[str, Any]]] = []
    deadline = time.monotonic() + STEP_TIMEOUT
    while len(received) < count and time.monotonic() < deadline:
        received += await messages(pubsub, wait=0.5, channels=channels)
    assert len(received) >= count, f"expected {count} messages, got {received}"
    return received


async def add_and_commit(
    engine: Any, trip_id: uuid.UUID, payload: dict[str, Any], type: str = EVENT_TYPE
) -> int:
    """Add one event in a transaction of the test's own and commit; return its `trip_seq`."""
    from app.platform.outbox import add_event

    async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
        return await step(add_event(session, trip_id=trip_id, type=type, payload=payload))


async def outbox_rows(engine: Any) -> list[dict[str, Any]]:
    """The rows of `outbox_events`, in `id` order."""
    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT id, trip_id, trip_seq, type, created_at, published_at "
                "FROM outbox_events ORDER BY id"
            )
        )
        return [dict(row) for row in rows.mappings()]


async def execute(engine: Any, sql: str, params: dict[str, Any] | None = None) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params or {})


async def fetch(engine: Any, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    async with engine.connect() as connection:
        return list(await connection.execute(text(sql), params or {}))


@pytest.fixture(name="probe_table")
async def probe_table_fixture(engine: Any) -> AsyncIterator[str]:
    """A table of the test's own, dropped after the test."""
    name = f"f9probe_{uuid.uuid4().hex[:8]}"
    await execute(
        engine,
        f"CREATE TABLE {name} (n serial PRIMARY KEY, label text NOT NULL, "
        "event_id bigint, due_at timestamptz)",
    )
    try:
        yield name
    finally:
        await execute(engine, f"DROP TABLE IF EXISTS {name}")
