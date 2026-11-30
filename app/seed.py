"""The seed command: `python -m app.seed` (EPIC-11 spec, section 2.8).

Scans `app/` and calls every seed function the modules registered (`registry.add_seed(seed)`),
once per run, in module name order, as `await seed(session)`. All of them share one `AsyncSession`
on `DATABASE_URL` in one transaction, which the command commits after the last seed returned; a
seed never commits. The platform keeps no record of the seeds it ran: each module's seed is
idempotent, so running the command again changes nothing.

When a seed raises, the transaction is rolled back (no seed of the run is kept), the seed's
module and the error's type are logged, and for a database error also its SQLSTATE and the
constraint, table, and column names (never a message, which could hold a value), and the command
exits with `1`.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.platform.config import load_settings_or_exit
from app.platform.db import create_engine
from app.platform.logging import configure_logging, describe_error
from app.platform.modules import Registry, scan_modules

log = logging.getLogger(__name__)


class SeedFailedError(Exception):
    """A seed raised. Carries the seed's module; the seed's own error is the `__cause__`."""

    def __init__(self, module: str) -> None:
        self.module = module
        super().__init__(module)


async def run_seeds(database_url: str, registry: Registry) -> None:
    """Call each registered seed once in one transaction; commit when all returned."""
    engine = create_engine(database_url)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            try:
                for seed in registry.seeds:
                    try:
                        await seed(session)
                    except Exception as error:
                        raise SeedFailedError(getattr(seed, "__module__", "?")) from error
            except BaseException:
                await session.rollback()
                raise
            await session.commit()
    finally:
        await engine.dispose()


def main() -> None:
    settings = load_settings_or_exit()
    configure_logging()
    registry = scan_modules()
    try:
        asyncio.run(run_seeds(settings.database_url.get_secret_value(), registry))
    except Exception as error:
        cause = error.__cause__ if isinstance(error, SeedFailedError) and error.__cause__ else error
        module = error.module if isinstance(error, SeedFailedError) else "-"
        log.error(
            "The seed failed and was rolled back (module=%s, error=%s)",
            module,
            describe_error(cause),
        )
        sys.exit(1)
    log.info("Seeded: %d module seed(s) ran", len(registry.seeds))


if __name__ == "__main__":
    main()
