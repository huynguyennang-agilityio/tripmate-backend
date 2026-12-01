"""F18 review round 1: origins that start fine but never match, and a cut connection while waiting.

An origin the browser can never send (upper case, or the scheme's default port) stops start-up
and names `CORS_ORIGINS`; `wait_for_release` retries a connection cut by `http.client`.
"""

from __future__ import annotations

import http.client
import importlib.util
from typing import Any

import pytest

from tests.support import REPO_ROOT, unreachable_database_url, unreachable_redis_url

BASE = {
    "DATABASE_URL": unreachable_database_url(),
    "REDIS_URL": unreachable_redis_url(),
    "RELEASE_VERSION": "f18-r1",
}


@pytest.mark.parametrize(
    "bad",
    [
        "https://Web.example.com",
        "HTTPS://web.example.com",
        "https://web.example.com:443",
        "http://localhost:80",
    ],
)
def test_F18_review_8_an_origin_a_browser_never_sends_stops_start_up(bad: str) -> None:
    from app.platform.config import SettingsError, load_settings

    with pytest.raises(SettingsError) as raised:
        load_settings({**BASE, "CORS_ORIGINS": bad})
    assert "CORS_ORIGINS" in str(raised.value)


def test_F18_review_8_other_ports_and_schemes_are_kept() -> None:
    from app.platform.config import load_settings

    settings = load_settings(
        {
            **BASE,
            "CORS_ORIGINS": "https://web.example.com:8443,http://localhost:3000,"
            "http://web.example.com:443,https://web.example.com:80,tauri://localhost:443",
        }
    )
    assert len(settings.cors_origins) == 5


def test_F18_review_9_a_cut_connection_is_not_live_yet_and_the_wait_goes_on() -> None:
    spec = importlib.util.spec_from_file_location(
        "f18_r1_wait", REPO_ROOT / "scripts" / "wait_for_release.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    sha = "a" * 40
    answers: list[Any] = [
        http.client.IncompleteRead(b""),
        http.client.BadStatusLine("x"),
        (200, {"version": sha}),
    ]
    fetched: list[str] = []
    slept: list[float] = []

    def fetch(url: str) -> tuple[int, dict[str, Any] | None]:
        fetched.append(url)
        answer = answers[len(fetched) - 1]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    module.wait_for_release(
        "https://x.example.test/v1/health",
        sha,
        timeout=600,
        interval=10,
        fetch=fetch,
        sleep=slept.append,
        clock=lambda: float(sum(slept)),
    )
    assert len(fetched) == 3
    assert slept == [10, 10]
