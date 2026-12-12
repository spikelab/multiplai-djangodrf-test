# Multi-tenant invoicing and subscriptions API (MLT-68)

## Why

`spikelab/multiplai-djangodrf-test` is a benchmark target. Review and build tools are run against changes to it. Today `main` holds only the bootstrap from PR #1 (merge `5a430c1`): settings, one `GET /api/health/` view, smoke tests and CI. Nothing in it exercises the code that makes real Django apps hard to review and build:

- tenant isolation and role checks
- money arithmetic and rounding
- state machines
- idempotent batch jobs
- data migrations

The benchmark needs a realistic app that is itself correct and well tested, so that any defect found later belongs to the change under test and not to the target. This change supplies that app. It must work inside the container's limits: SQLite only, no Docker, no database server, no network services and no outbound HTTP.

## What Changes

The repository gains a backend-only invoicing and subscriptions API. With a token, a client can do the following inside one organization:

- **Organizations and memberships.** Each organization has four roles: owner, admin, member and viewer. Every tenant endpoint sits under `/api/orgs/<slug>/`.
- **Access rules.**
  - A request for an organization the caller does not belong to gets 404.
  - An organization always keeps at least one owner.
  - Members are added by existing username and take effect at once. There is no signup and no invite step. User accounts are created only through Django admin or `createsuperuser`.
- **Organization settings.** There are two, `name` and `payment_terms_days`. Any member can read them; only an owner can change them. The slug cannot be changed through the API.
- **Customers and catalogue.**
  - Customers can be archived.
  - Each product has prices. A price is immutable once created and can only be deactivated.
- **Invoices.**
  - Invoices move through draft → open → paid, void or uncollectible.
  - Line totals use `Decimal` with half-up rounding in integer minor units.
  - Each organization numbers its own invoices, with no gaps reused.
  - The server sets `issued_at` and `due_at` when an invoice is finalized.
- **Money movements.**
  - Payments can be partial or full.
  - Refunds are limited only by the payment they refund.
  - Credit notes are allowed on open invoices.
  - Every limit check runs under a row lock inside a transaction.
- **Subscriptions.**
  - Subscriptions run on calendar-month periods from an anchor day.
  - A price change takes effect at the next billed period, with no proration.
  - Cancellation can be immediate or at period end.
  - `manage.py run_billing [--now]` bills each period exactly once, catches up missed periods, and is safe to stop and rerun (Stop and resume rows S1–S5).
- **Audit trail.** Every state change, money movement and membership change is recorded. Only admins and owners can read the trail.
- **Webhooks.**
  - Webhook endpoints and delivery records are stored, including retry state with exponential backoff and redelivery.
  - Nothing is ever sent.
  - Only admins and owners can see them.
- **Migrations.** Two hand-written data migrations are included: backfilling `Organization.slug` and seeding `InvoiceSequence`. Each has a reverse function and tests.

The API becomes token-only and JSON-only (defaults of Q1 and Q2). Django admin registers every model and stays an unscoped operator tool (default of Q11).

**Goals**

- Give the benchmark a correct, well-tested Django + DRF app of at least 3,000 lines of app code, with tests and migrations not counted, and no padding.
- Make cross-organization access impossible through the API and enforce every row of the role table.
- Make money results exact and repeatable: no `float`, and one currency per invoice.
- Make `run_billing` produce the same invoices whether it runs once, runs twice, or is killed and resumed.
- Keep `main` green after every PR if the work is split into components A–D.

**Non-Goals**

- Any frontend or HTML beyond Django admin, including the DRF browsable API.
- Real payment providers, email, PDF invoices, currency conversion, or tax rules by jurisdiction.
- Outbound HTTP of any kind, including sending webhooks.
- Celery, Redis, Postgres, Docker, or any new runtime dependency.
- User signup, pending invites, restarting canceled subscriptions, and proration.
- Resume behaviour beyond the Stop and resume table.
- Adding scope to reach 3,000 lines. If an honest build falls short, the work stops and reports the `cloc` count.

## Impact

- **`config/settings.py`**
  - `INSTALLED_APPS` gains `rest_framework.authtoken` and the apps `tenancy`, `customers`, `catalog`, `invoicing`, `payments`, `subscriptions`, `audit` and `webhooks`.
  - `REST_FRAMEWORK` today sets only `IsAuthenticated` and `DjangoFilterBackend`. It gains page-number pagination (50 per page), token-only authentication and a JSON-only renderer.
  - Leaving authentication unset today means DRF falls back to Session and Basic auth. Leaving renderers unset means the browsable HTML API is served.
  - `DATABASES` (SQLite), `TIME_ZONE = UTC`, `USE_TZ = True` and `MIDDLEWARE` are unchanged. Admin still needs session and CSRF.
- **`config/urls.py`** routes only `admin/` and `api/health/` today. It gains `POST /api/auth/token/` and every tenant route under `/api/orgs/<slug>/`. `GET /api/health/` and its `AllowAny` view in `config/views.py` are unchanged.
- **User model.** The default `django.contrib.auth` User is kept. `AUTH_USER_MODEL` is not overridden.
- **Django admin.** Admin currently registers only User and Group. Every new model will be registered, and admin shows all organizations without tenant scoping.
- **Tests.**
  - `tests/test_smoke.py` runs the system check at `fail_level=WARNING`, so every new app, model and admin registration must check clean.
  - The health test must keep passing.
  - New tests go in `tests/` by app, with plain-function factories in `tests/factories.py`.
- **CI.** `.github/workflows/ci.yml` stays as it is: `ruff`, `manage.py check`, `pytest`. `migrate` on an empty SQLite file and `makemigrations --check --dry-run` are enforced through a pytest test instead (default of Q7).
- **`pyproject.toml`.**
  - Runtime dependencies stay `Django` 5.2, `djangorestframework` 3.18 and `django-filter`. `rest_framework.authtoken` ships with `djangorestframework`.
  - `pytest-django` already uses `config.settings` with `testpaths = tests`.
  - `ruff` excludes `migrations/`, so the two hand-written data migrations are not linted.
- **Tooling.** Builds and checks run with `uv`. `manage.py` gains the `run_billing` command.
- **New tables.** The change adds new tables only. There is no existing data to migrate on `main`.
