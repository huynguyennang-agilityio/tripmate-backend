"""What the worker and the scheduler share: the stop signal and the telemetry set-up."""

from __future__ import annotations

import asyncio
import contextlib
import signal


def stop_on_signal() -> asyncio.Event:
    """An event that is set when the process gets SIGTERM or SIGINT (call inside a running loop)."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        # Signal handlers are not available on Windows; Ctrl+C still stops the process there.
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    return stop


async def wait_until_stopped() -> None:
    """Return when the process gets SIGTERM or SIGINT."""
    await stop_on_signal().wait()
