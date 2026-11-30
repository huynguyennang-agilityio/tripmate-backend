"""The three processes in one container: `python -m app.all_in_one` (EPIC-11 spec, section 2.8).

Until the beta, production is one free web instance on Render that runs the API, the worker, and
the scheduler together. Each stays its own process with its own command, from the one image
(`python -m app.main`, `python -m app.worker`, `python -m app.scheduler`), so moving them to
separate instances changes `render.yaml` only and no code.

This launcher starts the three and waits. When one of them exits, whatever the code, it stops
the other two with SIGTERM and exits non-zero (a process is meant to run for ever), so the
platform restarts the whole instance. When it gets SIGTERM or SIGINT it passes the signal to all
three and exits with `0` once they ended. A process that has not ended `STOP_GRACE_SECONDS`
after the signal is killed. The worker needs up to 20 s for its running jobs
(`WORKER_STOP_WAIT_SECONDS`), so this grace sits between that and the platform's stop delay
(Render waits 30 s after SIGTERM, and the free plan cannot change it).

With `--migrate` it first runs `python -m alembic upgrade head` and starts nothing when that
fails, exiting with its code: Render's start command is then `python -m app.all_in_one --migrate`,
one plain command with no shell quoting (Render does not pass a quoted `sh -c "..."` through).

It reads no setting itself; each process checks its own.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from collections.abc import Sequence

COMMANDS: dict[str, tuple[str, ...]] = {
    "api": ("-m", "app.main"),
    "worker": ("-m", "app.worker"),
    "scheduler": ("-m", "app.scheduler"),
}
# Seconds the processes get to end after SIGTERM, before they are killed. Render kills the
# instance 30 s after SIGTERM (fixed on the free plan), so the launcher gives up first; the
# worker's 20 s wait for running jobs fits inside it.
STOP_GRACE_SECONDS = 25.0
POLL_SECONDS = 0.2
MIGRATE = ("-m", "alembic", "upgrade", "head")


def _terminate(processes: dict[str, subprocess.Popen[bytes]]) -> None:
    for process in processes.values():
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)


def _wait_for_all(processes: dict[str, subprocess.Popen[bytes]], grace: float) -> None:
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if all(process.poll() is not None for process in processes.values()):
            return
        time.sleep(POLL_SECONDS)
    for name, process in processes.items():
        if process.poll() is None:
            print(f"all_in_one: {name} did not stop in time; killing it", file=sys.stderr)
            process.kill()
    for process in processes.values():
        process.wait()


def first_steps(argv: Sequence[str]) -> list[tuple[str, ...]]:
    """The one-shot commands to run before the processes: the migrations with `--migrate`."""
    return [(sys.executable, *MIGRATE)] if "--migrate" in argv else []


def run(
    commands: dict[str, Sequence[str]] | None = None,
    grace: float | None = None,
    first: Sequence[Sequence[str]] = (),
) -> int:
    """Run `first` one by one, then the processes until one exits or a stop signal comes.

    A first step that fails ends the launcher with its code before any process starts.
    """
    for step in first:
        code = subprocess.call(list(step))  # noqa: S603
        if code != 0:
            print(f"all_in_one: {' '.join(step[1:])} exited with code {code}", file=sys.stderr)
            return code
    commands = commands or {name: (sys.executable, *args) for name, args in COMMANDS.items()}
    grace = STOP_GRACE_SECONDS if grace is None else grace
    stop_signal: list[int] = []

    def on_signal(number: int, _frame: object) -> None:
        stop_signal.append(number)

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGTERM, signal.SIGINT)}
    processes: dict[str, subprocess.Popen[bytes]] = {}
    try:
        for name, command in commands.items():
            processes[name] = subprocess.Popen(list(command))  # noqa: S603
        exited: str | None = None
        while not stop_signal and exited is None:
            for name, process in processes.items():
                if process.poll() is not None:
                    exited = name
                    break
            else:
                time.sleep(POLL_SECONDS)
        if exited is not None:
            print(
                f"all_in_one: {exited} exited with code {processes[exited].returncode}; "
                "stopping the others",
                file=sys.stderr,
            )
        _terminate(processes)
        _wait_for_all(processes, grace)
    finally:
        _terminate(processes)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return 0 if exited is None else 1


def main() -> None:
    sys.exit(run(first=first_steps(sys.argv[1:])))


if __name__ == "__main__":
    main()
