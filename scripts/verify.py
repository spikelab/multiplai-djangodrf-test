"""Run the user flows in `verify/flows.yaml` against the real HTTP server.

    uv run python scripts/verify.py <flow-name>
    uv run python scripts/verify.py --all [--flows path/to/flows.yaml]

Each run makes a new temporary directory, migrates a fresh SQLite file in it,
seeds it with `manage.py seed_demo`, starts `manage.py runserver` on a free
port of 127.0.0.1 and runs the flows through the API. It prints one JSON line
per flow on stdout:

    {"flow": ..., "passed": ..., "step": ..., "expected": ..., "observed": ...}

`step` is the last step reached: the first one that failed, or the flow's last
step when it passed. Progress goes to stderr. The server is stopped and the
temporary directory removed when the run ends, also on Ctrl-C.

Exit codes: 0 when every flow run passed, 1 when one failed or the app could
not be started, 2 for an unknown flow name or a flows file that cannot be read,
130 on Ctrl-C.
"""

import argparse
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_FLOWS = BASE_DIR / "verify" / "flows.yaml"
READY_TIMEOUT_S = 30
REQUEST_TIMEOUT_S = 30
MISSING = "<missing>"


class FlowsError(Exception):
    """The flows file cannot be read or a requested flow is not in it."""


def log(message: str) -> None:
    print(f"verify: {message}", file=sys.stderr, flush=True)


def load_flows(path: Path) -> list[dict]:
    try:
        flows = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise FlowsError(f"cannot read {path}: {exc}") from exc
    if not isinstance(flows, list) or not all(isinstance(flow, dict) for flow in flows):
        raise FlowsError(f"{path} must hold a list of flows")
    for flow in flows:
        if not flow.get("name") or not flow.get("who") or not flow.get("steps"):
            raise FlowsError(f"{path}: every flow needs a name, who and steps")
    return flows


def select_flows(flows: list[dict], name: str | None) -> list[dict]:
    if name is None:
        return flows
    chosen = [flow for flow in flows if flow["name"] == name]
    if not chosen:
        known = ", ".join(flow["name"] for flow in flows)
        raise FlowsError(f"unknown flow {name!r}; known flows: {known}")
    return chosen


def lookup(data, dotted: str):
    """The value at a dotted key (`results.0.id`), or MISSING."""
    value = data
    for part in str(dotted).split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return MISSING
    return value


def substitute(value, variables: dict):
    """Fill `{var}` from saved values; a string that is exactly `{var}` keeps the value's type."""
    if isinstance(value, str):
        if value.startswith("{") and value.endswith("}") and value[1:-1] in variables:
            return variables[value[1:-1]]
        return value.format_map(variables)
    if isinstance(value, dict):
        return {key: substitute(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute(item, variables) for item in value]
    return value


def check_step(expect: dict, status: int, body) -> tuple[bool, dict]:
    observed: dict = {"status": status}
    passed = status == expect.get("status")
    expected_json = expect.get("json") or {}
    if expected_json:
        observed["json"] = {key: lookup(body, key) for key in expected_json}
        passed = passed and observed["json"] == expected_json
    present = expect.get("present") or []
    if present:
        observed["present"] = [key for key in present if lookup(body, key) not in (MISSING, None)]
        passed = passed and observed["present"] == list(present)
    return passed, observed


def run_flow(client: httpx.Client, flow: dict, tokens: dict[str, str]) -> dict:
    variables: dict = {}
    result: dict = {"flow": flow["name"], "passed": False, "step": None}
    for step in flow["steps"]:
        user = step.get("as", flow["who"])
        expect = step.get("expect") or {}
        result.update(step=step["name"], expected=expect, observed=None)
        try:
            path = substitute(step["path"], variables)
            body = substitute(step.get("json"), variables)
        except KeyError as exc:
            result["observed"] = {"error": f"no saved value for {exc}"}
            return result
        response = client.request(
            step["method"],
            path,
            json=body,
            headers={"Authorization": f"Token {tokens[user]}"},
        )
        try:
            data = response.json()
        except ValueError:
            data = None
        passed, observed = check_step(expect, response.status_code, data)
        result["observed"] = observed
        if not passed:
            return result
        missing = {}
        for var, key in (step.get("save") or {}).items():
            variables[var] = lookup(data, key)
            if variables[var] is MISSING:
                missing[var] = f"{key} is missing"
        if missing:
            # A later step must never send the placeholder as if it were a value.
            observed["save"] = missing
            return result
    result["passed"] = True
    return result


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def manage(args: list[str], env: dict) -> None:
    completed = subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    for line in (completed.stdout + completed.stderr).splitlines():
        log(line)
    if completed.returncode != 0:
        raise RuntimeError(f"manage.py {args[0]} exited {completed.returncode}")


def wait_until_ready(base_url: str, server: subprocess.Popen) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"the server exited {server.returncode} before it was ready")
        try:
            if httpx.get(f"{base_url}/api/health/", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"the server did not answer /api/health/ within {READY_TIMEOUT_S} s")


