"""scripts/verify.py and the seed_demo command it runs against.

Rows S1, S3 and S4 are the stop-and-resume states of the verify command's plan.
"""

import json
import os
import secrets
import signal
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.authtoken.models import Token

from audit.models import AuditLog
from catalog.models import Price, Product
from customers.models import Customer
from tenancy.models import Membership, Organization

BASE_DIR = Path(__file__).resolve().parent.parent
VERIFY = BASE_DIR / "scripts" / "verify.py"
FLOWS = BASE_DIR / "verify" / "flows.yaml"


def run_verify(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(VERIFY), *args],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        timeout=180,
    )


def result_lines(stdout: str) -> list[dict]:
    return [json.loads(line) for line in stdout.splitlines() if line.strip()]


def test_s4_all_flows_pass_and_a_second_run_prints_the_same_results():
    flow_names = [flow["name"] for flow in yaml.safe_load(FLOWS.read_text())]
    assert len(flow_names) >= 6

    first = run_verify("--all")
    second = run_verify("--all")

    assert first.returncode == 0, first.stderr
    results = result_lines(first.stdout)
    assert [result["flow"] for result in results] == flow_names
    assert all(result["passed"] for result in results)
    assert second.returncode == 0, second.stderr
    assert result_lines(second.stdout) == results


def test_a_changed_expected_value_fails_and_names_the_flow_and_step(tmp_path):
    flows = yaml.safe_load(FLOWS.read_text())
    flow = next(f for f in flows if f["name"] == "member-partial-payment-admin-refund")
    step = next(s for s in flow["steps"] if s["name"] == "read-invoice")
    step["expect"]["json"]["amount_due"] = 6001
    broken = tmp_path / "flows.yaml"
    broken.write_text(yaml.safe_dump(flows, sort_keys=False))

    completed = run_verify("--flows", str(broken), "--all")

    assert completed.returncode == 1
    failed = [result for result in result_lines(completed.stdout) if not result["passed"]]
    assert len(failed) == 1
    assert failed[0]["flow"] == "member-partial-payment-admin-refund"
    assert failed[0]["step"] == "read-invoice"
    assert failed[0]["expected"]["json"]["amount_due"] == 6001
    assert failed[0]["observed"]["json"]["amount_due"] == 6000


def test_a_value_missing_from_the_response_fails_the_step_that_saves_it(tmp_path):
    flows = yaml.safe_load(FLOWS.read_text())
    flow = next(f for f in flows if f["name"] == "void-paid-invoice-refused")
    step = next(s for s in flow["steps"] if s["name"] == "create-draft")
    step["save"] = {"invoice": "no_such_key"}
    broken = tmp_path / "flows.yaml"
    broken.write_text(yaml.safe_dump([flow], sort_keys=False))

    completed = run_verify("--flows", str(broken), "--all")

    assert completed.returncode == 1
    [result] = result_lines(completed.stdout)
    assert result["passed"] is False
    assert result["step"] == "create-draft"
    assert result["observed"]["save"] == {"invoice": "no_such_key is missing"}


def test_an_unknown_flow_name_exits_2():
    completed = run_verify("no-such-flow")

    assert completed.returncode == 2
    assert completed.stdout == ""
    assert "unknown flow 'no-such-flow'" in completed.stderr


def test_s1_ctrl_c_stops_the_server_and_removes_the_temp_dir():
    process = subprocess.Popen(
        [sys.executable, str(VERIFY), "--all"],
        cwd=BASE_DIR,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    workdir = server_pid = None
    try:
        for line in process.stderr:
            if line.startswith("verify: workdir "):
                workdir = Path(line.removeprefix("verify: workdir ").strip())
            if line.startswith("verify: server pid "):
                server_pid = int(line.split()[3])
                process.send_signal(signal.SIGINT)
                break
        process.wait(timeout=60)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()

    assert workdir is not None and server_pid is not None
    assert process.returncode == 130
    assert not workdir.exists()
    with pytest.raises(ProcessLookupError):
        os.kill(server_pid, 0)


SEEDED_MODELS = (get_user_model(), Organization, Membership, Token, Customer, Product, Price)


@pytest.mark.django_db
def test_s3_seed_demo_twice_creates_nothing_new(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", secrets.token_urlsafe(16))
    call_command("seed_demo")
    counts = {model.__name__: model.objects.count() for model in SEEDED_MODELS}

    call_command("seed_demo")

    assert {model.__name__: model.objects.count() for model in SEEDED_MODELS} == counts
    assert AuditLog.objects.filter(action="membership.created").count() == 5
    assert counts == {
        "User": 5,
        "Organization": 2,
        "Membership": 5,
        "Token": 5,
        "Customer": 1,
        "Product": 1,
        "Price": 2,
    }
