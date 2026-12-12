from django.db import migrations
from django.utils.text import slugify

SLUG_MAX_LENGTH = 50


def unique_slug(name, used):
    base = slugify(name) or "org"
    candidate, n = base[:SLUG_MAX_LENGTH], 2
    while candidate in used:
        suffix = f"-{n}"
        candidate = base[: SLUG_MAX_LENGTH - len(suffix)] + suffix
        n += 1
    return candidate


def fill_slugs(apps, schema_editor):
    Organization = apps.get_model("tenancy", "Organization")
    organizations = Organization.objects.using(schema_editor.connection.alias)
    used = set()
    for organization in organizations.order_by("id"):
        organization.slug = unique_slug(organization.name, used)
        used.add(organization.slug)
        organization.save(update_fields=["slug"])


def clear_slugs(apps, schema_editor):
    Organization = apps.get_model("tenancy", "Organization")
    Organization.objects.using(schema_editor.connection.alias).update(slug=None)


class Migration(migrations.Migration):

    dependencies = [
        ("tenancy", "0002_organization_slug_nullable"),
    ]

    operations = [
        migrations.RunPython(fill_slugs, clear_slugs),
    ]
