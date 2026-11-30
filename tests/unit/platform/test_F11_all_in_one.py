"""F11 (code agent's own tests): the launcher that runs the API, the worker, and the scheduler
in one container (`app/all_in_one.py`). The children are small Python scripts, not the app."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

from tests.support import REPO_ROOT

# A child that records SIGTERM in a file and exits `exit_code` once it gets it.
WELL_BEHAVED = """\
import signal, sys, time
signal.signal(signal.SIGTERM, lambda *_: (open(sys.argv[1], "w").write("term"), sys.exit(0)))
open(sys.argv[2], "w").write("started")
time.sleep(60)
"""
STUBBORN = """\
import signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(sys.argv[1], "w").write("started")
time.sleep(60)
"""
EXITS_AT_ONCE = "import sys; sys.exit(3)"

RUNNER = """\
import json, sys
from app.all_in_one import run
sys.exit(run({k: tuple(v) for k, v in json.loads(sys.argv[1]).items()}, grace=float(sys.argv[2])))
"""


def _launch(commands: dict[str, list[str]], grace: float = 5.0) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", RUNNER, json.dumps(commands), str(grace)],
        cwd=REPO_ROOT,
        text=True,
        stderr=subprocess.PIPE,
    )


def _wait_for_files(*paths: Path, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(path.exists() for path in paths):
            return
        time.sleep(0.05)
    raise AssertionError(f"not created in time: {[str(p) for p in paths if not p.exists()]}")


def test_F11_launcher_passes_sigterm_to_every_process_and_exits_0(tmp_path: Path) -> None:
    commands = {}
    for name in ("api", "worker", "scheduler"):
        commands[name] = [
            sys.executable,
            "-c",
            WELL_BEHAVED,
            str(tmp_path / f"{name}.term"),
            str(tmp_path / f"{name}.up"),
        ]
    launcher = _launch(commands)
    _wait_for_files(*(tmp_path / f"{name}.up" for name in commands))

    launcher.send_signal(signal.SIGTERM)

    assert launcher.wait(timeout=15) == 0
    for name in commands:
        assert (tmp_path / f"{name}.term").read_text() == "term", name


def test_F11_launcher_stops_the_others_and_exits_non_zero_when_one_process_exits(
    tmp_path: Path,
) -> None:
    commands = {
        "api": [sys.executable, "-c", EXITS_AT_ONCE],
        "worker": [
            sys.executable,
            "-c",
            WELL_BEHAVED,
            str(tmp_path / "worker.term"),
            str(tmp_path / "worker.up"),
        ],
    }
    launcher = _launch(commands)

    code = launcher.wait(timeout=15)

    assert code != 0
    err = launcher.stderr.read() if launcher.stderr else ""
    assert "api exited with code 3" in err
    # The worker may not have installed its handler yet when it was stopped; if it had started
    # it must have got the signal.
    if (tmp_path / "worker.up").exists():
        assert (tmp_path / "worker.term").read_text() == "term"


def test_F11_launcher_kills_a_process_that_ignores_sigterm_after_the_grace(
    tmp_path: Path,
) -> None:
    up = tmp_path / "stubborn.up"
    commands = {"api": [sys.executable, "-c", STUBBORN, str(up)]}
    launcher = _launch(commands, grace=1.0)
    _wait_for_files(up)

    started = time.monotonic()
    launcher.send_signal(signal.SIGTERM)

    assert launcher.wait(timeout=15) == 0
    assert 0.8 <= time.monotonic() - started < 10


RUNNER_FIRST = """\
import json, sys
from app.all_in_one import run
sys.exit(
    run(
        {k: tuple(v) for k, v in json.loads(sys.argv[1]).items()},
        grace=5.0,
        first=[tuple(c) for c in json.loads(sys.argv[2])],
    )
)
"""


def _launch_with_first(
    commands: dict[str, list[str]], first: list[list[str]]
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", RUNNER_FIRST, json.dumps(commands), json.dumps(first)],
        cwd=REPO_ROOT,
        text=True,
        stderr=subprocess.PIPE,
    )


def test_F11_launcher_starts_nothing_when_a_first_step_fails(tmp_path: Path) -> None:
    up = tmp_path / "api.up"
    commands = {
        "api": [sys.executable, "-c", WELL_BEHAVED, str(tmp_path / "api.term"), str(up)],
    }

    launcher = _launch_with_first(commands, [[sys.executable, "-c", "import sys; sys.exit(4)"]])

    assert launcher.wait(timeout=15) == 4
    err = launcher.stderr.read() if launcher.stderr else ""
    assert "exited with code 4" in err
    time.sleep(0.5)
    assert not up.exists()


def test_F11_launcher_starts_the_processes_after_the_first_steps_succeed(tmp_path: Path) -> None:
    done = tmp_path / "first.done"
    up = tmp_path / "api.up"
    commands = {
        "api": [sys.executable, "-c", WELL_BEHAVED, str(tmp_path / "api.term"), str(up)],
    }
    first = [[sys.executable, "-c", f"open({str(done)!r}, 'w').write('ok')"]]

    launcher = _launch_with_first(commands, first)
    _wait_for_files(up)

    assert done.read_text() == "ok"
    launcher.send_signal(signal.SIGTERM)
    assert launcher.wait(timeout=15) == 0


def test_F11_migrate_flag_runs_alembic_upgrade_head_first() -> None:
    from app.all_in_one import first_steps

    assert first_steps(["--migrate"]) == [(sys.executable, "-m", "alembic", "upgrade", "head")]
    assert first_steps([]) == []
