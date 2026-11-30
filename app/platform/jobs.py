"""Background work on Taskiq with Redis (EPIC-11 spec, section 2.5).

- The broker (`create_broker`): a Taskiq `RedisStreamBroker` on the Redis stream `QUEUE_NAME`. A
  consumer group reads it and acknowledges a job only after it ended, so a job whose worker died
  is delivered again; a failed job is retried with a delay.
- The outbox publisher (`publish_outbox`): one pass sends the events not published yet, in `id`
  order, to the trip's channel `trip:<trip_id>`, enqueues one job per registered handler, and
  sets `published_at`.
- Event handlers as jobs (`run_event_handler`): the platform loads the event and calls the
  handler in a transaction of its own. It keeps no record of handled jobs: each handler is
  idempotent itself and re-checks the database (architecture.md, section 10).
- The scheduler (`scheduler_tick`): runs each registered due-work query and enqueues what is due
  and not already waiting in the queue. It keeps no state of its own.
- Daily cleanup (`cleanup`): old idempotency keys and published outbox rows.

Every function is one awaitable pass; the loops that repeat them are `sweep_loop`, `cleanup_loop`,
and `tick_loop`, which `app/worker.py` and `app/scheduler.py` run.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from taskiq import AsyncBroker, TaskiqMessage
from taskiq.kicker import AsyncKicker
from taskiq.middlewares.smart_retry_middleware import SmartRetryMiddleware
from taskiq_redis import RedisStreamBroker

from app.platform.logging import Observability
from app.platform.modules import MAX_JOB_TIMEOUT_SECONDS, EventHandler, Job, JobOptions, Registry

QUEUE_NAME = "tripmate:jobs"
# The one Taskiq task every handler job is a message of.
HANDLER_TASK_NAME = "app.platform.jobs:run_handler_job"
SCHEDULER_TICK_SECONDS = 60
# The publisher sweeps the outbox this often, so an event leaves a few seconds after its commit.
PUBLISH_SWEEP_SECONDS = 3.0
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
# Pause before a loop tries again after a pass failed (PostgreSQL or Redis not answering).
RETRY_SECONDS = 2.0
# The Redis work of one publish pass, and one due-work query with its enqueues, end within this
# many seconds, answered or not.
PASS_TIMEOUT_SECONDS = 20.0
# Events one publish pass takes; a full pass is followed by the next at once.
PUBLISH_BATCH = 500
# Reads of the outbox one pass makes at most (a read after a blocked trip was found).
MAX_READS_PER_PASS = 20
# Taskiq jobs that run at once in one worker.
MAX_ASYNC_JOBS = 10
# The consumer group of the stream; a new group reads the stream from its first entry.
GROUP_NAME = "tripmate"
# Defaults of a job or handler (a module may set its own, `Registry.add_job`): it runs at most this
# long, and a timeout is a failure; a failed job is tried this many times in all, waiting 2, 4, 6,
# and 8 s (plus up to 1 s of jitter) between the attempts.
JOB_TIMEOUT_SECONDS = 60
JOB_ATTEMPTS = 5
# The longest wait of a retry (`SmartRetryMiddleware`'s `max_delay_exponent`).
RETRY_DELAY_MAX_SECONDS = 30
# An unacknowledged message idle this long (its worker died) goes to another consumer. A worker
# reads and claims only what it can start (`max_jobs` messages, `xread_count` and
# `unacknowledged_batch_size`), so a message waits for at most one run of the longest job ahead of
# it, then its own run, plus a retry delay: two maximum timeouts and the delay. Three timeouts
# and the delay leave half a timeout of margin.
IDLE_TIMEOUT_MS = (3 * MAX_JOB_TIMEOUT_SECONDS + RETRY_DELAY_MAX_SECONDS) * 1000
assert IDLE_TIMEOUT_MS >= (2 * MAX_JOB_TIMEOUT_SECONDS + RETRY_DELAY_MAX_SECONDS) * 1000
# SIGTERM waits this long for running jobs; the deploy's stop grace period must be longer.
WORKER_STOP_WAIT_SECONDS = 20.0
# Redis: seconds to connect, and to wait for an answer. The wait is longer than the stream
# read's block (2 s), so a silent connection raises (the receiver restarts) instead of hanging.
REDIS_CONNECT_TIMEOUT_SECONDS = 2
REDIS_SOCKET_TIMEOUT_SECONDS = 10
# Entries one Redis call reads when the scheduler lists what waits in the stream.
PAGE = 1000
# The daily cleanup: rows per DELETE, seconds one statement may run or wait for a lock, and the
# whole run.
CLEANUP_BATCH = 5000
CLEANUP_STATEMENT_SECONDS = 30
CLEANUP_TIMEOUT_SECONDS = 300.0
# Acknowledged entries stay in the stream this long, then are trimmed.
STREAM_KEEP_SECONDS = 3600

# Held for one publish pass, so two workers never publish in a different order.
_PUBLISH_LOCK = 872_190_001

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DueJob:
    """What a due-work query asks the scheduler to enqueue: a registered job and its kwargs."""

    job: Job
    kwargs: dict[str, Any]


@dataclass(frozen=True)
class OutboxEvent:
    """An outbox row, as an event handler gets it."""

    id: int
    trip_id: uuid.UUID
    trip_seq: int
    type: str
    payload: dict[str, Any]
    created_at: datetime


@dataclass
class _Wiring:
    """What the handler task needs; the worker sets it at start-up."""

    engine: AsyncEngine
    registry: Registry
    observability: Observability | None


def handler_name(handler: EventHandler) -> str:
    return f"{handler.__module__}.{handler.__qualname__}"


def job_name(job: Job) -> str:
    return f"{job.__module__}:{job.__name__}"


# -- The broker ----------------------------------------------------------------------------


class _BackoffRetryMiddleware(SmartRetryMiddleware):
    """Retries a failed job after a delay. The failed delivery waits and is acknowledged only
    after the retry is on the stream, so a worker that dies meanwhile loses nothing."""

    async def on_send(
        self, kicker: AsyncKicker[Any, Any], message: TaskiqMessage, delay: float
    ) -> None:
        await asyncio.sleep(delay)
        await kicker.kiq(*message.args, **message.kwargs)


def _labels(options: JobOptions | None) -> dict[str, Any]:
    """The Taskiq labels of a job: the module's limits, else the platform default."""
    timeout = options.timeout if options and options.timeout is not None else JOB_TIMEOUT_SECONDS
    retries = options.retries if options and options.retries is not None else JOB_ATTEMPTS - 1
    # `max_retries` counts the attempts, the first one included.
    return {"timeout": timeout, "retry_on_error": retries > 0, "max_retries": retries + 1}


