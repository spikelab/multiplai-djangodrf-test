# Interview

## Ticket

# Ticket MLT-68

Source: https://app.plane.so/multiplai/browse/MLT-68/
<untrusted-content source="https://app.plane.so/multiplai/browse/MLT-68/">
```text
MLT-68  Multi-tenant invoicing and subscriptions API
state    : Planning
priority : none
assignees: -
labels   : -
target   : -
uuid     : ca3d54b7-a777-4235-adf2-66bfb752de36

--- description ---
Context
  - The repo. https://github.com/spikelab/multiplai-djangodrf-test, cloned at PROJECTS/multiplai-djangodrf-test in the workspace. main holds only the bootstrap (PR #1, merge 5a430c1): Django 5.2.20, DRF 3.18.3, django-filter 26.2, settings in config/settings.py (SQLite, IsAuthenticated as DRF's default permission, DjangoFilterBackend as the default filter backend), GET /api/health/ in config/views.py, smoke tests in tests/test_smoke.py, specs/config.yaml (tdd.test_command: uv run pytest -q, Django stack), CI in .github/workflows/ci.yml.
  - What the repo is for. It is a benchmark target: review and build tools are run on changes to it (README). That needs an app with the kinds of code real Django apps have: tenancy and permissions, money arithmetic, state machines, idempotent batch jobs, data migrations. The app must itself be correct and well tested; nothing in it is deliberately wrong.
  - Constraints from the environment. It runs in a container with no Docker, no database server and no network services. SQLite only. No Celery, Redis or Postgres. No outbound HTTP anywhere in the app.
Outcome
An API client with a token can, inside one organization: manage customers, products and prices; draft, finalize, pay, void or write off invoices; record partial and full payments, refunds and credit notes; create subscriptions that run_billing invoices once per billing period, however often it runs; read an audit trail of every state change; and see outbound webhook delivery records with their retry state. A user of one organization can never read or change another organization's data, and each role can do only what its row in the role table below allows.
Full plan attached.

```
</untrusted-content>

## Context: plan-djangodrf-invoicing-domain-2026-12-10.md

# Plan: multi-tenant invoicing and subscriptions API

> File: plan-djangodrf-invoicing-domain-2026-12-10.md · Date: 2026-12-10

**Objective** — `spikelab/multiplai-djangodrf-test` `main` holds a working multi-tenant invoicing and subscriptions API in Django + DRF, about 3,000–5,000 lines of app code plus tests, with every check passing from a fresh clone.

## Context

