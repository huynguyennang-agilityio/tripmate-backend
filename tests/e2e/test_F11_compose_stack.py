"""F11 Local stack: case F11-1 (EPIC-11 spec, sections 2.7 and 2.8).

An end-to-end smoke test: it calls the `compose.yaml` stack that is already running (the CI
job `e2e-smoke` starts it with `docker compose up --wait` or similar) over HTTP, and reads the
stack's containers with the `docker` command line and its PostgreSQL with a connection of its
own. It never starts or stops the stack. The interface is in tests/INTERFACE.md, section
"F11: Local stack and seed".
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from tests.support import REPO_ROOT, database_engine

BASE_URL_VARIABLE = "E2E_BASE_URL"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DATABASE_URL_VARIABLE = "E2E_DATABASE_URL"
DEFAULT_DATABASE_URL = "postgresql+asyncpg://tripmate@127.0.0.1:5432/tripmate"

# The compose services this test reads (tests/INTERFACE.md, "F11: Local stack and seed").
API_SERVICE = "api"
MIGRATE_SERVICE = "migrate"
SEED_SERVICE = "seed"

# How long the health check may take to answer 200 once the test starts.
HEALTH_DEADLINE_SECONDS = 30.0
DOCKER_TIMEOUT_SECONDS = 30.0


def _base_url() -> str:
    return os.environ.get(BASE_URL_VARIABLE) or DEFAULT_BASE_URL


def _database_url() -> str:
    return os.environ.get(DATABASE_URL_VARIABLE) or DEFAULT_DATABASE_URL


def _docker(*args: str) -> str:
    """Run `docker <args>` from the repository root (where `compose.yaml` is); its stdout.

    A missing `docker` command or a non-zero exit fails the test; it never skips.
    """
    try:
        result = subprocess.run(
            ["docker", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=DOCKER_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        pytest.fail(
            "The `docker` command is not available. F11-1 reads the running compose stack; "
            "a missing Docker is a failure, not a skip."
        )
    if result.returncode != 0:
        pytest.fail(
            f"`docker {' '.join(args)}` exited with {result.returncode}\n"
            f"--- stdout\n{result.stdout}\n--- stderr\n{result.stderr}"
        )
    return result.stdout


def _one_container(service: str) -> dict[str, Any]:
    """`docker inspect` of the one container of a compose service, stopped ones included."""
    ids = _docker("compose", "ps", "--all", "--quiet", service).split()
    assert len(ids) == 1, (
        f"the compose service `{service}` must have exactly one container, found {len(ids)}"
    )
    inspected = json.loads(_docker("inspect", ids[0]))
    assert len(inspected) == 1
    return inspected[0]


def _time(value: str) -> datetime:
    """A Docker time (RFC 3339 with up to nanoseconds) read to the microsecond."""
    value = value.replace("Z", "+00:00")
    if "." in value:
        head, rest = value.split(".", 1)
        digits = "".join(c for c in rest if c.isdigit())
        offset = rest[len(digits) :]
        value = f"{head}.{digits[:6].ljust(6, '0')}{offset}"
    return datetime.fromisoformat(value)


def _environment(container: dict[str, Any]) -> dict[str, str]:
    pairs = (item.split("=", 1) for item in container["Config"]["Env"] or [])
    return {name: value for name, value in pairs}


def _health() -> httpx.Response:
    """`GET /v1/health`, asked again until it answers 200 or the deadline passes."""
    url = f"{_base_url()}/v1/health"
    deadline = time.monotonic() + HEALTH_DEADLINE_SECONDS
    last: str = "no answer"
    while True:
        try:
            response = httpx.get(url, timeout=5.0)
            if response.status_code == 200:
                return response
            last = f"status {response.status_code}: {response.text[:500]}"
        except httpx.HTTPError as error:
            last = f"{type(error).__name__}: {error}"
        if time.monotonic() >= deadline:
            pytest.fail(
                f"GET {url} did not answer 200 within {HEALTH_DEADLINE_SECONDS:.0f} s "
                f"(last: {last}). Is the compose stack running?"
            )
        time.sleep(1.0)


def _migration_head() -> str:
    """The repository's one Alembic head, read from the migration scripts."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini"))).get_heads()
    assert len(heads) == 1, f"the migrations must have exactly one head, found {heads}"
    return heads[0]


async def _database_versions() -> list[str]:
    async with database_engine(_database_url()) as engine, engine.connect() as connection:
        exists = await connection.scalar(text("SELECT to_regclass('alembic_version')"))
        if exists is None:
            return []
        rows = await connection.execute(text("SELECT version_num FROM alembic_version"))
        return [row[0] for row in rows]


@pytest.mark.asyncio
async def test_F11_1_compose_stack_answers_health_200_with_version_and_seed_has_run() -> None:
    # The health check answers 200 with the release version the API was started with.
    response = _health()
    body = response.json()
    api = _one_container(API_SERVICE)
    release_version = _environment(api).get("RELEASE_VERSION")
    assert release_version, f"the `{API_SERVICE}` container has no RELEASE_VERSION"
    assert body.get("version") == release_version, body

    # The migrations ran to completion and the stack's database is at the repository's head.
    migrate = _one_container(MIGRATE_SERVICE)
    assert migrate["State"]["Status"] == "exited", migrate["State"]
    assert migrate["State"]["ExitCode"] == 0, migrate["State"]
    assert await _database_versions() == [_migration_head()]

    # The seed command (`python -m app.seed`) ran to completion, after the migrations.
    seed = _one_container(SEED_SERVICE)
    command = " ".join([seed["Path"], *seed["Args"]])
    assert "app.seed" in command, command
    assert seed["State"]["Status"] == "exited", seed["State"]
    assert seed["State"]["ExitCode"] == 0, seed["State"]
    assert _time(seed["State"]["StartedAt"]) >= _time(migrate["State"]["FinishedAt"]), (
        f"the seed started before the migrations finished: seed {seed['State']}, "
        f"migrate {migrate['State']}"
    )