def stop(server: subprocess.Popen | None) -> None:
    if server is None or server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def run(flows: list[dict]) -> int:
    workdir = Path(tempfile.mkdtemp(prefix="verify-"))
    server = None
    server_log = None
    try:
        log(f"workdir {workdir}")
        password = secrets.token_urlsafe(16)
        env = {
            **os.environ,
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_DB_PATH": str(workdir / "db.sqlite3"),
            "DEMO_PASSWORD": password,
        }
        manage(["migrate", "--noinput", "-v", "0"], env)
        manage(["seed_demo"], env)

        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        server_log = (workdir / "server.log").open("w")
        server = subprocess.Popen(
            [sys.executable, "manage.py", "runserver", "--noreload", f"127.0.0.1:{port}"],
            cwd=BASE_DIR,
            env={key: value for key, value in env.items() if key != "DEMO_PASSWORD"},
            stdout=server_log,
            stderr=subprocess.STDOUT,
        )
        log(f"server pid {server.pid} on {base_url}")
        wait_until_ready(base_url, server)
        log("server ready")

        users = sorted(
            {flow["who"] for flow in flows}
            | {step["as"] for flow in flows for step in flow["steps"] if "as" in step}
        )
        all_passed = True
        with httpx.Client(base_url=base_url, timeout=REQUEST_TIMEOUT_S) as client:
            tokens = {}
            for user in users:
                response = client.post(
                    "/api/auth/token/", json={"username": user, "password": password}
                )
                if response.status_code != 200:
                    raise RuntimeError(f"no token for {user}: HTTP {response.status_code}")
                tokens[user] = response.json()["token"]
            for flow in flows:
                result = run_flow(client, flow, tokens)
                all_passed = all_passed and result["passed"]
                print(json.dumps(result), flush=True)
        return 0 if all_passed else 1
    except KeyboardInterrupt:
        log("interrupted")
        return 130
    except (RuntimeError, httpx.HTTPError) as exc:
        log(f"error: {exc}")
        if server_log is not None:
            server_log.flush()
            for line in (workdir / "server.log").read_text().splitlines()[-20:]:
                log(f"server: {line}")
        return 1
    finally:
        stop(server)
        if server_log is not None:
            server_log.close()
        shutil.rmtree(workdir, ignore_errors=True)
        log("stopped")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("flow", nargs="?", help="the name of one flow to run")
    target.add_argument("--all", action="store_true", help="run every flow")
    parser.add_argument("--flows", type=Path, default=DEFAULT_FLOWS, help="the flows file")
    args = parser.parse_args(argv)
    try:
        flows = select_flows(load_flows(args.flows), None if args.all else args.flow)
    except FlowsError as exc:
        log(str(exc))
        return 2
    return run(flows)


if __name__ == "__main__":
    sys.exit(main())
