import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from tests.factories import make_org

BASE_DIR = Path(__file__).resolve().parent.parent

STEP_NULLABLE = ("tenancy", "0002_organization_slug_nullable")
STEP_FILL = ("tenancy", "0003_fill_organization_slug")


def manage(tmp_path, *args):
    env = {**os.environ, "DJANGO_DB_PATH": str(tmp_path / "empty.sqlite3")}
    return subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_migrate_on_an_empty_file_creates_the_token_and_tenancy_tables(tmp_path):
    result = manage(tmp_path, "migrate", "--noinput")
    assert result.returncode == 0, result.stderr

    with sqlite3.connect(tmp_path / "empty.sqlite3") as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"authtoken_token", "tenancy_organization", "tenancy_membership"} <= tables

    created = manage(
        tmp_path,
        "shell",
        "--no-imports",
        "-c",
        "from django.contrib.auth.models import User; "
        "from rest_framework.authtoken.models import Token; "
        "u = User.objects.create_user('t', password='pw'); "
        "print(len(Token.objects.create(user=u).key))",
    )
    assert created.returncode == 0, created.stderr
    assert created.stdout.strip() == "40"


def test_models_and_migrations_agree(tmp_path):
    result = manage(tmp_path, "makemigrations", "--check", "--dry-run")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "No changes detected" in result.stdout


def _migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    executor.loader.build_graph()
    return executor.loader.project_state(target).apps


@pytest.mark.django_db(transaction=True)
def test_slug_backfill_runs_forward_and_back():
    graph = MigrationExecutor(connection).loader.graph
    for node in (STEP_NULLABLE, STEP_FILL):
        assert node in graph.nodes, f"Add migration {node[0]}.{node[1]}"
    try:
        apps = _migrate(STEP_NULLABLE)
        old_org = apps.get_model("tenancy", "Organization")
        names = ["Acme Co", "Acme Co", "Acme-Co", "!!!"]
        ids = [old_org.objects.create(name=name).pk for name in names]
        assert set(old_org.objects.values_list("slug", flat=True)) == {None}

        filled_org = _migrate(STEP_FILL).get_model("tenancy", "Organization")
        slugs = [filled_org.objects.get(pk=pk).slug for pk in ids]
        assert slugs == ["acme-co", "acme-co-2", "acme-co-3", "org"]

        reverted_org = _migrate(STEP_NULLABLE).get_model("tenancy", "Organization")
        assert reverted_org.objects.count() == len(names)
        assert list(reverted_org.objects.values_list("slug", flat=True)) == [None] * len(names)
    finally:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db
def test_final_schema_enforces_unique_slugs():
    make_org(name="Acme", slug="acme")

    with pytest.raises(IntegrityError), transaction.atomic():
        make_org(name="Acme again", slug="acme")
