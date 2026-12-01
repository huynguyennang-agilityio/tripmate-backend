"""F18 review round 1: the CORS headers the Web client needs (api-design.md, sections 3, 4.2, 6).

`If-Match` is sent on a versioned record's update, so its preflight must allow it, and browser
code can read `ETag`, `Retry-After`, `Sunset`, and `X-Request-Id` only when they are exposed.
"""

from __future__ import annotations

import uuid

import pytest

from tests.support import build_app, client_for, real_database_url, real_redis_url

ORIGIN = "http://localhost:3000"


@pytest.mark.asyncio
async def test_F18_review_1_if_match_is_allowed_and_the_version_headers_are_exposed(
    set_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_settings(
        DATABASE_URL=real_database_url(),
        REDIS_URL=real_redis_url(),
        RELEASE_VERSION=f"f18-r1-{uuid.uuid4().hex[:8]}",
    )
    monkeypatch.setenv("CORS_ORIGINS", ORIGIN)

    async with client_for(build_app()) as client:
        preflight = await client.options(
            "/v1/health",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "If-Match, X-Device-Id, Content-Type",
            },
        )
        normal = await client.get("/v1/health", headers={"Origin": ORIGIN})

    assert preflight.status_code == 200, preflight.text
    allowed = {
        part.strip().lower()
        for part in preflight.headers.get("access-control-allow-headers", "").split(",")
    }
    assert "if-match" in allowed, allowed
    assert "PATCH" in preflight.headers.get("access-control-allow-methods", "")
    exposed = {
        part.strip().lower()
        for part in normal.headers.get("access-control-expose-headers", "").split(",")
    }
    assert {"etag", "retry-after", "sunset", "x-request-id"} <= exposed, exposed
