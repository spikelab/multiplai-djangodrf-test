"""The CSV import of customers, shared by the API action and `manage.py import_customers`."""

import csv
import io
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field

from django.db import transaction
from rest_framework.exceptions import ValidationError

from customers.models import Customer
from customers.serializers import CustomerSerializer
from tenancy import hooks, locking
from tenancy.guard import recheck_caller
from tenancy.models import Organization
from tenancy.roles import Role

HEADER = ["name", "email"]
WRITE_BATCH_SIZE = 500

BAD_HEADER = "The first line must be the header name,email."
BAD_COLUMNS = "Expected 2 columns (name,email), found {found}."
REPEATED_EMAIL = "email: This email is already on line {line}."
ARCHIVED_EMAIL = "email: The customer with this email is archived."


class ImportRefused(Exception):
    """The file has invalid rows, so nothing was saved. `errors` has one entry per bad row."""

    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("\n".join(f"line {e['line']}: {e['message']}" for e in errors))


@dataclass
class ImportCounts:
    created: int = 0
    updated: int = 0
    unchanged: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass
class _Row:
    """One row of the file. `email` stays empty when the row has no valid one."""

    line: int
    name: str = ""
    email: str = ""
    problems: list[str] = field(default_factory=list)


def _email_key(email: str) -> str:
    return email.lower()


def _records(text: str) -> Iterator[tuple[int, list[str] | None, str]]:
    """Each CSV record as `(first line, cells, "")`, ending with `(line, None, problem)` when
    the text stops being readable as CSV."""
    # newline="" keeps the line ends as sent, so quoted cells and line numbers stay exact.
    lines = io.StringIO(text, newline="")
    # Strict, so that a stray quote is an error instead of swallowing the rows after it.
    reader = csv.reader(lines, strict=True)
    while True:
        line = reader.line_num + 1
        try:
            cells = next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            yield line, None, f"Not readable as CSV: {exc}."
            return
        yield line, cells, ""


def _parse(text: str) -> list[_Row]:
    """The file's rows with every problem that can be found without the database."""
    # Spreadsheets start a UTF-8 file with a byte order mark, which is not part of the header.
    records = _records(text.removeprefix("\ufeff"))
    _, header, _ = next(records, (1, None, ""))
    if header != HEADER:
        return [_Row(line=1, problems=[BAD_HEADER])]

    # The same field rules as creating a customer through the API.
    serializer = CustomerSerializer()
    first_line_of: dict[str, int] = {}
    rows = []
    for line, cells, unreadable in records:
        if cells is None:
            rows.append(_Row(line=line, problems=[unreadable]))
            continue
        if not cells:
            continue  # a blank line
        if len(cells) != len(HEADER):
            problem = BAD_COLUMNS.format(found=len(cells))
            rows.append(_Row(line=line, problems=[problem]))
            continue

        row = _Row(line=line, name=cells[0].strip(), email=cells[1].strip())
        try:
            serializer.run_validation({"name": row.name, "email": row.email})
        except ValidationError as exc:
            row.problems = [f"{name}: {' '.join(details)}" for name, details in exc.detail.items()]
            if "email" in exc.detail:
                row.email = ""
        if row.email:
            earlier = first_line_of.setdefault(_email_key(row.email), line)
            if earlier != line:
                row.problems.append(REPEATED_EMAIL.format(line=earlier))
        rows.append(row)
    return rows


def import_customers(
    *, organization: Organization, actor, text: str, dry_run: bool = False
) -> ImportCounts:
    """Create or rename the organization's customers from CSV `text`, all rows or none.

    Rows match customers by email regardless of case, and a match keeps its stored email.
    Raises `ImportRefused` when any row is invalid. `actor` is the API caller, whose role is
    checked again under the lock, or `None` for an operator at the command line. With
    `dry_run` everything is checked and counted, and nothing is saved.
    """
    rows = _parse(text)
    hooks.before_transaction("customers.import_customers", organization_id=organization.pk)
    with transaction.atomic():
        locking.lock_row(Organization, organization.pk)
        if actor is not None:
            recheck_caller(organization_id=organization.pk, user=actor, min_role=Role.MEMBER)

        customers = Customer.objects.filter(organization=organization)
        existing = {_email_key(customer.email): customer for customer in customers}
        counts = ImportCounts()
        to_create, to_update = [], []
        for row in rows:
            customer = existing.get(_email_key(row.email))
            if customer is None:
                to_create.append(
                    Customer(organization=organization, name=row.name, email=row.email)
                )
                counts.created += 1
            elif customer.archived_at is not None:
                customer.archived_at = None
                counts.updated += 1
            elif customer.name != row.name:
                customer.name = row.name
                to_update.append(customer)
                counts.updated += 1
            else:
                counts.unchanged += 1

        errors = [
            {"line": row.line, "message": " ".join(row.problems)} for row in rows if row.problems
        ]
        if errors:
            raise ImportRefused(errors)
        if not dry_run:
            Customer.objects.bulk_update(to_update, ["name"], batch_size=WRITE_BATCH_SIZE)
            Customer.objects.bulk_create(
                to_create, batch_size=WRITE_BATCH_SIZE, ignore_conflicts=True
            )
    return counts
