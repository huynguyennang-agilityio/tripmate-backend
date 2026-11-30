"""F9 Worker, scheduler, and cleanup: cases F9-9 and F9-10, the daily cleanup.

EPIC-11 spec, section 2.5; data-model.md, sections 6.2 and 6.3. Cleanup deletes idempotency
keys after 24 hours and published outbox rows after 7 days; the age is `created_at`. The tests
write the rows through a connection of their own and run one cleanup with `cleanup(engine)`
(tests/INTERFACE.md, section "F9: Worker, scheduler, and cleanup").
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from tests.integration.platform.f9_support import (
    engine_fixture,  # noqa: F401 (the fixture `engine`)
    execute,
    fetch,
    migrate,
    step,
)


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


async def _cleanup(engine) -> None:
    # Imported here, so each test fails on its own while the code does not exist yet.
    from app.platform.jobs import cleanup

    await step(cleanup(engine))


async def _add_key(engine, age: timedelta) -> uuid.UUID:
    """A completed idempotency key (data-model.md, section 6.3) first used `age` ago."""
    key = uuid.uuid4()
    await execute(
        engine,
        "INSERT INTO idempotency_keys (key, device_id, method, path, request_hash, status, "
        "response_body, created_at, completed_at) VALUES (:key, :device, 'POST', "
        "'/v1/records', 'hash', 201, CAST('{}' AS bytea), now() - CAST(:age AS interval), "
        "now() - CAST(:age AS interval))",
        {"key": key, "device": uuid.uuid4(), "age": age},
    )
    return key


async def _add_event(engine, *, age: timedelta, published: bool) -> uuid.UUID:
    """An outbox row (data-model.md, section 6.2) added `age` ago, published then or never."""
    trip_id = uuid.uuid4()
    await execute(
        engine,
        "INSERT INTO outbox_events (trip_id, trip_seq, type, payload, created_at, published_at) "
        "VALUES (:trip_id, 1, 'expense.changed', CAST('{}' AS jsonb), "
        "now() - CAST(:age AS interval), "
        "CASE WHEN CAST(:published AS boolean) THEN now() - CAST(:age AS interval) END)",
        {"trip_id": trip_id, "age": age, "published": published},
    )
    return trip_id


# --- F9-9 ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_9_cleanup_deletes_the_idempotency_key_of_25_hours_and_keeps_the_one_of_23(
    engine,
) -> None:
    old = await _add_key(engine, timedelta(hours=25))
    recent = await _add_key(engine, timedelta(hours=23))
    assert len(await fetch(engine, "SELECT key FROM idempotency_keys")) == 2

    await _cleanup(engine)

    rows = await fetch(engine, "SELECT key FROM idempotency_keys")
    assert [row[0] for row in rows] == [recent]
    assert old not in [row[0] for row in rows]


# --- F9-10 --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_F9_10_cleanup_deletes_the_published_outbox_row_of_8_days_and_keeps_the_unpublished(
    engine,
) -> None:
    published = await _add_event(engine, age=timedelta(days=8), published=True)
    unpublished = await _add_event(engine, age=timedelta(days=8), published=False)
    assert len(await fetch(engine, "SELECT id FROM outbox_events")) == 2

    await _cleanup(engine)

    rows = await fetch(engine, "SELECT trip_id, published_at FROM outbox_events")
    assert [(row[0], row[1]) for row in rows] == [(unpublished, None)]
    assert published not in [row[0] for row in rows]
