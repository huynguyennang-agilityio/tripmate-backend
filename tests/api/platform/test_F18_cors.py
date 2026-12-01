"""F18 CORS: cases F18-1 to F18-3 (epic-11 spec, section 2.11; task F18, setting `CORS_ORIGINS`).

The app runs in process against the real PostgreSQL and Redis of the test run, so the health
check answers `200`. Each test sets or removes `CORS_ORIGINS` itself. The interface is in
tests/INTERFACE.md, section "F18: CORS and the release wait".
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests.support import build_app, client_for, real_database_url, real_redis_url

SETTING = "CORS_ORIGINS"
WEB_ORIGIN = "http://localhost:3000"
REQUESTED_HEADERS = ("X-Device-Id", "Idempotency-Key", "Authorization")
# The health check, and a route that needs a device ID and a token on a normal request.
PREFLIGHT_PATHS = ("/v1/health", "/v1/platform/whoami")


@pytest.fixture
def cors(set_settings, monkeypatch: pytest.MonkeyPatch):
    """Settings with the real services; `CORS_ORIGINS` set to the value given, or removed."""

    def _set(origins: str | None) -> str:
        release = f"f18-release-{uuid.uuid4().hex[:8]}"
        set_settings(
            DATABASE_URL=real_database_url(),
            REDIS_URL=real_redis_url(),
            RELEASE_VERSION=release,
        )
        if origins is None:
            monkeypatch.delenv(SETTING, raising=False)
        else:
            monkeypatch.setenv(SETTING, origins)
        return release

    return _set


async def _preflight(client: httpx.AsyncClient, path: str, origin: str) -> httpx.Response:
    """A browser's preflight for a POST with the three headers; no device ID, no token."""
    return await client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": ", ".join(REQUESTED_HEADERS),
        },
    )


def _header_list(response: httpx.Response, name: str) -> set[str]:
    value = response.headers.get(name, "")
    return {part.strip().lower() for part in value.split(",") if part.strip()}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origins",
    [
        WEB_ORIGIN,
        # Spaces around entries are ignored; any scheme, such as the Desktop window's.
        f" https://dev-web.example.test , {WEB_ORIGIN},tauri://localhost ",
    ],
    ids=["web-only", "list-with-spaces"],
)
async def test_F18_1_preflight_from_an_allowed_origin_allows_the_three_headers_and_credentials(
    cors, origins: str
) -> None:
    cors(origins)

    async with client_for(build_app()) as client:
        preflights = {path: await _preflight(client, path, WEB_ORIGIN) for path in PREFLIGHT_PATHS}
        normal = await client.get("/v1/health", headers={"Origin": WEB_ORIGIN})

    for path, response in preflights.items():
        assert response.status_code == 200, (path, response.status_code, response.text)
        assert response.headers.get("access-control-allow-origin") == WEB_ORIGIN, path
        assert response.headers.get("access-control-allow-credentials") == "true", path
        allowed = _header_list(response, "access-control-allow-headers")
        for header in REQUESTED_HEADERS:
            assert header.lower() in allowed, (path, header, allowed)
    assert normal.status_code == 200
    assert normal.headers.get("access-control-allow-origin") == WEB_ORIGIN


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "origin",
    ["http://evil.example.test", "http://localhost:3001", "https://localhost:3000"],
)
async def test_F18_2_a_request_from_an_origin_not_in_the_list_gets_no_allow_origin(
    cors, origin: str
) -> None:
    cors(WEB_ORIGIN)

    async with client_for(build_app()) as client:
        preflights = [await _preflight(client, path, origin) for path in PREFLIGHT_PATHS]
        normal = await client.get("/v1/health", headers={"Origin": origin})
        # The same app allows the origin that is listed, so the setting is what refuses.
        listed = await _preflight(client, "/v1/health", WEB_ORIGIN)

    assert listed.headers.get("access-control-allow-origin") == WEB_ORIGIN
    for response in [*preflights, normal]:
        assert "access-control-allow-origin" not in response.headers, (
            response.request.method,
            response.request.url.path,
            response.headers.get("access-control-allow-origin"),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("origins", ["", None], ids=["empty", "not-set"])
async def test_F18_3_with_no_origin_listed_no_cross_origin_call_is_allowed_and_others_are_served(
    cors, origins: str | None
) -> None:
    release = cors(origins)

    async with client_for(build_app()) as client:
        preflights = [await _preflight(client, path, WEB_ORIGIN) for path in PREFLIGHT_PATHS]
        cross_origin = await client.get("/v1/health", headers={"Origin": WEB_ORIGIN})
        same_origin = await client.get("/v1/health")

    for response in [*preflights, cross_origin]:
        assert "access-control-allow-origin" not in response.headers, (
            response.request.method,
            response.request.url.path,
            response.headers.get("access-control-allow-origin"),
        )
    assert same_origin.status_code == 200
    assert same_origin.json()["version"] == release
    assert "access-control-allow-origin" not in same_origin.headers

    # The same preflight is allowed once the origin is listed, so the empty setting is what
    # refuses it.
    cors(WEB_ORIGIN)
    async with client_for(build_app()) as client:
        listed = await _preflight(client, "/v1/health", WEB_ORIGIN)
    assert listed.headers.get("access-control-allow-origin") == WEB_ORIGIN
