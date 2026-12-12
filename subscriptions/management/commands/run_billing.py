"""`manage.py run_billing [--now <ISO datetime>]`: bill every due subscription period."""

from datetime import UTC, datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from subscriptions import billing


def parse_now(raw: str) -> datetime:
    """Read `raw` as an aware UTC datetime; a value with no offset is UTC."""
    try:
        value = parse_datetime(raw)
    except ValueError:
        value = None
    if value is None:
        raise CommandError(f"Invalid --now value: {raw}")
    if timezone.is_naive(value):
        return timezone.make_aware(value, UTC)
    return value.astimezone(UTC)


class Command(BaseCommand):
    help = "Bill every due subscription period, catching up missed periods."

    def add_arguments(self, parser):
        parser.add_argument(
            "--now", help="ISO 8601 datetime to bill against (default: the current time)."
        )

    def handle(self, *args, **options):
        raw = options["now"]
        now = parse_now(raw) if raw is not None else timezone.now()
        summary = billing.run(now=now, stdout=self.stdout, stderr=self.stderr)
        self.stdout.write(summary.line())
