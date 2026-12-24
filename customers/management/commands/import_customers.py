"""`manage.py import_customers <slug> <file.csv> [--dry-run]`: import customers from a CSV."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from customers.csv_import import ImportRefused, import_customers
from tenancy.models import Organization


def read_text(path: str) -> str:
    """The file as text with its line ends kept, so errors name the right lines."""
    try:
        return Path(path).read_bytes().decode("utf-8")
    except OSError as exc:
        raise CommandError(f"Cannot read {path}: {exc.strerror}") from exc
    except UnicodeDecodeError as exc:
        raise CommandError(f"{path} is not UTF-8 text.") from exc


class Command(BaseCommand):
    help = "Import an organization's customers from a CSV with the header name,email."

    def add_arguments(self, parser):
        parser.add_argument("slug", help="The organization's slug.")
        parser.add_argument("file", help="The CSV file, in UTF-8.")
        parser.add_argument(
            "--dry-run", action="store_true", help="Check and count the rows, saving nothing."
        )

    def handle(self, *args, **options):
        organization = Organization.objects.filter(slug=options["slug"]).first()
        if organization is None:
            raise CommandError(f"Unknown organization: {options['slug']}")
        try:
            counts = import_customers(
                organization=organization,
                actor=None,
                text=read_text(options["file"]),
                dry_run=options["dry_run"],
            )
        except ImportRefused as exc:
            raise CommandError(f"Nothing was imported.\n{exc}") from exc
        self.stdout.write(" ".join(f"{name}={n}" for name, n in counts.as_dict().items()))