def create_broker(
    redis_url: str,
    *,
    queue_name: str = QUEUE_NAME,
    idle_timeout_ms: int = IDLE_TIMEOUT_MS,
    max_jobs: int = MAX_ASYNC_JOBS,
) -> RedisStreamBroker:
    """The Taskiq broker on a Redis stream. It connects lazily; call `startup()` before kicking.

    A worker reads `max_jobs` messages at a time (as many as it runs at once), so a message it
    holds is never idle for long before its job starts.

    Its connections time out and keep alive, so a Redis that stops answering makes a call raise
    instead of hanging.
    """
    broker = RedisStreamBroker(
        redis_url,
        queue_name=queue_name,
        consumer_group_name=GROUP_NAME,
        consumer_id="0",
        idle_timeout=idle_timeout_ms,
        max_connection_pool_size=max_jobs + 10,
        xread_count=max_jobs,
        unacknowledged_batch_size=max_jobs,
        socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
        socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
        socket_keepalive=True,
        health_check_interval=30,
    )
    broker.add_middlewares(
        _BackoffRetryMiddleware(
            default_retry_count=JOB_ATTEMPTS,
            default_delay=2,
            use_jitter=True,
            use_delay_exponent=True,
            max_delay_exponent=RETRY_DELAY_MAX_SECONDS,
        )
    )
    broker.register_task(_handler_task(broker), task_name=HANDLER_TASK_NAME, **_labels(None))
    return broker


