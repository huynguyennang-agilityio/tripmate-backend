"""The seed command: `python -m app.seed` (EPIC-11 spec, section 2.8).

Scans `app/` and calls every seed function the modules registered (`registry.add_seed(seed)`),
once per run, in module name order, as `await seed(session)`. All of them share one `AsyncSession`
on `DATABASE_URL` in one transaction, which the command commits after the last seed returned; a
seed never commits. The platform keeps no record of the seeds it ran: each module's seed is
idempotent, so running the command again changes nothing.

When a seed raises, the transaction is rolled back (no seed of the run is kept), the error's
type is logged (never its message, which could hold a value), and the command exits with `1`.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.platform.config import load_settings_or_exit
from app.platform.db import create_engine
from app.platform.logging import configure_logging
from app.platform.modules import Registry, scan_modules

log = logging.getLogger(__name__)


async def run_seeds(database_url: str, registry: Registry) -> None:
    """Call each registered seed once in one transaction; commit when all returned."""
    engine = create_engine(database_url)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            try:
                for seed in registry.seeds:
                    await seed(session)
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
        log.error("The seed failed and was rolled back (%s)", type(error).__name__)
        sys.exit(1)
    log.info("Seeded: %d module seed(s) ran", len(registry.seeds))


if __name__ == "__main__":
    main()
