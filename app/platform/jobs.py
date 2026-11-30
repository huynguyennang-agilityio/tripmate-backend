"""Background work on Taskiq with Redis (EPIC-11 spec, section 2.5).

- The broker (`create_broker`): a Taskiq `ListQueueBroker` on the Redis list `QUEUE_NAME`.
- The outbox publisher (`publish_outbox`): one pass sends the events not published yet, in `id`
  order, to the trip's channel `trip:<trip_id>`, enqueues one job per registered handler, and
  sets `published_at`.
- Event handlers as jobs (`run_event_handler`): the platform loads the event and calls the
  handler in a transaction of its own. It keeps no record of handled jobs: each handler is
  idempotent itself and re-checks the database (architecture.md, section 10).
- The scheduler (`scheduler_tick`): runs each registered due-work query and enqueues what is due.
  It keeps no state: a tick in a new process finds the same work.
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
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from taskiq import AsyncBroker
from taskiq_redis import ListQueueBroker

from app.platform.logging import Observability
from app.platform.modules import EventHandler, Job, Registry

QUEUE_NAME = "tripmate:jobs"
# The one Taskiq task every handler job is a message of.
HANDLER_TASK_NAME = "app.platform.jobs:run_handler_job"
SCHEDULER_TICK_SECONDS = 60
# The publisher sweeps the outbox this often, so an event leaves a few seconds after its commit.
PUBLISH_SWEEP_SECONDS = 3.0
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
# Pause before a loop tries again after a pass failed (PostgreSQL or Redis not answering).
RETRY_SECONDS = 2.0
# One pass of the publisher or the scheduler ends within this many seconds, answered or not.
PASS_TIMEOUT_SECONDS = 20.0
# Events one publish pass takes; the next sweep takes the rest.
PUBLISH_BATCH = 500
# Taskiq jobs that run at once in one worker.
MAX_ASYNC_JOBS = 10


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


def create_broker(redis_url: str) -> ListQueueBroker:
    """The Taskiq broker on Redis. It connects lazily; call `startup()` before kicking."""
    broker = ListQueueBroker(redis_url, queue_name=QUEUE_NAME)
    broker.register_task(_handler_task(broker), task_name=HANDLER_TASK_NAME)
    return broker


def wire_broker(
    broker: AsyncBroker,
    engine: AsyncEngine,
    registry: Registry,
    observability: Observability | None = None,
) -> None:
    """The worker's set-up: the handler task finds its engine and registry here, and every job a
    module registered becomes a task of the broker (named `<module>:<function>`)."""
    broker.state["tripmate"] = _Wiring(engine, registry, observability)
    for job in registry.jobs:
        _task_for(broker, job, traced=observability)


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


def _task_for(broker: AsyncBroker, job: Job, *, traced: Observability | None = None) -> Any:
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
    return broker.register_task(func, task_name=name)


async def _enqueue(broker: AsyncBroker, task: Any, **kwargs: Any) -> None:
    # `enqueued_at` lets the worker report the age of the oldest waiting job.
    await task.kicker().with_labels(enqueued_at=time.time()).kiq(**kwargs)


# -- The outbox publisher ------------------------------------------------------------------

_WAITING_EVENTS = text(
    "SELECT id, trip_id, trip_seq, type, payload, created_at FROM outbox_events "
    "WHERE published_at IS NULL ORDER BY id LIMIT :limit"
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
    answering, the pass marks what it did and raises; the next pass takes the rest. A pass that
    dies between the send and the mark sends that event again (the client uses `seq`), and a
    handler job enqueued twice is harmless because handlers re-check the database.
    """
    span = observability.span("outbox publish") if observability else _no_span()
    with span:
        async with asyncio.timeout(PASS_TIMEOUT_SECONDS):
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
        rows = (await session.execute(_WAITING_EVENTS, {"limit": PUBLISH_BATCH})).mappings().all()
        done: list[int] = []
        try:
            task = broker.find_task(HANDLER_TASK_NAME)
            for row in rows:
                event = OutboxEvent(**row)
                for handler in registry.event_handlers.get(event.type, []):
                    if task is None:
                        raise RuntimeError("the handler task is not registered")
                    await _enqueue(broker, task, event_id=event.id, handler=handler_name(handler))
                await redis.publish(f"trip:{event.trip_id}", _message(event))
                done.append(event.id)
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


