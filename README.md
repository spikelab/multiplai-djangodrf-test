# multiplai-djangodrf-test

A Django + Django REST Framework backend whose purpose is to be a
**benchmark target**. Code-review and code-building tools are run against
changes to this app, and their results are compared with what is known about
each change.

The app itself is a multi-tenant invoicing and subscriptions API: backend only,
SQLite only, no outside services, so it runs anywhere Python 3.12 and
[uv](https://docs.astral.sh/uv/) run.

It is not a product and is never deployed.

## Run it

```bash
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
```

## Use the API

Organizations are created only in Django admin, so start with an operator
account:

```bash
uv run python manage.py createsuperuser
```

At `/admin/`, add an organization and give it a first membership with the role
`owner` in the inline. That owner can then log in to the API:

```bash
curl -X POST localhost:8000/api/auth/token/ -d username=uma -d password=...
# {"token": "<key>"}
curl -H "Authorization: Token <key>" localhost:8000/api/orgs/acme/
```

The API accepts token authentication only and answers in JSON. Lists come in
pages of 50 (`count`, `next`, `previous`, `results`). Everything under an
organization lives at `/api/orgs/<slug>/`. An unknown slug and an organization
you are not a member of both get the same 404.

Roles rank `owner` > `admin` > `member` > `viewer`. Every member can read
everything except the audit log.

| Path under `/api/orgs/<slug>/` | Methods | Who writes |
|---|---|---|
| (the organization) | GET, PATCH | Owners change `name` and `payment_terms_days`. |
| `memberships/` | GET, POST, PATCH, DELETE | Admins and owners add existing users by `username` and change roles. Admins can manage only members and viewers. Anyone can remove their own membership. The organization always keeps at least one owner. |
| `customers/` | GET, POST, PATCH | Members and above. `POST customers/<id>/archive/` archives a customer. By default the list leaves archived customers out. `?include_archived=true` adds them, and `?archived=true` or `?archived=false` lists only archived or only active customers. `?email=` matches regardless of case. |
| `products/` | GET, POST, PATCH | Admins and owners. |
| `prices/` | GET, POST, PATCH | Admins and owners. After creation, a price only accepts `{"active": false}`. |
| `audit-log/` | GET | Read-only, and only admins and owners can read it. Filter with `?object_type=` and `?object_id=`. |
| `invoices/` | GET, POST, PATCH, DELETE | Members and above create drafts for an active `customer` with a `currency` and an optional `discount_percent`. While an invoice is a draft they can PATCH its `customer` and `discount_percent` or delete it. Admins and owners use `POST invoices/<id>/finalize/` to give a draft with at least one line the next number (`INV-000001`, `INV-000002`, …), set `issued_at`, set `due_at` from the organization's `payment_terms_days`, and open it. A finalized invoice with nothing due is paid at once. They also use `POST invoices/<id>/void/` on open or uncollectible invoices and `POST invoices/<id>/mark-uncollectible/` on open ones. The newest invoices come first. Filter with `?status=`, `?customer=`, `?issued_at_after=` and `?issued_at_before=` (dates). |
| `invoice-lines/` | GET, POST, PATCH, DELETE | Members and above, on draft invoices only. A line linked to a `price` takes its `unit_amount` from the price, which must be active and in the invoice's currency. Without a price, `unit_amount` is required. Every line change recomputes the invoice's totals. |
| `payments/` | GET, POST | Members and above record an `amount` and a `method` (optionally `currency` and `received_at`) on an open or uncollectible `invoice`, up to its amount due. A payment that clears the amount due marks the invoice paid. Filter with `?invoice=`. |
| `refunds/` | GET, POST | Admins and owners refund part of a `payment` and give a `reason`. Refunds of a payment cannot add up to more than the payment. The invoice's status and amount due stay the same. |
| `credit-notes/` | GET, POST | Admins and owners take an `amount` off an open `invoice`'s amount due and give a `reason`. A credit note that clears the amount due marks the invoice paid. |
| `subscriptions/` | GET, POST, PATCH | Admins and owners subscribe a `customer` that is not archived to a `price` that is active, `recurring` and of an active product. The first period starts at once, and its invoice is created and finalized in the same request. Periods last the price's `interval` (`month` or `year`) times its `interval_count` and end on the day of the month the subscription started, or the month's last day when that month is shorter. PATCH accepts only `price`. The new price must have the same `currency`, `interval` and `interval_count` as the current one, and it is billed from the next period on. `POST subscriptions/<id>/cancel/` cancels at the end of the current period by default, or at once with `{"at_period_end": false}`. Neither touches invoices already issued. The newest subscriptions come first. |

Amounts are integers in minor units (cents, for example). The invoice's
`discount_percent` comes off each line first, then the line's `tax_rate` is
added, and both round half up. An invoice's `amount_due` is its `total` minus
`amount_paid` and `amount_credited`. Changing a draft-only record after its
invoice has left draft, or asking for a status change that the invoice's
current status does not allow, gets a 409. So does a request that finds the
invoice being changed by another request. Changing the price of a canceled
subscription, canceling it again, or scheduling a cancel that is already
scheduled also gets a 409, as does a request that finds the subscription being
changed by another request.

An invoice made for a subscription period has the subscription's id in its
read-only `subscription` field and the period in `period_start` and
`period_end`. Only subscriptions set this field. The invoice API ignores it,
and each subscription period gets at most one invoice.

No route accepts PUT. Customers, products, prices and subscriptions cannot be
deleted. Only
draft invoices and their lines can be changed or deleted, and payments, refunds
and credit notes can never be changed or deleted. The audit log records
organization settings changes, membership changes, customer archives, product
activation and deactivation, price deactivation, invoices being finalized,
voided, marked uncollectible or paid, every payment, refund and credit note,
and subscriptions being created, repriced, scheduled to cancel, canceled and
renewed. In Django admin, membership changes are audited, but edits to
customers, products and prices are not. Invoices, invoice lines, invoice
sequences, payments, refunds, credit notes and subscriptions are view-only in
Django admin. The one exception is a draft invoice, which can be deleted from
its own delete page.

## Bill subscriptions

Renewals are not billed by the server on its own. Run the billing command, for
example from a scheduler:

```bash
uv run python manage.py run_billing
uv run python manage.py run_billing --now 2027-04-20T00:00:00Z
# run_billing: subscriptions_billed=1 invoices_created=3 subscriptions_canceled=0 periods_skipped=0
```

It bills every active subscription whose current period has ended by `--now`
(the current time by default; a value with no offset is UTC). Each due period
gets one finalized invoice, issued at the start of that period, with one line at
the subscription's current price. A subscription several periods behind is
caught up with one invoice per period. Renewals still go through when the
customer has been archived or the price or product has been deactivated since
the subscription started. A subscription scheduled to cancel at period end is
canceled at that point, and that period is not billed.

Each period is billed in its own transaction, so a run that stops partway keeps
the periods it already billed, and running again with the same `--now` bills
only what is left. A period that finds the database locked, or that already has
an invoice, counts in `periods_skipped`. A later run bills a locked period. An
existing invoice that is open, paid or uncollectible, for the same customer and
currency, is kept as that period's invoice. When an existing invoice can't be
kept that way, or the subscription's stored data can't be billed (for example,
after a direct database edit), the subscription is left alone. It is reported on
stderr as `run_billing: subscription <id> not billed: <reason>`, and the run
goes on to the next one. The command ends by printing the summary line on
stdout. Any other error rolls back the current period and ends the run.

## Check it

```bash
uv run python manage.py check
uv run ruff check .
uv run pytest -q
```

CI runs the same checks on every pull request that is not a draft.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DJANGO_SECRET_KEY` | a local-only key | Set it anywhere other than a local run. |
| `DJANGO_DEBUG` | `0` | `1` turns on Django's debug mode. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1,testserver` | Comma-separated host names. |
| `DJANGO_DB_PATH` | `db.sqlite3` in the repo root | The SQLite file. |