- **The repo.** `https://github.com/spikelab/multiplai-djangodrf-test`, cloned at `PROJECTS/multiplai-djangodrf-test` in the workspace. `main` holds only the bootstrap (PR #1, merge `5a430c1`): Django 5.2.20, DRF 3.18.3, django-filter 26.2, settings in `config/settings.py` (SQLite, `IsAuthenticated` as DRF's default permission, `DjangoFilterBackend` as the default filter backend), `GET /api/health/` in `config/views.py`, smoke tests in `tests/test_smoke.py`, `specs/config.yaml` (`tdd.test_command: uv run pytest -q`, Django stack), CI in `.github/workflows/ci.yml`.
- **What the repo is for.** It is a benchmark target: review and build tools are run on changes to it (README). That needs an app with the kinds of code real Django apps have: tenancy and permissions, money arithmetic, state machines, idempotent batch jobs, data migrations. The app must itself be correct and well tested; nothing in it is deliberately wrong.
- **Constraints from the environment.** It runs in a container with no Docker, no database server and no network services. SQLite only. No Celery, Redis or Postgres. No outbound HTTP anywhere in the app.

## Outcome

An API client with a token can, inside one organization: manage customers, products and prices; draft, finalize, pay, void or write off invoices; record partial and full payments, refunds and credit notes; create subscriptions that `run_billing` invoices once per billing period, however often it runs; read an audit trail of every state change; and see outbound webhook delivery records with their retry state. A user of one organization can never read or change another organization's data, and each role can do only what its row in the role table below allows.

## Work items

One change, built by pm-spec and buildme. pm-spec may split it into components (suggested split at the end of this section); each component is its own PR.

1. **Tenancy and roles** (app `tenancy`).
   - `Organization` (name, slug unique, created_at). `Membership` (user, organization, role, unique per user and organization). Roles: `owner`, `admin`, `member`, `viewer`.
   - The organization is chosen by URL: every tenant endpoint lives under `/api/orgs/<org_slug>/`. A request for an organization the user is not a member of gets 404 (not 403), so slugs of other organizations are not revealed.
   - One base viewset (or mixin) resolves the organization and membership once per request, and every tenant queryset is filtered by it. No tenant endpoint builds its own unscoped queryset.
   - Role table (what each role may do; each role can also do everything of the roles below it):

     | Role | May |
     |---|---|
     | viewer | read everything in the organization |
     | member | create and edit customers; create and edit draft invoices and their lines; record payments |
     | admin | products and prices; finalize, void and mark invoices uncollectible; refunds; credit notes; subscriptions; webhook endpoints; invite and remove members and viewers, change their roles |
     | owner | everything; add and remove admins; the organization's settings |

   - An organization always keeps at least one owner: removing or demoting the last owner is refused with 400.
   - Token auth with DRF's `rest_framework.authtoken`; `POST /api/auth/token/` takes username and password and returns the token. Session auth stays off for the API.
2. **Customers and catalogue** (apps `customers`, `catalog`).
   - `Customer` (organization, name, email, archived_at). Email unique per organization, compared case-insensitively. Archiving sets `archived_at`; archived customers are left out of lists unless `?include_archived=true`, and cannot get new invoices or subscriptions (400).
   - `Product` (organization, name, active). `Price` (product, currency as a 3-letter ISO code stored upper case, `unit_amount` as an integer in minor units, `type` one-off or recurring, and for recurring: `interval` month or year and `interval_count` ≥ 1, active). Prices are never edited after creation, only deactivated; a change of amount is a new price.
3. **Invoices** (app `invoicing`).
   - `Invoice` (organization, customer, optional subscription, number, currency, status, `discount_percent` as `Decimal` 0–100, issued_at, due_at, period_start and period_end for subscription invoices). `LineItem` (invoice, description, quantity ≥ 1, `unit_amount` in minor units, optional price, `tax_rate` as a `Decimal` percent 0–100).
   - **Money rules.** Every amount is an integer in minor units. Every computed amount uses `Decimal` and rounds half up to a whole minor unit, per line: line subtotal = quantity × unit_amount; line discount = round(line subtotal × discount_percent / 100); line tax = round((line subtotal − line discount) × tax_rate / 100). Invoice subtotal, discount, tax and total are the sums of the lines. `float` is never used for money. All lines and payments of an invoice share its currency.
   - **States.** `draft → open` (finalize), `open → paid`, `open → void`, `open → uncollectible`, `uncollectible → paid`, `uncollectible → void`. Every other transition is refused with 409. Only draft invoices can have lines added, edited or removed, or be deleted. Finalizing an invoice with no lines is refused (400).
   - **Numbering.** Finalize assigns the next number of the organization (`INV-000001`, …) from a per-organization `InvoiceSequence` row, read with `select_for_update` inside the same transaction as the state change. Numbers are unique per organization and never reused.
   - `amount_paid`, `amount_credited`, `amount_refunded` and `amount_due` are exposed read-only. `amount_due` = total − paid − credited. A refund does not change `amount_due` and never reopens a paid invoice.
4. **Money movements** (app `payments`).
   - `Payment` (invoice, amount > 0, method, received_at). Only on `open` or `uncollectible` invoices, and never more than `amount_due` (400). When `amount_due` reaches 0 the invoice becomes `paid` in the same transaction.
   - `Refund` (payment, amount > 0, reason). The sum of a payment's refunds never exceeds the payment's amount (400).
   - `CreditNote` (invoice, amount > 0, reason). Only on `open` invoices, never more than `amount_due`; when it brings `amount_due` to 0 the invoice becomes `paid`.
   - Every balance or state change locks the invoice row (`select_for_update`) inside `transaction.atomic`, so two concurrent requests cannot both pass a limit check. SQLite ignores the lock; the code is written as it would be for a database that honours it.
5. **Subscriptions and billing** (app `subscriptions`).
   - `Subscription` (organization, customer, recurring price, status `active` / `canceled`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `billing_anchor_day`). Creating one sets the first period from its start time and creates and finalizes the first period's invoice.
   - **Periods.** Monthly and yearly periods move by calendar months from the anchor day; a day the month lacks becomes that month's last day (anchor 31 → 28 or 29 February → 31 March). All datetimes are timezone-aware UTC.
   - **`manage.py run_billing [--now <ISO datetime>]`.** For each active subscription whose `current_period_end` ≤ now: if `cancel_at_period_end`, set `canceled` and bill nothing; otherwise create and finalize an invoice for the next period at the subscription's current price, then advance the period. A subscription several periods behind gets one invoice per missed period. Each subscription period is one transaction. A unique constraint on (subscription, period_start) of `Invoice` makes a second invoice for the same period impossible; a run that hits it skips that period and goes on. Running the command twice in a row creates no second invoice. It prints one summary line: subscriptions billed, invoices created, canceled, skipped.
6. **History** (app `audit`). `AuditLog` (organization, actor or null for a command, action, object type, object id, from_state, to_state, data JSON, created_at), written in the same transaction as every state change of an invoice or subscription, every payment, refund and credit note, and every membership change. `GET /api/orgs/<slug>/audit-log/` lists it, newest first, for admins and owners, filterable by object type and id. Rows are never edited or deleted through the API.
7. **Webhooks, stored only** (app `webhooks`). `WebhookEndpoint` (organization, url, event types, active, signing secret generated on creation and shown only once in the create response). `WebhookDelivery` (endpoint, event type, payload JSON, status `pending` / `succeeded` / `failed`, attempts, next_attempt_at, last_error). Each audited event creates one pending delivery per active endpoint subscribed to its type. A function `record_attempt(delivery, ok, error)` sets the result and, on failure, schedules the next attempt with exponential backoff (1, 2, 4, 8, 16 minutes); after 5 failed attempts the delivery is `failed`. The app sends no HTTP: there is no sender, and tests call `record_attempt` directly. An admin can redeliver a failed delivery, which resets it to pending with attempts at 0.
8. **API surface.** DRF viewsets for every model above under `/api/orgs/<slug>/`, with actions for state changes (`POST …/invoices/<id>/finalize/`, `/void/`, `/mark-uncollectible/`, `…/subscriptions/<id>/cancel/`, `…/webhook-deliveries/<id>/redeliver/`). Filtering with django-filter (invoices by status, customer and issued date range; customers by email and archived; payments by invoice). Page-number pagination, 50 per page, set in `REST_FRAMEWORK`. Serializers mark every computed or server-set field read-only (organization, number, status, totals, amounts paid, timestamps). List endpoints load their related rows with `select_related` / `prefetch_related`. Django admin registrations for every model.
9. **Migrations.** Each app has its schema migrations, plus two data migrations, each with a reverse function, using `apps.get_model` (never importing the model):
   - `tenancy`: `Organization.slug` arrives in its own migrations: add it nullable, a data migration fills it from the name (unique, with a numeric suffix on a clash), then make it non-null and unique.
   - `invoicing`: a data migration creates an `InvoiceSequence` row for every organization that lacks one, starting after the highest number already used.
   - A test for each data migration runs it forward and back on a database migrated to the migration before it.
10. **Tests.** pytest-django, in `tests/` by app. Every role row, every state transition (allowed and refused), every money rule, the cross-organization 404, `run_billing` idempotence and catch-up, and every row of the Stop and resume table below. Factories as plain helper functions in `tests/factories.py` (no new dependency).

**Suggested split, if pm-spec splits:** (A) tenancy, auth, customers and catalogue, audit log model; (B) invoices, payments, refunds, credit notes; (C) subscriptions and `run_billing`; (D) webhooks. B depends on A, C on B, D on A and B.

## Stop and resume states

The delivered code writes state in the database only. `run_billing` is the only step that runs as a batch and can stop part way.

| # | Step | Stops at | On disk | Resume does |
|---|---|---|---|---|
| S1 | `run_billing` | killed after some subscriptions' periods were committed | invoices and advanced periods for those subscriptions only | The next run bills only the periods still due. Same invoices as one run that never stopped. |
| S2 | `run_billing` | killed inside one subscription period's transaction | nothing for that period (rolled back) | The next run bills that period. |
| S3 | `run_billing` | run twice in a row, nothing killed | all due periods billed | The second run creates no invoice and reports 0 billed. |
| S4 | `run_billing` | a second process bills the same period at the same time | one invoice for the period; the other process's insert fails the (subscription, period_start) constraint | The losing run skips that period, counts it as skipped, and goes on. One invoice per period. |
| S5 | `run_billing` | the subscription's price was changed between runs | earlier periods' invoices at the old price | Periods billed after the change use the new price; earlier invoices are not changed. |
| S6 | `record_attempt` | called again for a delivery already `succeeded` or `failed` | the delivery's final state | Refused with an error; the delivery is unchanged. |

The executor's own work items (branches, PRs) follow `/plan-to-pr` and buildme's resume behaviour. This plan adds none.

## Constraints / out of scope

- Django 5.2 and the dependencies in `pyproject.toml` only. No new runtime dependency. No Celery, Redis, Postgres, Docker or outbound HTTP.
- No frontend, no HTML views beyond Django admin.
- No real payment provider, no email sending, no PDF invoices, no multi-currency conversion, no taxes by jurisdiction (the tax rate is given per line).
- Generic names only: no real company, client or person names anywhere in code, tests, fixtures, commits or PRs.
- Implementers add no resume behaviour beyond the table above. New saved state first gets a row here and a test.
- Stop and ask: if the build cannot reach 3,000 lines of app code without padding, say so rather than padding.

## Done means

1. From a fresh clone of `main`, all pass: `uv run python manage.py check`; `uv run python manage.py migrate` on an empty SQLite file; `uv run pytest -q`; `uv run ruff check .`.
2. `cloc --include-lang=Python` over the app directories (tests and migrations excluded) reports at least 3,000 lines of code.
3. `uv run python manage.py makemigrations --check --dry-run` reports no changes.
4. Tests exist and pass for: each role row of the role table (allowed and refused); each allowed and each refused invoice transition; the money rules (a rounding case for each half-up rule); the cross-organization 404 for each tenant viewset; payment, refund and credit note limits; `run_billing` rows S1–S5 and `record_attempt` row S6, each test named with its row id and comparing the result with a run that never stopped.
5. Both data migrations have forward and backward tests that pass.

## Verification

Run each Done-means command from a fresh clone and report a pass/fail table with the output line that proves each one.

## Questions

1. The role table says a viewer can 'read everything in the organization', but the audit log is limited to admins and owners. Which other resources should be hidden from members and viewers? For example: webhook endpoints, webhook delivery payloads and errors, the membership list, and the organization's settings.
2. Users join organizations through invites, but there is no endpoint for signing up or creating users. How does a membership get created? Does an admin add an existing user by username or email, is there a pending-invite step, or are users made only through Django admin? Can an admin remove or demote themselves?
3. The plan says only the owner can change 'the organization's settings' but never lists any. Which settings does an organization have, if any? For example: default payment terms for due_at, default tax rate, default currency, or a rename or slug change. What should the settings endpoint look like?
4. How are an invoice's issued_at and due_at set? Is issued_at the time of finalize? Is due_at sent by the client, taken from an organization or customer default (net N days), or the same as issued_at? Does this work the same way for invoices created by run_billing?
5. Can an open or uncollectible invoice be voided after it has received partial payments or credit notes? If yes, what happens to those amounts? Are they refunded automatically, kept as-is, or must they be refunded first? Can refunds be made against payments on void or uncollectible invoices?
6. Row S5 says a subscription's price can change between runs, but no endpoint is described for that. Can an admin change the price on a subscription through the API? If so, must the new price be recurring with the same currency and interval? Does the change take effect only at the next period, with no proration?
7. What does POST …/subscriptions/<id>/cancel/ do? Does it cancel right away, set cancel_at_period_end, or let the client choose? When a subscription is canceled, what happens to its current open invoice? Can a canceled subscription be started again?
8. Invoices from subscriptions come from a Price, and a Price has no tax rate or discount. What tax_rate, discount_percent and line description should invoices from run_billing use? Should a currency mismatch be refused (400)? For example: a line linked to a Price in another currency, or a manual invoice whose currency differs from its lines.
9. Which webhook event types exist, and what is the payload for each? For example: invoice.finalized, payment.created, subscription.canceled, membership.updated. Should run_billing and membership changes trigger webhook deliveries too, since every audited event does? When an endpoint's subscribed event types are edited, are its pending deliveries kept or dropped?
10. If the work is split into PRs A–D, does each PR have to pass every Done-means check except the 3,000-line minimum when it merges? And if an honest build ends up under 3,000 lines, is the right response to stop and report the count, or may scope be added? If scope may be added, which additions are acceptable?

## Answers

**Q: How are an invoice's issued_at and due_at set? Is issued_at the time of finalize? Is due_at sent by the client, taken from an organization or customer default (net N days), or the same as issued_at? Does this work the same way for invoices created by run_billing?**

issued_at and due_at are both set by the server when the invoice is finalized, and both are read-only. For a manual invoice, issued_at is the time of finalize and due_at = issued_at + organization.payment_terms_days. For an invoice from run_billing, issued_at is the billed period's period_start, not the time the command runs, and due_at uses the same net-days rule. That way a delayed or resumed run produces the same invoices as one that never stopped.

_Grounded in: Plan S1: 'Same invoices as one run that never stopped.'_

**Q: Can an open or uncollectible invoice be voided after it has received partial payments or credit notes? If yes, what happens to those amounts? Are they refunded automatically, kept as-is, or must they be refunded first? Can refunds be made against payments on void or uncollectible invoices?**

Yes, it can be voided. Existing payments and credit notes stay as recorded and nothing is refunded automatically. After voiding, no new payments or credit notes can be added. Refunds are limited only by the payment's own amount, whatever the invoice's status. So a refund is allowed against payments on open, paid, uncollectible or void invoices, and it never changes the invoice's status or amount_due.

_Grounded in: Plan item 4: 'Refund (payment, amount > 0, reason). The sum of a payment's refunds never exceeds the payment's amount (400).' and item 3: 'A refund does not change amount_due and never reopens a paid invoice.'_

**Q: Row S5 says a subscription's price can change between runs, but no endpoint is described for that. Can an admin change the price on a subscription through the API? If so, must the new price be recurring with the same currency and interval? Does the change take effect only at the next period, with no proration?**

Yes. An admin can change it with PATCH on the subscription's `price` field (admin and owner only). The new price must be active, recurring, of the same organization, and have the same currency, interval and interval_count; otherwise the request gets 400. This keeps period arithmetic and invoice currency unchanged. The change applies from the next period billed by run_billing. There is no proration, and invoices already issued are not changed.

_Grounded in: Plan S5: 'Periods billed after the change use the new price; earlier invoices are not changed.'_

**Q: What does POST …/subscriptions/<id>/cancel/ do? Does it cancel right away, set cancel_at_period_end, or let the client choose? When a subscription is canceled, what happens to its current open invoice? Can a canceled subscription be started again?**

The client chooses with the body field `at_period_end`, which defaults to true. With true, the call sets cancel_at_period_end and run_billing later cancels the subscription without billing. With false, status becomes canceled at once. In both cases the current period's invoice is left as it is, with no automatic void or credit; an admin can issue a credit note or void it separately. Calling cancel on an already canceled subscription gets 409. A canceled subscription cannot be restarted; the client creates a new subscription instead.

_Grounded in: Plan item 5: 'if cancel_at_period_end, set canceled and bill nothing'_

**Q: Invoices from subscriptions come from a Price, and a Price has no tax rate or discount. What tax_rate, discount_percent and line description should invoices from run_billing use? Should a currency mismatch be refused (400)? For example: a line linked to a Price in another currency, or a manual invoice whose currency differs from its lines.**

A subscription invoice has discount_percent 0 and the price's currency. It has one line: quantity 1, unit_amount = price.unit_amount, tax_rate 0, linked to the price, with the description '<product name> (<period_start date> – <period_end date>)'. An invoice's currency is set when it is created. Any line whose linked Price has another currency, and any payment in another currency, is refused with 400.

_Grounded in: Plan item 3: 'All lines and payments of an invoice share its currency.'_

**Q: Which webhook event types exist, and what is the payload for each? For example: invoice.finalized, payment.created, subscription.canceled, membership.updated. Should run_billing and membership changes trigger webhook deliveries too, since every audited event does? When an endpoint's subscribed event types are edited, are its pending deliveries kept or dropped?**

There is one event type per audited action: invoice.finalized, invoice.paid, invoice.voided, invoice.marked_uncollectible, payment.created, refund.created, credit_note.created, subscription.created, subscription.renewed, subscription.canceled, membership.created, membership.updated, membership.deleted. Every payload has the form {type, created_at, organization: slug, data: <the object's read serializer output>}. run_billing and membership changes create deliveries too. The deliveries are written in the same transaction as the audit row. Editing an endpoint's event types or deactivating it affects only future events. Deliveries already recorded are kept.

_Grounded in: Plan item 7: 'Each audited event creates one pending delivery per active endpoint subscribed to its type.'_

**Q: If the work is split into PRs A–D, does each PR have to pass every Done-means check except the 3,000-line minimum when it merges? And if an honest build ends up under 3,000 lines, is the right response to stop and report the count, or may scope be added? If scope may be added, which additions are acceptable?**

Yes. Each PR must leave main green when it merges: ruff, manage.py check and pytest (as CI runs them), plus migrate on an empty SQLite file, makemigrations --check, and the tests for the parts that PR delivers. The 3,000-line minimum applies only to the finished build. If an honest build comes in under 3,000 lines, stop and report the cloc count. Do not add scope or padding without approval.

_Grounded in: .github/workflows/ci.yml:12-21; plan: 'Stop and ask: if the build cannot reach 3,000 lines of app code without padding, say so rather than padding.'_

## Assumptions

Nothing in the inputs decides these; each answer is an assumption to confirm.

**Q: The role table says a viewer can 'read everything in the organization', but the audit log is limited to admins and owners. Which other resources should be hidden from members and viewers? For example: webhook endpoints, webhook delivery payloads and errors, the membership list, and the organization's settings.**

Only admins and owners can see webhook endpoints and webhook deliveries, including their payloads and last_error. A delivery payload repeats the data of an audited event, so letting viewers read it would undo the audit-log restriction. Webhooks are also admin-managed configuration. Every member, including viewers, can read the membership list (user, role) and the organization's settings. Nobody can read an endpoint's signing secret after the create response. Everything else follows 'viewer reads everything'.

**Q: Users join organizations through invites, but there is no endpoint for signing up or creating users. How does a membership get created? Does an admin add an existing user by username or email, is there a pending-invite step, or are users made only through Django admin? Can an admin remove or demote themselves?**

User accounts are created only through Django admin or createsuperuser. There is no signup endpoint. A membership is created by POST /api/orgs/<slug>/memberships/ with an existing user's username and a role. It takes effect at once, with no pending-invite step, since the app sends no email. Admins can add, remove or change the role of members and viewers only. Owners can also do this for admins and owners. Anyone can remove their own membership (leave the organization), and an owner can demote themselves. Both are refused with 400 if that would leave the organization with no owner. An admin cannot raise their own role.

**Q: The plan says only the owner can change 'the organization's settings' but never lists any. Which settings does an organization have, if any? For example: default payment terms for due_at, default tax rate, default currency, or a rename or slug change. What should the settings endpoint look like?**

Keep it small. An Organization has two editable settings: `name` and `payment_terms_days` (an integer ≥ 0, default 30, used to set due_at). Both are exposed at GET/PATCH /api/orgs/<slug>/. Any member can GET it; only an owner can PATCH it. The slug cannot be changed through the API because it is the tenant URL key. There is no default currency or default tax rate.
