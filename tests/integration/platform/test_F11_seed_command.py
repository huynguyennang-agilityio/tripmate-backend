"""F11 Seed command (EPIC-11 spec, section 2.8): `python -m app.seed` and the module seeds.

A module registers its seed function with `platform` from its `register(registry)` hook, as it
registers its jobs (`registry.add_seed(seed)`), and the command runs them all; running it again
changes nothing. Each test runs against a new database of its own, brought to the head migration
first, as `compose.yaml` does. The interface is in tests/INTERFACE.md, section
"F11: Local stack and seed".
"""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from tests.support import (
    REPO_ROOT,
    database_engine,
    empty_database,
    free_port,
    process_env,
    real_redis_url,
    run_alembic,
)

SEED_TIMEOUT_SECONDS = 60


def _output(result: Any) -> str:
    return (
        f"exit code {result.returncode}\n--- stdout\n{result.stdout}\n--- stderr\n{result.stderr}"
    )


def _run_seed(database_url: str, **extra_env: str) -> subprocess.CompletedProcess[str]:
    """`python -m app.seed` from the repository root, with the app's settings."""
    env = process_env(
        {
            "DATABASE_URL": database_url,
            "REDIS_URL": real_redis_url(),
            "RELEASE_VERSION": "f11-seed-test",
            "PORT": str(free_port()),
            **extra_env,
        }
    )
    return subprocess.run(
        [sys.executable, "-m", "app.seed"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=SEED_TIMEOUT_SECONDS,
        check=False,
    )


async def _public_tables(database_url: str) -> dict[str, int]:
    """Every table of the `public` schema with its row count."""
    async with database_engine(database_url) as engine, engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
        )
        counts = {}
        for (name,) in rows.all():
            # The names come from the catalog, never from input.
            query = f'SELECT count(*) FROM public."{name}"'  # noqa: S608
            counts[name] = await connection.scalar(text(query))
        return counts


@pytest.mark.asyncio
async def test_F11_seed_command_with_no_module_seed_exits_0_and_changes_nothing() -> None:
    async with empty_database() as database_url:
        up = run_alembic(database_url, "upgrade", "head")
        assert up.returncode == 0, _output(up)
        before = await _public_tables(database_url)

        first = _run_seed(database_url)
        assert first.returncode == 0, _output(first)
        second = _run_seed(database_url)
        assert second.returncode == 0, _output(second)

        assert await _public_tables(database_url) == before


PROBE_INIT = """\
import os

from sqlalchemy import text


async def seed(session):
    # An idempotent seed: running it again changes nothing.
    await session.execute(text('CREATE TABLE IF NOT EXISTS "{table}" (id integer PRIMARY KEY)'))
    await session.execute(text('INSERT INTO "{table}" (id) VALUES (1) ON CONFLICT DO NOTHING'))
    with open(os.environ["F11_SEED_PROBE_LOG"], "a", encoding="utf-8") as log:
        log.write("called\\n")


def register(registry):
    registry.add_seed(seed)
"""


@pytest.mark.asyncio
async def test_F11_seed_command_runs_a_registered_module_seed_once_per_run_and_commits_it(
    module_folder, tmp_path: Path
) -> None:
    table = f"f11probe_{uuid.uuid4().hex[:8]}"
    log = tmp_path / "seed-calls.log"
    module_folder({"__init__.py": PROBE_INIT.format(table=table)})

    async with empty_database() as database_url:
        up = run_alembic(database_url, "upgrade", "head")
        assert up.returncode == 0, _output(up)

        first = _run_seed(database_url, F11_SEED_PROBE_LOG=str(log))
        assert first.returncode == 0, _output(first)
        assert log.read_text(encoding="utf-8").splitlines() == ["called"]
        # The platform committed what the seed wrote in its session.
        tables = await _public_tables(database_url)
        assert tables.get(table) == 1, tables

        second = _run_seed(database_url, F11_SEED_PROBE_LOG=str(log))
        assert second.returncode == 0, _output(second)
        assert log.read_text(encoding="utf-8").splitlines() == ["called", "called"]
        assert await _public_tables(database_url) == tables
