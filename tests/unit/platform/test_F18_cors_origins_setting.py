"""F18 The setting CORS_ORIGINS: case F18-4 (epic-11 spec, section 2.11; task F18).

An entry that is not an origin (`scheme://host` with an optional `:port`, nothing else) stops
start-up, and the error names the setting. The settings are checked by `load_settings`, as for
every other setting, and the API process is started once with a bad entry, as in F1-4. No
PostgreSQL or Redis is needed: the process must stop before it reaches them. The interface is in
tests/INTERFACE.md, section "F18: CORS and the release wait".
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from tests.support import (
    PROCESS_MODULES,
    REPO_ROOT,
    free_port,
    process_env,
    unreachable_database_url,
    unreachable_redis_url,
)

SETTING = "CORS_ORIGINS"
STOP_TIMEOUT_SECONDS = 30
BASE = {
    "DATABASE_URL": unreachable_database_url(),
    "REDIS_URL": unreachable_redis_url(),
    "RELEASE_VERSION": "f18-test",
}
# Accepted: spaces around entries are ignored, any scheme, an optional port.
GOOD = (
    " http://localhost:3000 , tauri://localhost,https://dev-web.example.test,http://127.0.0.1:8080 "
)
BAD_ENTRIES = {
    "path": "http://localhost:3000/app",
    "trailing-slash": "http://localhost:3000/",
    "query": "http://localhost:3000?next=1",
    "star": "*",
    "star-in-host": "https://*.example.test",
    "no-scheme": "localhost:3000",
}


def _load(origins: str) -> object:
    from app.platform.config import load_settings

    return load_settings({**BASE, SETTING: origins})


@pytest.mark.parametrize(
    "bad",
    [
        *(pytest.param(entry, id=name) for name, entry in BAD_ENTRIES.items()),
        pytest.param(f"http://localhost:3000, {BAD_ENTRIES['path']}", id="one-bad-in-a-list"),
    ],
)
def test_F18_4_an_entry_that_is_not_an_origin_stops_start_up_and_names_the_setting(
    bad: str,
) -> None:
    from app.platform.config import SettingsError

    _load(GOOD)  # a list of real origins is accepted
    _load("")  # empty means no origin is allowed, which is not an error

    with pytest.raises(SettingsError) as raised:
        _load(bad)
    assert SETTING in str(raised.value)


@pytest.mark.parametrize("bad", [BAD_ENTRIES["path"], BAD_ENTRIES["star"]], ids=["path", "star"])
def test_F18_4_the_api_process_with_a_bad_entry_exits_and_names_the_setting(bad: str) -> None:
    settings = {**BASE, "PORT": str(free_port()), SETTING: bad}
    try:
        done = subprocess.run(
            [sys.executable, "-m", PROCESS_MODULES["api"]],
            cwd=REPO_ROOT,
            env=process_env(settings),
            capture_output=True,
            text=True,
            timeout=STOP_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as still_running:
        raise AssertionError(
            f"the api process did not stop within {STOP_TIMEOUT_SECONDS}s"
        ) from still_running

    output = done.stdout + done.stderr
    assert done.returncode != 0, f"the api process started with {SETTING}={bad!r}"
    assert SETTING in output, f"{SETTING} is not named in: {output}"
