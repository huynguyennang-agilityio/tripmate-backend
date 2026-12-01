"""The API process (FastAPI on Uvicorn): `python -m app.main` serves on PORT."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry.sdk.metrics.export import MetricReader
from opentelemetry.sdk.trace.export import SpanExporter
from sentry_sdk.transport import Transport

from app.platform import health, whoami
from app.platform.access import install_access_contract, install_access_keys, install_device_id
from app.platform.config import Settings, load_settings, load_settings_or_exit
from app.platform.db import create_engine, install_sessions
from app.platform.errors import install_error_handlers, install_openapi, install_request_id
from app.platform.idempotency import (
    check_idempotent_order,
    install_idempotency,
    install_idempotency_contract,
)
from app.platform.logging import Observability, install_observability, install_request_log
from app.platform.modules import include_routes, scan_modules
from app.platform.rate_limits import install_rate_limits, install_rate_limits_contract
from app.platform.redis_client import create_redis

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["X-Device-Id", "Idempotency-Key", "Authorization", "Content-Type", "If-Match"]
# Response headers browser code may read (api-design.md, sections 3, 4.2, and 6): none of them is
# on the CORS safelist.
CORS_EXPOSED_HEADERS = ["ETag", "Retry-After", "Sunset", "X-Request-Id"]


def install_cors(app: FastAPI, origins: tuple[str, ...]) -> None:
    """Let a browser call the API from `origins` (credentials allowed, for the Web refresh cookie).

    With no origin, nothing is added, so no answer carries a CORS header.
    """
    if not origins:
        return
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        allow_credentials=True,
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        expose_headers=CORS_EXPOSED_HEADERS,
    )


def create_app(
    settings: Settings | None = None,
    *,
    sentry_transport: Transport | None = None,
    span_exporter: SpanExporter | None = None,
    metric_reader: MetricReader | None = None,
) -> FastAPI:
    """Build the app from the settings (read from the environment when not given).

    Scans `app/` for modules on every call. Neither PostgreSQL nor Redis is
    reached here or at start-up, so the app starts when either is down.

    The three keywords replace the real Sentry transport, span exporter, and metric exporter
    (the tests pass in-memory ones); each call routes its app's signals to what it is given.
    """
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The only place the secret addresses are unwrapped.
        engine = create_engine(
            settings.database_url.get_secret_value(),
            pool_size=settings.database_pool_size,
            max_overflow=settings.database_max_overflow,
        )
        redis = create_redis(settings.redis_url.get_secret_value())
        app.state.resources = health.Resources(settings.release_version, engine, redis)
        install_sessions(app, engine)
        observability: Observability = app.state.observability
        observability.start(engine, redis)
        try:
            yield
        finally:
            # Each close runs even when an earlier one fails.
            try:
                await redis.aclose()
            finally:
                try:
                    # Flushes spans, metrics, and events while the engine can still answer the
                    # last reading of the outbox backlog.
                    await observability.shutdown()
                finally:
                    await engine.dispose()

    app = FastAPI(title="TripMate", version=settings.release_version, lifespan=lifespan)
    install_error_handlers(app)
    install_openapi(app)
    install_access_contract(app)
    install_rate_limits_contract(app)
    install_idempotency_contract(app)
    install_rate_limits(app)
    app.state.settings = settings
    install_access_keys(app, settings.access_token_public_keys)
    app.include_router(health.router)
    app.include_router(whoami.router)
    registry = scan_modules()
    app.state.registry = registry
    include_routes(app, registry)
    check_idempotent_order(app)
    # Inside the device ID middleware, whose checked header the key's owner reads.
    install_idempotency(app)
    # Inside the request ID middleware, which answers its `AppError`.
    install_device_id(app)
    # Inside the request ID middleware: reports a crash to Sentry with the request ID.
    install_observability(
        app,
        settings,
        sentry_transport=sentry_transport,
        span_exporter=span_exporter,
        metric_reader=metric_reader,
    )
    # Outermost but for the CORS and request log middleware (see RequestIdMiddleware).
    install_request_id(app)
    # Outside the request ID middleware, so a preflight is answered before the device ID, access,
    # idempotency, and rate limit layers, and so an error answered by any of them still carries
    # the CORS headers a browser needs to read it. Empty list: the middleware is not added.
    install_cors(app, settings.cors_origins)
    # The outermost: one log line and one latency point per request, whatever the status.
    install_request_log(app)
    return app


def main() -> None:
    settings = load_settings_or_exit()
    # Uvicorn's own loggers join ours (JSON on stdout), and its access log is off: it writes the
    # query string, which can hold a token.
    uvicorn.run(
        create_app(settings),
        host="0.0.0.0",  # noqa: S104
        port=settings.port,
        log_config=None,
        access_log=False,
    )


if __name__ == "__main__":
    main()
