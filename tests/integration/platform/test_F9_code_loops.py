"""The code agent's own F9 tests: the stream queue, retries, redelivery, the loops, and the
review round 1 findings (R1-1 to R1-11)."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from taskiq.receiver import Receiver

from app.platform import jobs
from app.platform.modules import Registry
from tests.integration.platform.f9_support import (
    EVENT_TYPE,
    add_and_commit,
    broker_fixture,  # noqa: F401 (the fixture `broker`)
    engine_fixture,  # noqa: F401 (the fixture `engine`)
    enqueued,
    execute,
    fetch,
    migrate,
    outbox_rows,
    queue_fixture,  # noqa: F401 (the fixture `queue`)
    redis_fixture,  # noqa: F401 (the fixture `redis`)
    step,
)
from tests.support import real_redis_url


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


class _Observed:
    """Stands for `Observability`: records the gauges."""

    def __init__(self) -> None:
        self.state: tuple[int, float] | None = None
        self.cleared = False

    def set_queue_state(self, depth: int, age: float) -> None:
        self.state = (depth, age)
        self.cleared = False

    def clear_queue_state(self) -> None:
        self.state = None
        self.cleared = True

    def span(self, name: str) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()

    def capture_exception(self, error: BaseException, request_id: str | None) -> None:
        return None


async def noop_handler(session: object, event: object) -> None:
    return None


async def noop_job(item: str) -> None:
    return None


async def _due_one(session: object) -> list[Any]:
    return [jobs.DueJob(job=noop_job, kwargs={"item": "x"})]


async def _due_fails(session: object) -> list[Any]:
    raise RuntimeError("a bug in a module")


# --- The queue gauges (R1-1, R1-6, R1-7) ------------------------------------------------


@pytest.mark.asyncio
async def test_F9_queue_state_reports_depth_and_age_of_oldest_job(
    engine, redis, broker, queue
) -> None:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, noop_handler)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    await add_and_commit(engine, uuid.uuid4(), {"id": "y", "version": 1})
    await step(jobs.publish_outbox(engine, redis, broker, registry))
    seen = _Observed()
    await step(jobs.report_queue_state(redis, seen))  # type: ignore[arg-type]
    assert seen.state is not None
    depth, age = seen.state
    assert depth == 2
    assert 0 <= age < 30


@pytest.mark.asyncio
async def test_F9_R1_7_gauges_are_cleared_when_redis_does_not_answer() -> None:
    class DeadRedis:
        async def xinfo_groups(self, *args: Any) -> Any:
            raise ConnectionError("down")

    seen = _Observed()
    seen.set_queue_state(1, 1.2)
    await jobs._report(DeadRedis(), seen)  # type: ignore[arg-type]
    assert seen.cleared and seen.state is None


@pytest.mark.asyncio
async def test_F9_R1_6_scheduler_loop_reports_the_queue_with_no_worker(
    engine, redis, broker, queue
) -> None:
    registry = Registry()
    registry.add_job(noop_job)
    registry.add_due_work(_due_one)
    seen = _Observed()
    stop = asyncio.Event()
    task = asyncio.create_task(jobs.tick_loop(stop, engine, redis, broker, registry, seen))  # type: ignore[arg-type]
    for _ in range(100):
        if seen.state is not None:
            break
        await asyncio.sleep(0.1)
    stop.set()
    await step(task)
    assert seen.state is not None and seen.state[0] == 1


# --- Redelivery and retry (R1-1) ---------------------------------------------------------

calls: list[int] = []
started = asyncio.Event()


async def dies_then_works(session: object, event: Any) -> None:
    calls.append(event.id)
    if len(calls) == 1:
        started.set()
        await asyncio.sleep(3600)  # the worker is killed here


async def fails_once(session: object, event: Any) -> None:
    calls.append(event.id)
    if len(calls) == 1:
        raise RuntimeError("PostgreSQL hiccup")


@pytest.fixture(name="own_queue")
async def own_queue_fixture() -> AsyncIterator[str]:
    name = f"f9test:{uuid.uuid4().hex}"
    calls.clear()
    started.clear()
    yield name
    client = Redis.from_url(real_redis_url())
    await client.delete(name)
    await client.aclose()


async def _worker(engine: Any, registry: Registry, queue_name: str) -> tuple[Any, Any]:
    made = jobs.create_broker(real_redis_url(), queue_name=queue_name, idle_timeout_ms=300)
    await made.startup()
    jobs.wire_broker(made, engine, registry)
    return made, Receiver(made, max_async_tasks=2, run_startup=False)


@pytest.mark.asyncio
async def test_F9_R1_1_job_of_a_dead_worker_runs_after_the_restart(
    engine, redis, own_queue
) -> None:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, dies_then_works)
    first, receiver_one = await _worker(engine, registry, own_queue)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    await step(jobs.publish_outbox(engine, redis, first, registry))
    stop_one = asyncio.Event()
    listening = asyncio.create_task(receiver_one.listen(stop_one))
    await asyncio.wait_for(started.wait(), 20)
    listening.cancel()  # the worker dies: no acknowledgement
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await listening
    await asyncio.sleep(0.5)  # idle longer than the idle timeout
    second, receiver_two = await _worker(engine, registry, own_queue)
    assert await step(jobs.requeue_stale(second)) == 1
    stop_two = asyncio.Event()
    listening = asyncio.create_task(receiver_two.listen(stop_two))
    for _ in range(200):
        if len(calls) >= 2:
            break
        await asyncio.sleep(0.1)
    stop_two.set()
    await step(listening)
    assert len(calls) == 2 and calls[0] == calls[1]
    await first.shutdown()
    await second.shutdown()


@pytest.mark.asyncio
async def test_F9_R1_1_failed_handler_job_is_retried_with_backoff(engine, redis, own_queue) -> None:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, fails_once)
    made, receiver = await _worker(engine, registry, own_queue)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    await step(jobs.publish_outbox(engine, redis, made, registry))
    stop = asyncio.Event()
    listening = asyncio.create_task(receiver.listen(stop))
    for _ in range(300):
        if len(calls) >= 2:
            break
        await asyncio.sleep(0.1)
    # Both deliveries are acknowledged once the retry has run.
    for _ in range(100):
        if (await jobs.queue_state(redis, own_queue)).depth == 0:
            break
        await asyncio.sleep(0.1)
    stop.set()
    await step(listening)
    assert len(calls) == 2
    assert (await jobs.queue_state(redis, own_queue)).depth == 0
    await made.shutdown()


# --- R1-3: a Redis that accepts and never answers ----------------------------------------


@pytest.mark.asyncio
async def test_F9_R1_3_broker_call_raises_when_redis_never_answers() -> None:
    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(3600)

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    made = jobs.create_broker(f"redis://127.0.0.1:{port}/0")
    started_at = time.monotonic()
    try:
        with pytest.raises(Exception):  # noqa: B017 (a timeout of the Redis client)
            await asyncio.wait_for(made.startup(), 40)
        assert time.monotonic() - started_at < 30
    finally:
        server.close()
        await made.shutdown()


# --- R1-4, R1-5: the scheduler ------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_R1_4_failing_due_work_query_does_not_stop_the_others(
    engine, broker, queue
) -> None:
    registry = Registry()
    registry.add_job(noop_job)
    registry.add_due_work(_due_fails)
    registry.add_due_work(_due_one)
    assert await step(jobs.scheduler_tick(engine, broker, registry)) == 1
    assert len(await enqueued(queue)) == 1


@pytest.mark.asyncio
async def test_F9_R1_5_due_item_waiting_in_the_queue_is_not_enqueued_again(
    engine, broker, queue
) -> None:
    registry = Registry()
    registry.add_job(noop_job)
    registry.add_due_work(_due_one)
    counts = [await step(jobs.scheduler_tick(engine, broker, registry)) for _ in range(3)]
    assert counts == [1, 0, 0]
    assert len(await enqueued(queue)) == 1


# --- R1-8, R1-9, R1-10: the publisher -----------------------------------------------------


async def real_handler(session: object, event: object) -> None:
    return None


@pytest.mark.asyncio
async def test_F9_R1_8_poison_event_does_not_stop_the_events_after_it(
    engine, redis, broker, queue
) -> None:
    registry = Registry()
    # A partial has no `__qualname__`: no job can be named for it.
    registry.add_event_handler("poison.changed", functools.partial(real_handler))
    await add_and_commit(engine, uuid.uuid4(), {"id": "a", "version": 1})
    await add_and_commit(engine, uuid.uuid4(), {"id": "b", "version": 1}, type="poison.changed")
    await add_and_commit(engine, uuid.uuid4(), {"id": "c", "version": 1})
    assert await step(jobs.publish_outbox(engine, redis, broker, registry)) == 2
    published = [row["published_at"] is not None for row in await outbox_rows(engine)]
    assert published == [True, False, True]


def test_F9_R1_8_handler_without_a_name_stops_the_worker_start_up() -> None:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, functools.partial(real_handler))
    broker = jobs.create_broker(real_redis_url())
    with pytest.raises(TypeError, match=EVENT_TYPE):
        jobs.wire_broker(broker, None, registry)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_F9_R1_10_full_pass_is_followed_by_the_next_at_once(
    engine, redis, broker, queue, monkeypatch
) -> None:
    monkeypatch.setattr(jobs, "PUBLISH_BATCH", 2)
    registry = Registry()
    for n in range(5):
        await add_and_commit(engine, uuid.uuid4(), {"id": str(n), "version": 1})
    stop = asyncio.Event()
    task = asyncio.create_task(jobs.sweep_loop(stop, engine, redis, broker, registry))
    # Far less than two sweeps of PUBLISH_SWEEP_SECONDS: the passes follow at once.
    for _ in range(20):
        if all(row["published_at"] for row in await outbox_rows(engine)):
            break
        await asyncio.sleep(0.1)
    stop.set()
    await step(task)
    assert all(row["published_at"] for row in await outbox_rows(engine))


@pytest.mark.asyncio
async def test_F9_sweep_loop_publishes_and_stops_when_told(engine, redis, broker, queue) -> None:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, noop_handler)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    stop = asyncio.Event()
    task = asyncio.create_task(jobs.sweep_loop(stop, engine, redis, broker, registry))
    for _ in range(50):
        if all(row["published_at"] for row in await outbox_rows(engine)):
            break
        await asyncio.sleep(0.1)
    stop.set()
    await step(task)
    assert all(row["published_at"] for row in await outbox_rows(engine))
    assert len(await enqueued(queue)) == 1


# --- R1-11: cleanup in batches -------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_R1_11_cleanup_deletes_in_batches(engine, monkeypatch) -> None:
    monkeypatch.setattr(jobs, "CLEANUP_BATCH", 2)
    for n in range(5):
        await add_and_commit(engine, uuid.uuid4(), {"id": str(n), "version": 1})
    await execute(
        engine,
        "UPDATE outbox_events SET created_at = now() - interval '8 days', published_at = now()",
    )
    await step(jobs.cleanup(engine))
    assert await fetch(engine, text("SELECT 1 FROM outbox_events").text) == []


# --- Review round 2 (R2-1 to R2-4) --------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_R2_1_blocked_trip_does_not_fill_the_batch(
    engine, redis, broker, queue, monkeypatch
) -> None:
    monkeypatch.setattr(jobs, "PUBLISH_BATCH", 2)
    registry = Registry()
    registry.add_event_handler("poison.changed", functools.partial(real_handler))
    poison_trip, other_trip = uuid.uuid4(), uuid.uuid4()
    await add_and_commit(engine, poison_trip, {"id": "p1", "version": 1}, type="poison.changed")
    await add_and_commit(engine, poison_trip, {"id": "p2", "version": 1})
    await add_and_commit(engine, poison_trip, {"id": "p3", "version": 1})
    await add_and_commit(engine, other_trip, {"id": "o1", "version": 1})
    await step(jobs.publish_outbox(engine, redis, broker, registry))
    published = {
        row["trip_id"]: row["published_at"] is not None for row in await outbox_rows(engine)
    }
    assert published[other_trip] is True
    assert published[poison_trip] is False


slow_calls: list[tuple[int, float]] = []


async def slow_handler(session: object, event: Any) -> None:
    slow_calls.append((event.id, time.monotonic()))
    await asyncio.sleep(2.5)


@pytest.mark.asyncio
async def test_F9_R2_2_no_job_runs_twice_while_its_worker_is_alive(
    engine, redis, own_queue
) -> None:
    slow_calls.clear()
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, slow_handler)
    made = jobs.create_broker(
        real_redis_url(), queue_name=own_queue, idle_timeout_ms=4000, max_jobs=2
    )
    await made.startup()
    jobs.wire_broker(made, engine, registry)
    for n in range(6):
        await add_and_commit(engine, uuid.uuid4(), {"id": str(n), "version": 1})
    await step(jobs.publish_outbox(engine, redis, made, registry))
    stop = asyncio.Event()
    listening = asyncio.create_task(
        Receiver(made, max_async_tasks=2, run_startup=False).listen(stop)
    )

    async def requeue_often() -> None:
        while not stop.is_set():
            await jobs.requeue_stale(made)
            await asyncio.sleep(0.5)

    requeuing = asyncio.create_task(requeue_often())
    for _ in range(400):
        if len(slow_calls) >= 6:
            break
        await asyncio.sleep(0.1)
    await asyncio.sleep(6)  # a copy taken over would run in this time
    stop.set()
    await step(requeuing)
    await step(listening)
    ids = [event_id for event_id, _at in slow_calls]
    assert len(ids) == 6 and len(set(ids)) == 6
    await made.shutdown()


job_runs: list[str] = []


async def failing_job(item: str) -> None:
    job_runs.append(item)
    raise RuntimeError("fails")


async def slow_job(item: str) -> None:
    job_runs.append(item)
    await asyncio.sleep(5)
    job_runs.append("finished")


async def _run_due_jobs(engine: Any, redis: Redis, queue_name: str, registry: Registry) -> None:
    made = jobs.create_broker(real_redis_url(), queue_name=queue_name)
    await made.startup()
    jobs.wire_broker(made, engine, registry)
    await step(jobs.scheduler_tick(engine, made, registry))
    stop = asyncio.Event()
    listening = asyncio.create_task(
        Receiver(made, max_async_tasks=2, run_startup=False).listen(stop)
    )
    await asyncio.sleep(8)  # a retry (2 s later) would have run by now
    stop.set()
    await step(listening)
    await made.shutdown()


@pytest.mark.asyncio
async def test_F9_R2_3_job_with_retries_zero_is_not_run_again(engine, redis, own_queue) -> None:
    job_runs.clear()
    registry = Registry()
    registry.add_job(failing_job, retries=0)

    async def due(session: object) -> list[Any]:
        return [jobs.DueJob(job=failing_job, kwargs={"item": "a"})]

    registry.add_due_work(due)
    await _run_due_jobs(engine, redis, own_queue, registry)
    assert job_runs == ["a"]


@pytest.mark.asyncio
async def test_F9_R2_3_job_is_cancelled_after_its_own_timeout(engine, redis, own_queue) -> None:
    job_runs.clear()
    registry = Registry()
    registry.add_job(slow_job, timeout=1, retries=0)

    async def due(session: object) -> list[Any]:
        return [jobs.DueJob(job=slow_job, kwargs={"item": "a"})]

    registry.add_due_work(due)
    await _run_due_jobs(engine, redis, own_queue, registry)
    assert job_runs == ["a"]  # started once, never finished, never run again


@pytest.mark.asyncio
async def test_F9_R2_3_job_without_options_keeps_the_default_retry(
    engine, redis, own_queue
) -> None:
    job_runs.clear()
    registry = Registry()
    registry.add_job(failing_job)

    async def due(session: object) -> list[Any]:
        return [jobs.DueJob(job=failing_job, kwargs={"item": "a"})]

    registry.add_due_work(due)
    await _run_due_jobs(engine, redis, own_queue, registry)
    assert len(job_runs) >= 2


def test_F9_R2_3_options_are_checked_when_a_module_registers() -> None:
    registry = Registry()
    with pytest.raises(ValueError, match="timeout"):
        registry.add_job(noop_job, timeout=0)
    with pytest.raises(ValueError, match="retries"):
        registry.add_event_handler(EVENT_TYPE, noop_handler, retries=-1)
    registry.add_event_handler(EVENT_TYPE, noop_handler, timeout=240, retries=0)
    assert registry.job_options[noop_handler].timeout == 240


@pytest.mark.asyncio
async def test_F9_R2_3_handler_options_reach_its_message(engine, redis, broker, queue) -> None:
    registry = Registry()
    registry.add_event_handler(EVENT_TYPE, noop_handler, timeout=240, retries=0)
    await add_and_commit(engine, uuid.uuid4(), {"id": "x", "version": 1})
    await step(jobs.publish_outbox(engine, redis, broker, registry))
    [message] = await enqueued(queue)
    message.parse_labels()  # the worker does this before it reads a label
    assert message.labels["timeout"] == 240
    assert message.labels["max_retries"] == 1
    assert not message.labels["retry_on_error"]


@pytest.mark.asyncio
async def test_F9_R2_4_depth_and_waiting_items_are_right_above_a_thousand_messages(
    engine, redis, broker, own_queue
) -> None:
    made = jobs.create_broker(real_redis_url(), queue_name=own_queue)
    await made.startup()
    client = Redis.from_url(real_redis_url())
    pipe = client.pipeline(transaction=False)
    for n in range(1500):
        message = {
            "task_id": str(n),
            "task_name": "m:job",
            "labels": {},
            "args": [],
            "kwargs": {"item": n},
        }
        pipe.xadd(own_queue, {b"data": json.dumps(message).encode()})
    await pipe.execute()
    await client.aclose()
    state = await step(jobs.queue_state(redis, own_queue))
    assert state.depth == 1500
    assert state.oldest_id is not None
    assert len(await step(jobs._waiting_items(made))) == 1500
    await made.shutdown()


def test_F9_R2b_1_a_worker_reads_and_claims_no_more_than_it_runs() -> None:
    from app.platform.modules import MAX_JOB_TIMEOUT_SECONDS

    made = jobs.create_broker(real_redis_url(), max_jobs=3)
    assert made.count == 3
    assert made.unacknowledged_batch_size == 3
    default = jobs.create_broker(real_redis_url())
    assert default.count == default.unacknowledged_batch_size == jobs.MAX_ASYNC_JOBS
    # One run of the longest job ahead, the message's own run, and a retry delay.
    longest = 2 * MAX_JOB_TIMEOUT_SECONDS + jobs.RETRY_DELAY_MAX_SECONDS
    assert default.idle_timeout >= longest * 1000