async def ensure_queue_group(broker: AsyncBroker) -> None:
    """Make sure the consumer group exists (a deleted stream takes its group with it)."""
    queue = cast("RedisStreamBroker", broker)
    async with Redis(connection_pool=queue.connection_pool) as connection:
        with contextlib.suppress(ResponseError):  # BUSYGROUP: it exists
            await connection.xgroup_create(queue.queue_name, GROUP_NAME, id="0", mkstream=True)


def _checked_handler_names(registry: Registry) -> None:
    for event_type, handlers in registry.event_handlers.items():
        for handler in handlers:
            try:
                handler_name(handler)
            except AttributeError:
                raise TypeError(
                    f"the event handler of {event_type!r} ({type(handler).__name__}) has no "
                    "module and qualified name: register a function"
                ) from None


def wire_broker(
    broker: AsyncBroker,
    engine: AsyncEngine,
    registry: Registry,
    observability: Observability | None = None,
) -> None:
    """The worker's set-up: the handler task finds its engine and registry here, and every job a
    module registered becomes a task of the broker (named `<module>:<function>`). A handler that
    cannot be named stops the start-up."""
    _checked_handler_names(registry)
    broker.state["tripmate"] = _Wiring(engine, registry, observability)
    for job in registry.jobs:
        _task_for(broker, job, registry, traced=observability)


def _handler_task(broker: AsyncBroker) -> Callable[..., Awaitable[None]]:
    async def run_handler_job(event_id: int, handler: str) -> None:
        wiring = broker.state.get("tripmate")
        if not isinstance(wiring, _Wiring):
            raise RuntimeError("the broker is not wired: this process cannot run handler jobs")
        await run_event_handler(
            wiring.engine,
            wiring.registry,
            event_id=event_id,
            handler=handler,
            observability=wiring.observability,
        )

    return run_handler_job


def _task_for(
    broker: AsyncBroker,
    job: Job,
    registry: Registry,
    *,
    traced: Observability | None = None,
) -> Any:
    """The broker's task for `job`, registered when it is not yet."""
    name = job_name(job)
    found = broker.find_task(name)
    if found is not None:
        return found

    # Always a wrapper: Taskiq renames the function it registers (`<name>__taskiq_original`),
    # and the module's own job must keep its name.
    @functools.wraps(job)
    async def run_job(**kwargs: Any) -> object:
        if traced is None:
            return await job(**kwargs)
        with traced.span(f"job {name}"):
            try:
                return await job(**kwargs)
            except Exception as error:
                traced.capture_exception(error, None)
                raise

    func: Callable[..., Awaitable[object]] = run_job
    return broker.register_task(func, task_name=name, **_labels(registry.job_options.get(job)))


# -- The outbox publisher ------------------------------------------------------------------

# The events of a blocked trip (see `publish_outbox`) are left out in SQL, so they never fill a
# batch: `after` is the last ID the pass has looked at.
_WAITING_EVENTS = text(
    "SELECT id, trip_id, trip_seq, type, payload, created_at FROM outbox_events "
    "WHERE published_at IS NULL AND id > :after AND trip_id <> ALL(CAST(:blocked AS uuid[])) "
    "ORDER BY id LIMIT :limit"
)
_MARK_PUBLISHED = text(
    "UPDATE outbox_events SET published_at = clock_timestamp() "
    "WHERE id = ANY(:ids) AND published_at IS NULL"
)


def _message(event: OutboxEvent) -> str:
    """The `event` message of api-design.md, section 5.1."""
    return json.dumps(
        {
            "type": "event",
            "tripId": str(event.trip_id),
            "seq": event.trip_seq,
            "event": event.type,
            "id": event.payload.get("id"),
            "version": event.payload.get("version"),
            "at": event.created_at.isoformat(),
        }
    )


