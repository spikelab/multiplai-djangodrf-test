import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = ("invoicing", "0001_initial")
SEED = ("invoicing", "0002_seed_invoice_sequences")


def _migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    executor.loader.build_graph()
    return executor.loader.project_state(target).apps


def _invoice(apps, org, customer, number):
    invoice_model = apps.get_model("invoicing", "Invoice")
    return invoice_model.objects.create(
        organization=org, customer=customer, currency="EUR", number=number
    )


@pytest.mark.django_db(transaction=True)
def test_seed_migration_creates_missing_sequences_and_reverses():
    graph = MigrationExecutor(connection).loader.graph
    assert SEED in graph.nodes, f"Add migration {SEED[0]}.{SEED[1]}"
    try:
        apps = _migrate(BEFORE)
        org_model = apps.get_model("tenancy", "Organization")
        customer_model = apps.get_model("customers", "Customer")
        sequence_model = apps.get_model("invoicing", "InvoiceSequence")

        orgs = {}
        customers = {}
        for slug in ("acme", "beta", "gamma"):
            orgs[slug] = org_model.objects.create(name=slug.title(), slug=slug)
            customers[slug] = customer_model.objects.create(
                organization=orgs[slug], name=f"{slug} customer", email=f"x@{slug}.test"
            )

        # INV-000007 is inserted first so "latest row" and "max number" differ;
        # the draft has a null number, which must be skipped.
        acme_numbers = ["INV-000007", "INV-000001", None]
        acme_ids = [
            _invoice(apps, orgs["acme"], customers["acme"], n).pk for n in acme_numbers
        ]
        # gamma's stored value differs from what its invoices would give, so a
        # recomputed or overwritten row is detected.
        gamma_invoice = _invoice(apps, orgs["gamma"], customers["gamma"], "INV-000003")
        gamma_seq = sequence_model.objects.create(organization=orgs["gamma"], last_number=42)
        gamma_before = (gamma_seq.pk, gamma_seq.organization_id, gamma_seq.last_number)

        seeded = _migrate(SEED).get_model("invoicing", "InvoiceSequence")
        acme_rows = list(seeded.objects.filter(organization_id=orgs["acme"].pk))
        beta_rows = list(seeded.objects.filter(organization_id=orgs["beta"].pk))
        gamma_rows = list(seeded.objects.filter(organization_id=orgs["gamma"].pk))
        assert [r.last_number for r in acme_rows] == [7]
        assert [r.last_number for r in beta_rows] == [0]
        assert [(r.pk, r.organization_id, r.last_number) for r in gamma_rows] == [gamma_before]
        assert seeded.objects.count() == 3

        reverted = _migrate(BEFORE)
        assert reverted.get_model("invoicing", "InvoiceSequence").objects.count() == 0
        invoice_model = reverted.get_model("invoicing", "Invoice")
        assert [invoice_model.objects.get(pk=pk).number for pk in acme_ids] == acme_numbers
        assert invoice_model.objects.get(pk=gamma_invoice.pk).number == "INV-000003"
        assert invoice_model.objects.count() == 4
    finally:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
