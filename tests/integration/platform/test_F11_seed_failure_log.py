"""F11 (code agent's own test): a failing seed's log line names its module and, for a database
error, its SQLSTATE and constraint, and never the error's message or a value.
"""

from __future__ import annotations

import uuid

import pytest

from tests.integration.platform.test_F11_seed_failure import _run_seed
from tests.support import empty_database, run_alembic

DUPLICATE_INIT = """\
from sqlalchemy import text


async def seed(session):
    await session.execute(
        text('CREATE TABLE "{table}" (id integer, CONSTRAINT "{table}_id_key" UNIQUE (id))')
    )
    await session.execute(text('INSERT INTO "{table}" VALUES (1)'))
    await session.execute(text('INSERT INTO "{table}" VALUES (1)'))


def register(registry):
    registry.add_seed(seed)
"""


@pytest.mark.asyncio
async def test_F11_failed_seed_logs_module_sqlstate_and_constraint_but_not_the_message(
    module_folder,
) -> None:
    table = f"f11dup_{uuid.uuid4().hex[:8]}"
    module_folder({"__init__.py": DUPLICATE_INIT.format(table=table)})

    async with empty_database() as database_url:
        assert run_alembic(database_url, "upgrade", "head").returncode == 0
        result = _run_seed(database_url)

    output = result.stderr + result.stdout
    assert result.returncode != 0
    assert "module=app." in output
    assert "sqlstate=23505" in output
    assert f"constraint_name={table}_id_key" in output
    assert "Key (id)" not in output and "already exists" not in output
