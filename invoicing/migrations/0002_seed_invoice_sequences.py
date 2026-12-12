from django.db import migrations

NUMBER_PREFIX_LENGTH = len("INV-")


def highest_numbers(Invoice, alias):
    """Map each organization id to the highest numeric part of its invoice numbers."""
    highest = {}
    numbered = Invoice.objects.using(alias).filter(number__isnull=False)
    for organization_id, number in numbered.values_list("organization_id", "number"):
        value = int(number[NUMBER_PREFIX_LENGTH:])
        highest[organization_id] = max(value, highest.get(organization_id, 0))
    return highest


def seed_sequences(apps, schema_editor):
    alias = schema_editor.connection.alias
    Organization = apps.get_model("tenancy", "Organization")
    Invoice = apps.get_model("invoicing", "Invoice")
    InvoiceSequence = apps.get_model("invoicing", "InvoiceSequence")

    highest = highest_numbers(Invoice, alias)
    unsequenced = Organization.objects.using(alias).exclude(
        pk__in=InvoiceSequence.objects.using(alias).values("organization_id")
    )
    InvoiceSequence.objects.using(alias).bulk_create(
        InvoiceSequence(organization_id=pk, last_number=highest.get(pk, 0))
        for pk in unsequenced.order_by("pk").values_list("pk", flat=True)
    )


def remove_sequences(apps, schema_editor):
    InvoiceSequence = apps.get_model("invoicing", "InvoiceSequence")
    InvoiceSequence.objects.using(schema_editor.connection.alias).all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("invoicing", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_sequences, remove_sequences),
    ]
