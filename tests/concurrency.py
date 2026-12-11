"""Runs a concurrency scenario in a subprocess against a file-based SQLite database.

pytest-django's in-memory test database does not make a second writer wait, so races are
exercised on a fresh, migrated file named by DJANGO_DB_PATH.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def run_scenario(name: str, tmp_path: Path, **params) -> dict:
    """Run `tests.concurrent_scenarios.<app>.<scenario>` and return the JSON it printed last."""
    env = {
        **os.environ,
        "DJANGO_DB_PATH": str(Path(tmp_path) / "db.sqlite3"),
        "DJANGO_SETTINGS_MODULE": "config.settings",
    }
    result = subprocess.run(
        [sys.executable, "-m", "tests.concurrent_runner", name, json.dumps(params)],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"scenario {name} exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines, f"scenario {name} printed nothing\nstderr:\n{result.stderr}"
    return json.loads(lines[-1])
