import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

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


def test_migrate_on_an_empty_file_creates_the_subscription_table_and_invoice_link(tmp_path):
    result = manage(tmp_path, "migrate", "--noinput")
    assert result.returncode == 0, result.stderr

    with sqlite3.connect(tmp_path / "empty.sqlite3") as db:
        schema = {
            name: sql or ""
            for name, sql in db.execute(
                "SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
        }
        invoice_columns = {row[1] for row in db.execute("PRAGMA table_info(invoicing_invoice)")}
        applied = set(db.execute("SELECT app, name FROM django_migrations"))
    assert "subscriptions_subscription" in schema
    assert "subscription_id" in invoice_columns
    assert {
        ("subscriptions", "0001_initial"),
        ("invoicing", "0003_invoice_subscription"),
    } <= applied
    assert "subscription_due_idx" in schema
    assert "subscription_anchor_day_1_31" in schema["subscriptions_subscription"]
    assert any("invoice_one_per_subscription_period" in sql for sql in schema.values())

    graph = MigrationLoader(None, ignore_no_migrations=True).graph
    assert set(graph.node_map[("subscriptions", "0001_initial")].parents) >= {
        graph.node_map[("tenancy", "0004_organization_slug_unique")],
        graph.node_map[("customers", "0001_initial")],
        graph.node_map[("catalog", "0001_initial")],
    }
    assert set(graph.node_map[("invoicing", "0003_invoice_subscription")].parents) >= {
        graph.node_map[("invoicing", "0002_seed_invoice_sequences")],
        graph.node_map[("subscriptions", "0001_initial")],
    }


def test_migrate_on_an_empty_file_creates_the_webhook_tables(tmp_path):
    result = manage(tmp_path, "migrate", "--noinput")
    assert result.returncode == 0, result.stderr

    with sqlite3.connect(tmp_path / "empty.sqlite3") as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        applied = set(db.execute("SELECT app, name FROM django_migrations"))
    assert {"webhooks_webhookendpoint", "webhooks_webhookdelivery"} <= tables
    assert ("webhooks", "0001_initial") in applied

    graph = MigrationLoader(None, ignore_no_migrations=True).graph
    assert graph.node_map[("tenancy", "0004_organization_slug_unique")] in set(
        graph.node_map[("webhooks", "0001_initial")].parents
    )


STEPS_BEFORE_UPPER_BOUNDS = [
    ("tenancy", "0005_payment_terms_days_max"),
    ("catalog", "0001_initial"),
]


@pytest.mark.django_db(transaction=True)
def test_upper_bound_migrations_bring_existing_rows_within_the_limits():
    # Rows stored before the CHECK constraints existed must not stop `migrate`.
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(STEPS_BEFORE_UPPER_BOUNDS)
        executor.loader.build_graph()
        apps = executor.loader.project_state(STEPS_BEFORE_UPPER_BOUNDS).apps
        old_org = apps.get_model("tenancy", "Organization")
        old_product = apps.get_model("catalog", "Product")
        old_price = apps.get_model("catalog", "Price")
        org = old_org.objects.create(name="Acme", slug="acme", payment_terms_days=40000)
        kept = old_org.objects.create(name="Beta", slug="beta", payment_terms_days=14)
        product = old_product.objects.create(organization=org, name="Plan")
        common = {"organization": org, "product": product, "currency": "USD", "unit_amount": 1}
        yearly = old_price.objects.create(
            type="recurring", interval="year", interval_count=8000, **common
        )
        monthly = old_price.objects.create(
            type="recurring", interval="month", interval_count=5000, **common
        )
        short = old_price.objects.create(
            type="recurring", interval="month", interval_count=3, **common
        )

        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())

        from catalog.models import Price
        from tenancy.models import Organization

        terms = dict(Organization.objects.values_list("pk", "payment_terms_days"))
        assert terms == {org.pk: 36500, kept.pk: 14}
        counts = dict(Price.objects.values_list("pk", "interval_count"))
        assert counts == {yearly.pk: 100, monthly.pk: 1200, short.pk: 3}
    finally:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
