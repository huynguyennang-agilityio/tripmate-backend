"""F10 round 1 review fixes (not locked): a commit that fails on an idempotent route is one
Sentry event and a log line without the database's text; the lifespan closes everything."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.platform.f7_support import (
    create_probe_table,
    drop_probe_table,
    headers,
    migrate,
    new_device,
    new_key,
    use_services,
    write_probe,
)
from tests.integration.platform.test_F10_observability import _events, _memory_transport
from tests.support import client_for, free_port

BODY = {"name": "Dinner", "amount": 120}


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


@pytest.fixture
async def probe_table() -> AsyncIterator[str]:
    name = await create_probe_table()
    try:
        yield name
    finally:
        await drop_probe_table(name)


async def test_F10_R1_1_idempotent_commit_failure_is_reported_and_logged_without_text(
    set_settings, monkeypatch, module_folder, probe_table, capsys
) -> None:
    use_services(
        set_settings,
        monkeypatch,
        SENTRY_DSN=f"http://{uuid.uuid4().hex}@127.0.0.1:{free_port()}/1",
    )
    probe = write_probe(module_folder, probe_table)
    probe.fail("commit-fails")
    transport = _memory_transport()
    from app.main import create_app

    app = create_app(sentry_transport=transport)
    async with client_for(app, raise_app_exceptions=False) as client:
        failed = await client.post(
            probe.path("commit-fails"), json=BODY, headers=headers(new_device(), new_key())
        )

    assert failed.status_code == 500, failed.text
    request_id = failed.headers["X-Request-Id"]
    events = [
        e for e in _events(transport) if (e.get("tags") or {}).get("request_id") == request_id
    ]
    assert len(events) == 1, _events(transport)
    out = capsys.readouterr().out
    assert "already exists" not in out
    assert "Key (" not in out
    assert "DETAIL" not in out
    lines = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    assert any("Could not end idempotency key row" in str(x.get("event")) for x in lines), out


async def test_F10_R1_L6_failing_redis_close_does_not_skip_the_other_closes(
    set_settings, monkeypatch
) -> None:
    use_services(set_settings, monkeypatch)
    import app.main as main
    from app.platform.logging import Observability

    closed: list[str] = []
    real_create_redis = main.create_redis

    def create_redis(url: str):
        client = real_create_redis(url)
        real_close = client.aclose

        async def failing_close(*args, **kwargs):
            await real_close()
            closed.append("redis")
            raise RuntimeError("redis close failed")

        client.aclose = failing_close
        return client

    real_shutdown = Observability.shutdown

    async def shutdown(self) -> None:
        closed.append("observability")
        await real_shutdown(self)

    real_dispose = AsyncEngine.dispose

    async def dispose(self, *args, **kwargs):
        closed.append("engine")
        await real_dispose(self, *args, **kwargs)

    monkeypatch.setattr(main, "create_redis", create_redis)
    monkeypatch.setattr(AsyncEngine, "dispose", dispose)
    monkeypatch.setattr(Observability, "shutdown", shutdown)
    app = main.create_app()
    with pytest.raises(RuntimeError, match="redis close failed"):
        async with app.router.lifespan_context(app):
            pass
    assert closed == ["redis", "observability", "engine"]
