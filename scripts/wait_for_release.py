"""Wait until the health check answers `200` with a given commit SHA as its `version`.

The dev pipeline (ci.yml, job `deploy-dev`) runs this after it calls the deploy hook:

    python scripts/wait_for_release.py <health_url> <sha> [--timeout 600] [--interval 10]

Exit 0 when the SHA answers, 1 after the time limit (the SHA is in the standard error), 2 for a
bad argument. Standard library only, so the workflow needs no install step. The address is
printed without its query string, so nothing secret that rides in a URL is ever written.
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

REQUEST_TIMEOUT_SECONDS = 10.0


class ReleaseNotLive(Exception):  # noqa: N818 - the name the spec and tests use
    """The release did not answer the health check within the time limit."""


def fetch_health(url: str) -> tuple[int, dict[str, Any] | None]:
    """GET `url`: the status and the parsed JSON object, or `None` when the body is not one.

    A connection problem raises `OSError`; an HTTP error status is returned, not raised.
    """
    request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # noqa: S310
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        body = json.loads(raw)
    except ValueError:
        return status, None
    return status, body if isinstance(body, dict) else None


def _is_live(
    fetch: Callable[[str], tuple[int, dict[str, Any] | None]], health_url: str, sha: str
) -> bool:
    try:
        status, body = fetch(health_url)
    except (OSError, http.client.HTTPException):
        # A connection cut while Render swaps instances can surface as either.
        return False
    return status == 200 and body is not None and body.get("version") == sha


def wait_for_release(
    health_url: str,
    sha: str,
    *,
    timeout: float,
    interval: float,
    fetch: Callable[[str], tuple[int, dict[str, Any] | None]],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> None:
    """Return once `health_url` answers `200` with `version == sha`.

    Raises `ReleaseNotLive` naming `sha` once `timeout` seconds have passed on `clock`.
    """
    started = clock()
    while True:
        if _is_live(fetch, health_url, sha):
            return
        remaining = timeout - (clock() - started)
        if remaining <= 0:
            raise ReleaseNotLive(f"release {sha} did not answer the health check in {timeout:g}s")
        sleep(min(interval, remaining))


def _without_query(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("health_url")
    parser.add_argument("sha")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args(argv)
    shown = _without_query(args.health_url)
    print(f"Waiting for {args.sha} at {shown} (up to {args.timeout:g}s)", flush=True)
    try:
        wait_for_release(
            args.health_url,
            args.sha,
            timeout=args.timeout,
            interval=args.interval,
            fetch=fetch_health,
            sleep=time.sleep,
            clock=time.monotonic,
        )
    except ReleaseNotLive as error:
        print(f"{error} ({shown})", file=sys.stderr)
        return 1
    print(f"Release {args.sha} is live at {shown}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