async def publish_outbox(
    engine: AsyncEngine,
    redis: Redis,
    broker: AsyncBroker,
    registry: Registry,
    *,
    observability: Observability | None = None,
) -> int:
    """One pass of the publisher; returns how many events it published.

    For each waiting event, in `id` order: the jobs of its handlers are enqueued, the message is
    published on `trip:<trip_id>`, and the event is marked once both are done. When Redis stops
    answering (or the Redis work takes more than `PASS_TIMEOUT_SECONDS`), the pass marks what it
    did and raises; the next pass takes the rest. A pass that dies between the send and the mark
    sends that event again (the client uses `seq`), and a handler job enqueued twice is harmless
    because handlers re-check the database.

    An event that cannot be turned into a message or a job name (an error of the code, not of
    Redis) is logged and left unpublished, with the later events of its trip; the other trips go
    on, and every pass tries it again.
    """
    span = observability.span("outbox publish") if observability else _no_span()
    with span:
        return await _publish_pass(engine, redis, broker, registry)


async def _publish_pass(
    engine: AsyncEngine, redis: Redis, broker: AsyncBroker, registry: Registry
) -> int:
    # No `session.begin()` block: the marks of what was done are committed also when Redis fails.
    async with AsyncSession(engine, expire_on_commit=False) as session:
        locked = await session.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _PUBLISH_LOCK}
        )
        if not locked:
            return 0  # another worker is publishing
        done: list[int] = []
        blocked_trips: set[uuid.UUID] = set()
        try:
            # The timeout covers the Redis work only; the mark and the commit below never wait
            # on it, so a slow pass is not rolled back and sent again.
            async with asyncio.timeout(PASS_TIMEOUT_SECONDS):
                task = broker.find_task(HANDLER_TASK_NAME)
                after = 0
                # More than one read when a trip got blocked: the pass goes on past its rows
                # until the batch is full or nothing waits.
                for _ in range(MAX_READS_PER_PASS):
                    limit = PUBLISH_BATCH - len(done)
                    rows = (
                        (
                            await session.execute(
                                _WAITING_EVENTS,
                                {"after": after, "blocked": list(blocked_trips), "limit": limit},
                            )
                        )
                        .mappings()
                        .all()
                    )
                    for row in rows:
                        event = OutboxEvent(**row)
                        after = event.id
                        if event.trip_id in blocked_trips:
                            continue  # keep the order of the trip
                        try:
                            handlers = registry.event_handlers.get(event.type, [])
                            names = [
                                (handler_name(h), _labels(registry.job_options.get(h)))
                                for h in handlers
                            ]
                            message = _message(event)
                        except Exception as error:
                            log.warning(
                                "Event %s (%s) cannot be published (%s); its trip waits",
                                event.id,
                                event.type,
                                type(error).__name__,
                            )
                            blocked_trips.add(event.trip_id)
                            continue
                        for name, options in names:
                            if task is None:
                                raise RuntimeError("the handler task is not registered")
                            await (
                                task.kicker()
                                .with_labels(**options)
                                .kiq(event_id=event.id, handler=name)
                            )
                        await redis.publish(f"trip:{event.trip_id}", message)
                        done.append(event.id)
                    if len(rows) < limit or len(done) >= PUBLISH_BATCH:
                        break
        finally:
            if done:
                await session.execute(_MARK_PUBLISHED, {"ids": done})
            await session.commit()
        return len(done)


# -- Event handlers as jobs ----------------------------------------------------------------

_LOAD_EVENT = text(
    "SELECT id, trip_id, trip_seq, type, payload, created_at FROM outbox_events WHERE id = :id"
)


async def run_event_handler(
    engine: AsyncEngine,
    registry: Registry,
    *,
    event_id: int,
    handler: str,
    observability: Observability | None = None,
) -> None:
    """Run one handler's job: load the event and call `await handler(session, event)` in a
    transaction that commits when the handler returns. Nothing dedupes: a second run calls the
    handler again, and the handler re-checks the database."""
    functions = {handler_name(h): h for hs in registry.event_handlers.values() for h in hs}
    function = functions.get(handler)
    if function is None:
        raise LookupError(f"no event handler named {handler}")
    span = observability.span(f"handler {handler}") if observability else _no_span()
    with span:
        try:
            async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
                row = (await session.execute(_LOAD_EVENT, {"id": event_id})).mappings().first()
                if row is None:
                    log.warning("The event of a handler job no longer exists")
                    return
                await function(session, OutboxEvent(**row))
        except Exception as error:
            if observability is not None:
                observability.capture_exception(error, None)
            raise


