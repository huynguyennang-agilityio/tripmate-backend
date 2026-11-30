"""Finding the modules by scanning `app/` (EPIC-11 spec, section 2.1).

A module is a package directly under `app/`. At start-up each process (the
API, the worker, and the scheduler) runs the same scan, `scan_modules()`,
which collects what every module registers into one `Registry`:

- the `router` of the module's `api.py`, when it has one, served under `/v1`;
- whatever the module's `register(registry)` hook adds, when its
  `__init__.py` defines one: jobs, event handlers, due-work queries, and
  error codes.

Migrations run a scan of their own, `import_models()`, which loads every
module's `models.py`, and `app/platform/models.py` when it exists (the tables
of the platform itself, from cards F7 and F8), into `Base.metadata`.

Adding a module therefore changes no shared file, and `platform` never
imports a module by name. Only the registration lives here: running the
jobs, handlers, and due-work queries comes with card F9. The error codes are
checked by `flowchecks.error_codes` (card F4): each needs text in both languages.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

APP_DIR = Path(__file__).resolve().parent.parent
API_PREFIX = "/v1"
NOT_MODULES = frozenset({"platform"})

# What a module registers. The arguments are settled by the cards that run
# them: jobs and event handlers by F9 (events by F8), due-work queries by F9.
Job = Callable[..., Awaitable[object]]
EventHandler = Callable[..., Awaitable[object]]
DueWorkQuery = Callable[..., Awaitable[object]]
# A module's seed (F11): called as `await seed(session)` by `python -m app.seed`, in a transaction
# the platform commits afterwards. It never commits, and running it again changes nothing.
Seed = Callable[[AsyncSession], Awaitable[object]]
# Asked with the token's session ID: is the session still active? (`identity`, EPIC-01)
SessionHook = Callable[[uuid.UUID], Awaitable[bool]]


# What a module may ask of a job or an event handler (`timeout`, `retries`): the platform
# default applies to what it leaves out (`app/platform/jobs.py`: 60 s, 5 attempts in all).
MAX_JOB_TIMEOUT_SECONDS = 300
MAX_JOB_RETRIES = 10


@dataclass(frozen=True)
class JobOptions:
    """Limits of one job or handler: seconds before it is cancelled and counted as failed, and
    how many more times it is tried after a failure (`0`: it ends as failed)."""

    timeout: float | None = None
    retries: int | None = None

    def __post_init__(self) -> None:
        if self.timeout is not None and not 0 < self.timeout <= MAX_JOB_TIMEOUT_SECONDS:
            raise ValueError(f"timeout must be above 0 and at most {MAX_JOB_TIMEOUT_SECONDS} s")
        if self.retries is not None and not 0 <= self.retries <= MAX_JOB_RETRIES:
            raise ValueError(f"retries must be from 0 to {MAX_JOB_RETRIES}")


@dataclass
class Registry:
    """Everything the modules registered at start-up, in module name order."""

    routers: list[APIRouter] = field(default_factory=list)
    jobs: list[Job] = field(default_factory=list)
    # Event type (`<module>.<event>`) -> the handlers of other modules.
    event_handlers: dict[str, list[EventHandler]] = field(default_factory=dict)
    due_work: list[DueWorkQuery] = field(default_factory=list)
    # The limits a module set for a job or a handler; absent: the platform default.
    job_options: dict[Callable[..., Awaitable[object]], JobOptions] = field(default_factory=dict)
    # The seed functions of the modules, in module name order (`python -m app.seed`).
    seeds: list[Seed] = field(default_factory=list)
    # Codes of the form `<area>.<reason>` that the module can return.
    error_codes: set[str] = field(default_factory=set)
    # The one hook that tells the access check whether a session is active.
    session_hook: SessionHook | None = None

    def add_job(
        self, job: Job, *, timeout: float | None = None, retries: int | None = None
    ) -> None:
        """Register a job. `timeout` (seconds) and `retries` override the platform default."""
        self._set_options(job, timeout, retries)
        self.jobs.append(job)

    def add_event_handler(
        self,
        event_type: str,
        handler: EventHandler,
        *,
        timeout: float | None = None,
        retries: int | None = None,
    ) -> None:
        """Register a handler of an event type. `timeout` and `retries` as for `add_job`."""
        self._set_options(handler, timeout, retries)
        self.event_handlers.setdefault(event_type, []).append(handler)

    def _set_options(
        self, func: Callable[..., Awaitable[object]], timeout: float | None, retries: int | None
    ) -> None:
        if timeout is not None or retries is not None:
            self.job_options[func] = JobOptions(timeout, retries)

    def add_seed(self, seed: Seed) -> None:
        """Register the module's seed function (see `app/seed.py`)."""
        self.seeds.append(seed)

    def add_due_work(self, query: DueWorkQuery) -> None:
        self.due_work.append(query)

    def set_session_hook(self, hook: SessionHook) -> None:
        """Register the session check (`identity`); a second one is an error."""
        if self.session_hook is not None:
            raise ValueError("a session hook is already registered")
        self.session_hook = hook

    def add_error_codes(self, *codes: str) -> None:
        self.error_codes.update(codes)


def module_names() -> list[str]:
    """The packages directly under `app/`, other than `platform`, in name order."""
    return sorted(
        path.name
        for path in APP_DIR.iterdir()
        if path.is_dir()
        and path.name.isidentifier()
        and path.name not in NOT_MODULES
        and (path / "__init__.py").is_file()
    )


def scan_modules() -> Registry:
    """Scan `app/` and collect what every module registers."""
    registry = Registry()
    for name in module_names():
        if (APP_DIR / name / "api.py").is_file():
            api = importlib.import_module(f"app.{name}.api")
            router = getattr(api, "router", None)
            if not isinstance(router, APIRouter):
                raise TypeError(f"app/{name}/api.py must define `router`, an APIRouter")
            registry.routers.append(router)
        register = getattr(importlib.import_module(f"app.{name}"), "register", None)
        if register is not None:
            if not callable(register):
                raise TypeError(f"app/{name}/__init__.py: `register` must be a function")
            register(registry)
    return registry


def import_models() -> list[str]:
    """Import every module's `models.py`, so its tables are in `Base.metadata`.

    Migrations call this to compare the models with the database. Also imports
    `app/platform/models.py` when it exists: `platform` is not a module, but its
    tables (idempotency keys, outbox events) belong to the same metadata.
    Returns the names whose models were imported, `platform` included.
    """
    imported = []
    if (APP_DIR / "platform" / "models.py").is_file():
        importlib.import_module("app.platform.models")
        imported.append("platform")
    for name in module_names():
        if (APP_DIR / name / "models.py").is_file():
            importlib.import_module(f"app.{name}.models")
            imported.append(name)
    return imported


def include_routes(app: FastAPI, registry: Registry) -> None:
    """Serve the routers the modules registered, under `/v1`."""
    for router in registry.routers:
        app.include_router(router, prefix=API_PREFIX)
