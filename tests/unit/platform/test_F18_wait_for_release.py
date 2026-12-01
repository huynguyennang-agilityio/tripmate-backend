"""F18 The release wait: cases F18-5 and F18-6 (epic-11 spec, section 2.8; task F18).

After the dev deploy hook is called, the pipeline waits until `GET /v1/health` answers `200`
with the new commit SHA as its `version`, and fails after its time limit naming the SHA. The
function takes its fetch, sleep, and clock, so the tests use fakes: no network, no real
sleeping. The module is loaded from its file, `scripts/wait_for_release.py`. The interface is in
tests/INTERFACE.md, section "F18: CORS and the release wait".
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import uuid
from types import ModuleType
from typing import Any

import pytest

from tests.support import REPO_ROOT, free_port

SCRIPT = REPO_ROOT / "scripts" / "wait_for_release.py"
HEALTH_URL = "https://tripmate-dev.example.test/v1/health"
TIMEOUT = 600.0
INTERVAL = 10.0
MAX_FETCHES = 10_000  # a loop that never ends fails instead of hanging


def _module() -> ModuleType:
    assert SCRIPT.is_file(), f"{SCRIPT} does not exist"
    spec = importlib.util.spec_from_file_location("f18_wait_for_release", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha() -> str:
    return (uuid.uuid4().hex + uuid.uuid4().hex)[:40]


class FakeHealth:
    """A health check that answers from a script of answers, on a fake clock.

    Each answer is `(status, body)` or an exception to raise; the last answer repeats.
    `sleep` moves the clock forward and nothing else does.
    """

    def __init__(self, answers: list[Any]) -> None:
        self.answers = answers
        self.now = 0.0
        self.fetched: list[str] = []
        self.slept: list[float] = []

    def fetch(self, url: str) -> tuple[int, dict[str, Any] | None]:
        self.fetched.append(url)
        if len(self.fetched) > MAX_FETCHES:
            raise AssertionError(f"still polling after {MAX_FETCHES} fetches")
        answer = self.answers[min(len(self.fetched), len(self.answers)) - 1]
        if isinstance(answer, BaseException):
            raise answer
        status, body = answer
        return status, body

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now


def _wait(module: ModuleType, health: FakeHealth, sha: str) -> None:
    module.wait_for_release(
        HEALTH_URL,
        sha,
        timeout=TIMEOUT,
        interval=INTERVAL,
        fetch=health.fetch,
        sleep=health.sleep,
        clock=health.clock,
    )


def test_F18_5_the_wait_passes_once_the_health_check_answers_the_new_sha() -> None:
    module = _module()
    old, new = _sha(), _sha()
    health = FakeHealth(
        [
            (200, {"status": "ok", "version": old}),  # the previous release still serves
            (503, None),  # the new instance is starting
            ConnectionRefusedError("not listening yet"),  # an OSError: not live yet
            (200, {"status": "ok", "version": new}),
            (200, {"status": "ok", "version": old}),  # never reached
        ]
    )

    result = _wait(module, health, new)

    assert result is None
    assert health.fetched == [HEALTH_URL] * 4, "it stops at the first answer with the new SHA"
    assert health.slept == [INTERVAL] * 3, "it waits one interval after each answer that is not it"
    assert health.now < TIMEOUT


def test_F18_6_the_wait_fails_after_its_time_limit_and_names_the_sha() -> None:
    module = _module()
    old, new = _sha(), _sha()
    health = FakeHealth([(200, {"status": "ok", "version": old})])

    with pytest.raises(module.ReleaseNotLive) as raised:
        _wait(module, health, new)

    assert new in str(raised.value)
    assert TIMEOUT <= health.now <= TIMEOUT + INTERVAL, health.now
    assert all(seconds <= INTERVAL for seconds in health.slept)
    assert all(url == HEALTH_URL for url in health.fetched)
    assert len(health.fetched) >= TIMEOUT / INTERVAL


def test_F18_6_the_command_exits_1_and_names_the_sha_after_its_time_limit() -> None:
    sha = _sha()
    # Nothing listens on this port, so every fetch is an OSError; a time limit of 0 stops at once.
    url = f"http://127.0.0.1:{free_port()}/v1/health"
    done = subprocess.run(
        [sys.executable, str(SCRIPT), url, sha, "--timeout", "0", "--interval", "0"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 1, (done.returncode, done.stdout, done.stderr)
    assert sha in done.stderr