# -- The queue -----------------------------------------------------------------------------


@dataclass(frozen=True)
class QueueState:
    """What waits in the stream: delivered but not acknowledged, and not yet delivered."""

    depth: int
    oldest_id: str | None  # the stream ID of the oldest waiting message

    def oldest_age_seconds(self, now: float) -> float:
        if self.oldest_id is None:
            return 0.0
        return max(0.0, now - int(self.oldest_id.split("-")[0]) / 1000)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


async def _entries(
    redis: Redis, queue_name: str, low: str, high: str, count: int | None = None
) -> list[tuple[str, bytes]]:
    """(ID, `data` field) of the stream entries in a range."""
    raw: Any = await redis.xrange(queue_name, low, high, count=count)
    return [(_text(entry_id), fields[b"data"]) for entry_id, fields in raw or []]


async def _group(redis: Redis, queue_name: str) -> dict[str, Any] | None:
    """`XINFO GROUPS` of our group; None when there is no stream or no group."""
    try:
        for group in await redis.xinfo_groups(queue_name):
            if _text(group["name"]) == GROUP_NAME:
                return dict(group)
    except ResponseError:  # no stream yet
        return None
    return None


async def queue_state(redis: Redis, queue_name: str = QUEUE_NAME) -> QueueState:
    """Read the stream with at most four Redis calls, whatever its size: `XINFO GROUPS` (the
    pending count, the last ID delivered, and `lag`, the entries not yet delivered), `XPENDING`'s
    summary (the oldest pending ID), the first entry not yet delivered, and `XLEN` when `lag` is
    unknown (then the depth is the stream's length, an upper bound). Without the group, every
    entry waits."""
    group = await _group(redis, queue_name)
    if group is None:
        length = int(await redis.xlen(queue_name))
        first = await _entries(redis, queue_name, "-", "+", 1) if length else []
        return QueueState(length, first[0][0] if first else None)
    pending = int(group["pending"])
    lag = group.get("lag")
    undelivered = int(lag) if lag is not None else int(await redis.xlen(queue_name))
    oldest: str | None = None
    if pending:
        summary: Any = await redis.xpending(queue_name, GROUP_NAME)
        oldest = _text(summary["min"]) if summary and summary["min"] else None
    if oldest is None and undelivered:
        first = await _entries(redis, queue_name, f"({_text(group['last-delivered-id'])}", "+", 1)
        oldest = first[0][0] if first else None
    return QueueState(pending + undelivered, oldest)


async def requeue_stale(broker: AsyncBroker) -> int:
    """Put the messages whose worker died on the stream again; returns how many.

    A message delivered but not acknowledged for `idle_timeout` (longer than a job's timeout)
    belongs to a worker that died. Taskiq reclaims such messages only while new ones arrive, so
    in a quiet system the worker does this itself: the message is added again and the old
    delivery acknowledged. The job may run twice; jobs re-check the database.
    """
    queue = cast("RedisStreamBroker", broker)
    async with Redis(connection_pool=queue.connection_pool) as connection:
        claimed: Any = await connection.xautoclaim(
            queue.queue_name,
            GROUP_NAME,
            "requeue",
            min_idle_time=queue.idle_timeout,
            start_id="0-0",
            count=100,
        )
        moved = 0
        for entry_id, fields in claimed[1] or []:
            if fields is not None:
                await connection.xadd(queue.queue_name, {b"data": fields[b"data"]})
                moved += 1
            await connection.xack(queue.queue_name, GROUP_NAME, entry_id)
        return moved


async def report_queue_state(redis: Redis, observability: Observability) -> None:
    """Feed `tripmate.queue.depth` and `tripmate.job.age` from the stream."""
    state = await queue_state(redis)
    observability.set_queue_state(state.depth, state.oldest_age_seconds(time.time()))