# -- The scheduler -------------------------------------------------------------------------


async def scheduler_tick(
    engine: AsyncEngine,
    broker: AsyncBroker,
    registry: Registry,
    *,
    observability: Observability | None = None,
) -> int:
    """One tick: run each due-work query and enqueue one message per `DueJob`; returns how many.

    A query that fails is logged and skipped; the next tick asks again."""
    span = observability.span("scheduler tick") if observability else _no_span()
    enqueued = 0
    with span:
        async with asyncio.timeout(PASS_TIMEOUT_SECONDS):
            for query in registry.due_work:
                async with AsyncSession(engine) as session:
                    due: list[DueJob] = cast("list[DueJob]", await query(session))
                for item in due:
                    await _enqueue(broker, _task_for(broker, item.job), **item.kwargs)
                    enqueued += 1
    return enqueued


# -- Cleanup -------------------------------------------------------------------------------


async def cleanup(engine: AsyncEngine, *, observability: Observability | None = None) -> None:
    """The daily cleanup once (data-model.md, sections 6.2 and 6.3)."""
    span = observability.span("cleanup") if observability else _no_span()
    with span:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM idempotency_keys WHERE created_at < now() - interval '24 hours'")
            )
            await connection.execute(
                text(
                    "DELETE FROM outbox_events WHERE published_at IS NOT NULL "
                    "AND created_at < now() - interval '7 days'"
                )
            )


# -- Queue gauges --------------------------------------------------------------------------


async def report_queue_state(redis: Redis, observability: Observability) -> None:
    """Feed `tripmate.queue.depth` and `tripmate.job.age` from the Taskiq list."""
    depth = int(await redis.llen(QUEUE_NAME))
    age = 0.0
    if depth:
        oldest = await redis.lindex(QUEUE_NAME, -1)  # LPUSH puts the oldest last
        if oldest is not None:
            try:
                labels = json.loads(oldest).get("labels", {})
                age = max(0.0, time.time() - float(labels["enqueued_at"]))
            except (ValueError, KeyError, TypeError, AttributeError):
                age = 0.0
    observability.set_queue_state(depth, age)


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


async def sweep_loop(
    stop: asyncio.Event,
    engine: AsyncEngine,
    redis: Redis,
    broker: AsyncBroker,
    registry: Registry,
    observability: Observability | None = None,
) -> None:
    """The publisher: a pass every `PUBLISH_SWEEP_SECONDS`, which is also the delay after a commit."""

    async def work() -> None:
        try:
            await publish_outbox(engine, redis, broker, registry, observability=observability)
        finally:
            if observability is not None:
                # No reading this time when Redis does not answer.
                with contextlib.suppress(Exception):
                    await report_queue_state(redis, observability)

    await _repeat(stop, PUBLISH_SWEEP_SECONDS, "Outbox publishing", work)


async def cleanup_loop(
    stop: asyncio.Event, engine: AsyncEngine, observability: Observability | None = None
) -> None:
    await _repeat(
        stop,
        CLEANUP_INTERVAL_SECONDS,
        "Cleanup",
        lambda: cleanup(engine, observability=observability),
    )


async def tick_loop(
    stop: asyncio.Event,
    engine: AsyncEngine,
    broker: AsyncBroker,
    registry: Registry,
    observability: Observability | None = None,
) -> None:
    await _repeat(
        stop,
        SCHEDULER_TICK_SECONDS,
        "Scheduler tick",
        lambda: scheduler_tick(engine, broker, registry, observability=observability),
    )
