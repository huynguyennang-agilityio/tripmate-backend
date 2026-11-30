"""F10 round 1 (not locked): a database error reaches Sentry with its type, SQLSTATE, and
constraint, without the message or DETAIL that quote the rejected value (EPIC-11 spec 3.5)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from tests.integration.platform.f7_support import (
    create_probe_table,
    drop_probe_table,
    migrate,
    use_services,
)
from tests.integration.platform.test_F10_observability import _events, _memory_transport
from tests.support import client_for, free_port

API_SOURCE = """\
import asyncio
import os
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.access import public
from app.platform.db import get_session

router = APIRouter()
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("/{segment}/bad-int", dependencies=[Depends(public)])
async def bad_int(session: Session) -> dict[str, str]:
    await session.execute(text("SELECT CAST(CAST(:v AS text) AS int)"), {{"v": os.environ["F10_EMAIL"]}})
    return {{}}


@router.get("/{segment}/bad-arg", dependencies=[Depends(public)])
async def bad_arg(session: Session) -> dict[str, str]:
    await session.execute(text("SELECT CAST(:v AS int)"), {{"v": os.environ["F10_EMAIL"]}})
    return {{}}


@router.get("/{segment}/duplicate", dependencies=[Depends(public)])
async def duplicate(session: Session) -> dict[str, str]:
    await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    for _ in range(2):
        await session.execute(text("INSERT INTO {table} (marker) VALUES (:v)"), {{"v": os.environ["F10_EMAIL"]}})
    return {{}}


@router.get("/{segment}/group", dependencies=[Depends(public)])
async def group(session: Session) -> dict[str, str]:
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(
            session.execute(
                text("SELECT CAST(CAST(:v AS text) AS int)"), {{"v": os.environ["F10_EMAIL"]}}
            )
        )
    return {{}}


@router.get("/{segment}/nested-group", dependencies=[Depends(public)])
async def nested_group(session: Session) -> dict[str, str]:
    async def inner() -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(
                session.execute(
                    text("SELECT CAST(CAST(:v AS text) AS int)"), {{"v": os.environ["F10_EMAIL"]}}
                )
            )

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(inner())
    return {{}}


@router.get("/{segment}/mixed-group", dependencies=[Depends(public)])
async def mixed_group(session: Session) -> dict[str, str]:
    async def fail() -> None:
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            raise ValueError("keep me") from None

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(
            session.execute(
                text("SELECT CAST(CAST(:v AS text) AS int)"), {{"v": os.environ["F10_EMAIL"]}}
            )
        )
        tasks.create_task(fail())
    return {{}}


@router.get("/{segment}/plain", dependencies=[Depends(public)])
async def plain() -> dict[str, str]:
    raise ValueError("boom 123")
"""


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


@pytest.fixture
async def unique_table() -> AsyncIterator[str]:
    name = await create_probe_table()
    try:
        yield name
    finally:
        await drop_probe_table(name)


async def _call(
    set_settings: Any, monkeypatch: Any, module_folder: Any, table: str, email: str, route: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    use_services(
        set_settings,
        monkeypatch,
        SENTRY_DSN=f"http://{uuid.uuid4().hex}@127.0.0.1:{free_port()}/1",
    )
    monkeypatch.setenv("F10_EMAIL", email)
    segment = f"f10db{uuid.uuid4().hex[:8]}"
    module_folder(
        {
            "__init__.py": "",
            "api.py": API_SOURCE.format(segment=segment, table=table),
        }
    )
    transport = _memory_transport()
    from app.main import create_app

    app = create_app(sentry_transport=transport)
    async with client_for(app, raise_app_exceptions=False) as client:
        response = await client.get(
            f"/v1/{segment}/{route}", headers={"X-Device-Id": str(uuid.uuid4())}
        )
    assert response.status_code == 500, response.text
    request_id = response.headers["X-Request-Id"]
    events = [
        e for e in _events(transport) if (e.get("tags") or {}).get("request_id") == request_id
    ]
    return response.json(), events


async def test_F10_R1_DB1_invalid_input_event_has_no_bound_value(
    set_settings, monkeypatch, module_folder, unique_table
) -> None:
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    _, events = await _call(
        set_settings, monkeypatch, module_folder, unique_table, email, "bad-int"
    )

    assert len(events) == 1, events
    dumped = json.dumps(events[0], default=str)
    assert email not in dumped
    assert "invalid input syntax" not in dumped
    assert "22P02" in dumped
    assert "DataError" in dumped or "InvalidTextRepresentationError" in dumped
    values = events[0]["exception"]["values"]
    assert any("Error" in v["type"] for v in values)
    assert any(v.get("stacktrace", {}).get("frames") for v in values)
    assert not (events[0].get("breadcrumbs") or {}).get("values")


async def test_F10_R1_DB1b_client_side_rejection_event_has_no_bound_value(
    set_settings, monkeypatch, module_folder, unique_table
) -> None:
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    _, events = await _call(
        set_settings, monkeypatch, module_folder, unique_table, email, "bad-arg"
    )

    assert len(events) == 1, events
    dumped = json.dumps(events[0], default=str)
    assert email not in dumped
    assert any(v["type"] == "DBAPIError" for v in events[0]["exception"]["values"]) or (
        "DataError" in dumped
    )


async def test_F10_R1_DB2_unique_violation_event_has_no_detail_but_the_constraint(
    set_settings, monkeypatch, module_folder, unique_table
) -> None:
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    _, events = await _call(
        set_settings, monkeypatch, module_folder, unique_table, email, "duplicate"
    )

    assert len(events) == 1, events
    dumped = json.dumps(events[0], default=str)
    assert email not in dumped
    assert "already exists" not in dumped
    assert "Key (" not in dumped
    assert f"{unique_table}_marker" in dumped
    assert "23505" in dumped


async def test_F10_R1_DB3_other_error_keeps_its_message(
    set_settings, monkeypatch, module_folder, unique_table
) -> None:
    _, events = await _call(
        set_settings, monkeypatch, module_folder, unique_table, "x@y.zz", "plain"
    )

    assert len(events) == 1, events
    values = [v["value"] for v in events[0]["exception"]["values"]]
    assert values == ["boom 123"]


@pytest.mark.parametrize("route", ["group", "nested-group", "mixed-group"])
async def test_F10_R2_D1_group_event_has_no_bound_value(
    set_settings, monkeypatch, module_folder, unique_table, route
) -> None:
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    _, events = await _call(set_settings, monkeypatch, module_folder, unique_table, email, route)

    assert len(events) == 1, events
    dumped = json.dumps(events[0], default=str)
    assert email not in dumped
    assert "invalid input syntax" not in dumped
    assert "parameters:" not in dumped
    assert "22P02" in dumped
    if route == "mixed-group":
        assert "keep me" in dumped