async def trim_queue(redis: Redis, queue_name: str = QUEUE_NAME) -> None:
    """Drop the acknowledged entries older than `STREAM_KEEP_SECONDS`; waiting ones stay."""
    now_ms = int(time.time() * 1000)
    threshold = now_ms - STREAM_KEEP_SECONDS * 1000
    state = await queue_state(redis, queue_name)
    if state.oldest_id is not None:
        threshold = min(threshold, int(state.oldest_id.split("-")[0]))
    if threshold > 0:
        await redis.xtrim(queue_name, minid=f"{threshold}-0", approximate=True)


# -- The scheduler -------------------------------------------------------------------------


def _item_key(task_name: str, kwargs: dict[str, Any]) -> tuple[str, str]:
    return task_name, json.dumps(kwargs, sort_keys=True, default=str)


async def _waiting_items(broker: AsyncBroker) -> set[tuple[str, str]]:
    """The (task name, kwargs) of every message waiting in the stream: delivered and not
    acknowledged (`XPENDING`, paged), and not yet delivered (`XRANGE` after the last delivered
    ID, paged). Correct for any backlog; it costs a few Redis calls per `PAGE` messages, once a
    tick, and holds one small key per waiting message in memory."""
    queue = cast("RedisStreamBroker", broker)
    items: set[tuple[str, str]] = set()

    def add(data: bytes) -> None:
        message = json.loads(data)
        items.add(_item_key(message["task_name"], message["kwargs"]))

    async with Redis(connection_pool=queue.connection_pool) as connection:
        group = await _group(connection, queue.queue_name)
        last_delivered = "0-0"
        if group is not None:
            last_delivered = _text(group["last-delivered-id"])
            cursor = "-"
            while int(group["pending"]):
                page: Any = await connection.xpending_range(
                    queue.queue_name, GROUP_NAME, min=cursor, max="+", count=PAGE
                )
                if not page:
                    break
                pipe = connection.pipeline(transaction=False)
                for entry in page:
                    entry_id = _text(entry["message_id"])
                    pipe.xrange(queue.queue_name, entry_id, entry_id)
                for found in await pipe.execute():
                    for _id, fields in found:
                        add(fields[b"data"])
                if len(page) < PAGE:
                    break
                cursor = f"({_text(page[-1]['message_id'])}"
        cursor = f"({last_delivered}"
        while True:
            entries = await _entries(connection, queue.queue_name, cursor, "+", PAGE)
            for _id, data in entries:
                add(data)
            if len(entries) < PAGE:
                break
            cursor = f"({entries[-1][0]}"
    return items


async def scheduler_tick(
    engine: AsyncEngine,
    broker: AsyncBroker,
    registry: Registry,
    *,
    observability: Observability | None = None,
) -> int:
    """One tick: run each due-work query and enqueue one message per `DueJob`; returns how many.

    An item already waiting in the queue (same job and kwargs, not yet finished) is not enqueued
    again, so a stopped worker does not pile up a copy per tick. Each query has its own timeout; a
    query that fails is logged by its name and skipped, and the others still run."""
    span = observability.span("scheduler tick") if observability else _no_span()
    enqueued = 0
    with span:
        waiting = await _waiting_items(broker)
        for query in registry.due_work:
            try:
                async with asyncio.timeout(PASS_TIMEOUT_SECONDS):
                    async with AsyncSession(engine) as session:
                        due = cast("list[DueJob]", await query(session))
                    for item in due:
                        key = _item_key(job_name(item.job), item.kwargs)
                        if key in waiting:
                            continue
                        await _task_for(broker, item.job, registry).kiq(**item.kwargs)
                        waiting.add(key)
                        enqueued += 1
            except Exception as error:
                name = getattr(query, "__qualname__", type(query).__name__)
                log.warning(
                    "Due-work query %s failed (%s); the tick goes on", name, type(error).__name__
                )
    return enqueued


# -- Cleanup -------------------------------------------------------------------------------

