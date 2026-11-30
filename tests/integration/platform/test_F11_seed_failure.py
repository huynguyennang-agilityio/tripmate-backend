"""F11 (code agent's own test): a seed that raises is rolled back and the command exits non-zero.

Written for the decision the spec leaves open: all seeds of a run share one transaction, so a
failing seed keeps nothing of the run, not even what an earlier seed wrote.
"""

from __future__ import annotations

import subprocess
import sys
import uuid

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

FAILING_INIT = """\
from sqlalchemy import text


async def seed(session):
    await session.execute(text('CREATE TABLE IF NOT EXISTS "{table}" (id integer PRIMARY KEY)'))
    raise RuntimeError("secret-looking-detail")


def register(registry):
    registry.add_seed(seed)
"""


def _run_seed(database_url: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app.seed"],
        cwd=REPO_ROOT,
        env=process_env(
            {
                "DATABASE_URL": database_url,
                "REDIS_URL": real_redis_url(),
                "RELEASE_VERSION": "f11-seed-fail",
                "PORT": str(free_port()),
            }
        ),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.asyncio
async def test_F11_seed_that_raises_rolls_back_exits_non_zero_and_hides_the_message(
    module_folder,
) -> None:
    table = f"f11fail_{uuid.uuid4().hex[:8]}"
    module_folder({"__init__.py": FAILING_INIT.format(table=table)})

    async with empty_database() as database_url:
        assert run_alembic(database_url, "upgrade", "head").returncode == 0
        result = _run_seed(database_url)

        assert result.returncode != 0
        assert "RuntimeError" in result.stderr + result.stdout
        assert "secret-looking-detail" not in result.stderr + result.stdout
        async with database_engine(database_url) as engine, engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}
            )
        assert exists is None
