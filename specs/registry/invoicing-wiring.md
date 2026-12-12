## ADDED Requirements

### Requirement: Invoicing and payments apps are installed and check clean
The apps `invoicing` and `payments` SHALL be in `INSTALLED_APPS` (R1). Their viewsets SHALL be on the tenant router (R11) and SHALL use the tenant base viewset (R20). `Invoice`, `LineItem`, `InvoiceSequence`, `Payment`, `Refund` and `CreditNote` SHALL each be registered in Django admin (R12). Together these SHALL raise no system-check message at `fail_level=WARNING`.

#### Scenario: System check stays clean
- **WHEN** `tests/test_smoke.py` runs the system check at `fail_level=WARNING` with both apps installed
- **THEN** the check reports no errors and no warnings

#### Scenario: Every new model is in admin
- **WHEN** a test inspects `django.contrib.admin.site._registry`
- **THEN** `Invoice`, `LineItem`, `InvoiceSequence`, `Payment`, `Refund` and `CreditNote` are all present

#### Scenario: Migrations agree with models
- **WHEN** the migrations check test (R25) runs `migrate` on an empty SQLite file and then `makemigrations --check --dry-run`
- **THEN** `migrate` completes, and `makemigrations` reports no changes for `invoicing` or `payments`

### Requirement: Routes for invoices and money records
Under `/api/orgs/<slug>/`, the tenant router SHALL expose these routes:
- `invoices/`, with the actions `invoices/<id>/finalize/`, `invoices/<id>/void/` and `invoices/<id>/mark-uncollectible/`
- `invoice-lines/`
- `payments/`
- `refunds/`
- `credit-notes/`

Each action is a `POST`.

#### Scenario: Routes resolve
- **WHEN** an admin of organization `acme` sends `GET` to each of `/api/orgs/acme/invoices/`, `/api/orgs/acme/invoice-lines/`, `/api/orgs/acme/payments/`, `/api/orgs/acme/refunds/` and `/api/orgs/acme/credit-notes/`
- **THEN** each response is 200 with a paginated JSON list

### Requirement: Test factories for invoicing records
`tests/factories.py` SHALL define one plain function for each of `Invoice`, `LineItem`, `Payment`, `Refund` and `CreditNote`. Each function SHALL save one valid row and return it. Callers can override any field through keyword arguments.

#### Scenario: Factories build valid rows
- **WHEN** a test calls each of the five factory functions with no arguments other than the parent objects it needs
- **THEN** each returns a saved instance whose `full_clean()` raises no error