_CLEANUP_STATEMENTS = (
    "DELETE FROM idempotency_keys WHERE id IN ("
    "SELECT id FROM idempotency_keys WHERE created_at < now() - interval '24 hours' "
    "ORDER BY id LIMIT :limit)",
    "DELETE FROM outbox_events WHERE id IN ("
    "SELECT id FROM outbox_events WHERE published_at IS NOT NULL "
    "AND created_at < now() - interval '7 days' ORDER BY id LIMIT :limit)",
)


async def cleanup(engine: AsyncEngine, *, observability: Observability | None = None) -> None:
    """The daily cleanup once (data-model.md, sections 6.2 and 6.3), in batches of
    `CLEANUP_BATCH` rows, each in its own short transaction; a statement waits at most
    `CLEANUP_STATEMENT_SECONDS` for a lock or to run, and the whole run ends within
    `CLEANUP_TIMEOUT_SECONDS`."""
    span = observability.span("cleanup") if observability else _no_span()
    with span:
        async with asyncio.timeout(CLEANUP_TIMEOUT_SECONDS):
            for statement in _CLEANUP_STATEMENTS:
                while True:
                    async with engine.begin() as connection:
                        for setting in ("lock_timeout", "statement_timeout"):
                            await connection.execute(
                                text(f"SET LOCAL {setting} = '{CLEANUP_STATEMENT_SECONDS}s'")
                            )
                        result = await connection.execute(text(statement), {"limit": CLEANUP_BATCH})
                    if result.rowcount < CLEANUP_BATCH:
                        break


# -- The loops the processes run -----------------------------------------------------------


def _no_span() -> Any:
    return contextlib.nullcontext()


async def _repeat(
    stop: asyncio.Event, every: float, what: str, work: Callable[[], Awaitable[object]]
) -> None:
    """Run `work` now and then every `every` seconds until `stop`; a failure never ends it."""
    while not stop.is_set():
        delay = every
        try:
            await work()
        except Exception as error:
            # The type only: a database or Redis error can quote an address.
            log.warning("%s failed (%s); trying again", what, type(error).__name__)
            delay = min(every, RETRY_SECONDS)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=delay)


async def _report(redis: Redis, observability: Observability | None) -> None:
    """Feed the queue gauges; with Redis not answering they read nothing (a gap), not the last
    values."""
    if observability is None:
        return
    try:
        await report_queue_state(redis, observability)
    except Exception:
        observability.clear_queue_state()


async def sweep_loop(
    stop: asyncio.Event,
    engine: AsyncEngine,
    redis: Redis,
    broker: AsyncBroker,
    registry: Registry,
    observability: Observability | None = None,
) -> None:
    """The publisher: a pass every `PUBLISH_SWEEP_SECONDS` (which is also how soon an event leaves
    after its commit), and the next pass at once after a full one."""

    async def work() -> None:
        with contextlib.suppress(Exception):  # Redis not answering: the pass below says so
            await requeue_stale(broker)
        try:
            while (
                await publish_outbox(engine, redis, broker, registry, observability=observability)
                >= PUBLISH_BATCH
            ):
                pass
        finally:
            await _report(redis, observability)

    await _repeat(stop, PUBLISH_SWEEP_SECONDS, "Outbox publishing", work)


async def cleanup_loop(
    stop: asyncio.Event,
    engine: AsyncEngine,
    redis: Redis,
    observability: Observability | None = None,
) -> None:
    async def work() -> None:
        await cleanup(engine, observability=observability)
        await trim_queue(redis)

    await _repeat(stop, CLEANUP_INTERVAL_SECONDS, "Cleanup", work)


async def tick_loop(
    stop: asyncio.Event,
    engine: AsyncEngine,
    redis: Redis,
    broker: AsyncBroker,
    registry: Registry,
    observability: Observability | None = None,
) -> None:
    """The scheduler: a tick every `SCHEDULER_TICK_SECONDS`. It also feeds the queue gauges, so
    they read the queue when every worker is down."""

    async def work() -> None:
        try:
            await scheduler_tick(engine, broker, registry, observability=observability)
        finally:
            await _report(redis, observability)

    await _repeat(stop, SCHEDULER_TICK_SECONDS, "Scheduler tick", work)
