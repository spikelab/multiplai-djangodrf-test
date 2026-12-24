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
everything except the audit log, webhook endpoints and webhook deliveries.

| Path under `/api/orgs/<slug>/` | Methods | Who writes |
|---|---|---|
| (the organization) | GET, PATCH | Owners change `name` and `payment_terms_days`. |
| `memberships/` | GET, POST, PATCH, DELETE | Admins and owners add existing users by `username` and change roles. Admins can manage only members and viewers. Anyone can remove their own membership. The organization always keeps at least one owner. |
| `customers/` | GET, POST, PATCH | Members and above. `POST customers/<id>/archive/` archives a customer. `POST customers/import/` [imports a CSV](#import-customers). By default the list leaves archived customers out. `?include_archived=true` adds them, and `?archived=true` or `?archived=false` lists only archived or only active customers. `?email=` matches regardless of case. |
| `products/` | GET, POST, PATCH | Admins and owners. |
| `prices/` | GET, POST, PATCH | Admins and owners. After creation, a price only accepts `{"active": false}`. |
| `audit-log/` | GET | Read-only, and only admins and owners can read it. Filter with `?object_type=` and `?object_id=`. |
| `invoices/` | GET, POST, PATCH, DELETE | Members and above create drafts for an active `customer` with a `currency` and an optional `discount_percent`. While an invoice is a draft they can PATCH its `customer` and `discount_percent` or delete it. Admins and owners use `POST invoices/<id>/finalize/` to give a draft with at least one line the next number (`INV-000001`, `INV-000002`, …), set `issued_at`, set `due_at` from the organization's `payment_terms_days`, and open it. A finalized invoice with nothing due is paid at once. They also use `POST invoices/<id>/void/` on open or uncollectible invoices and `POST invoices/<id>/mark-uncollectible/` on open ones. The newest invoices come first. Filter with `?status=`, `?customer=`, `?issued_at_after=` and `?issued_at_before=` (dates). |
| `invoice-lines/` | GET, POST, PATCH, DELETE | Members and above, on draft invoices only. A line linked to a `price` takes its `unit_amount` from the price, which must be active and in the invoice's currency. Without a price, `unit_amount` is required. Every line change recomputes the invoice's totals. |
| `payments/` | GET, POST | Members and above record an `amount` and a `method` (optionally `currency` and `received_at`) on an open or uncollectible `invoice`, up to its amount due. A payment that clears the amount due marks the invoice paid. Filter with `?invoice=`. |
| `refunds/` | GET, POST | Admins and owners refund part of a `payment` and give a `reason`. Refunds of a payment cannot add up to more than the payment. The invoice's status and amount due stay the same. |
| `credit-notes/` | GET, POST | Admins and owners take an `amount` off an open `invoice`'s amount due and give a `reason`. A credit note that clears the amount due marks the invoice paid. |
| `subscriptions/` | GET, POST, PATCH | Admins and owners subscribe a `customer` that is not archived to a `price` that is active, `recurring` and of an active product. The first period starts at once, and its invoice is created and finalized in the same request. Periods last the price's `interval` (`month` or `year`) times its `interval_count` and end on the day of the month the subscription started, or the month's last day when that month is shorter. PATCH accepts only `price`. The new price must have the same `currency`, `interval` and `interval_count` as the current one, and it is billed from the next period on. `POST subscriptions/<id>/cancel/` cancels at the end of the current period by default, or at once with `{"at_period_end": false}`. Neither touches invoices already issued. The newest subscriptions come first. |
| `webhook-endpoints/` | GET, POST, PUT, PATCH | Only admins and owners can read or write. An endpoint has a `url` (up to 200 characters) and a non-empty list of `event_types`, and is `active` unless created with `{"active": false}`. The organization comes from the path, and a `signing_secret` sent by the client is ignored. Each endpoint gets its own generated signing secret, shown only in the 201 response of its create and never again. PUT needs `url` and `event_types`. PATCH changes any of `url`, `event_types` and `active`. Event types are stored in the order of the list under [Webhooks](#webhooks), whatever order they are sent in. A change affects only events recorded after it, never existing deliveries. Endpoints cannot be deleted. The newest endpoints come first. |
| `webhook-deliveries/` | GET | Read-only, and only admins and owners can read it. Each delivery shows its `endpoint`, `event_type`, `payload`, `status` (`pending`, `succeeded` or `failed`), `attempts`, `next_attempt_at` and `last_error`. `POST webhook-deliveries/<id>/redeliver/` puts a failed delivery back to `pending` with no attempts, no error and an attempt due at once. The newest deliveries come first. |

Amounts are integers in minor units (cents, for example). The invoice's
`discount_percent` comes off each line first, then the line's `tax_rate` is
added, and both round half up. An invoice's `amount_due` is its `total` minus
`amount_paid` and `amount_credited`. Changing a draft-only record after its
invoice has left draft, or asking for a status change that the invoice's
current status does not allow, gets a 409. So does a request that finds the
invoice being changed by another request. Changing the price of a canceled
subscription, canceling it again, or scheduling a cancel that is already
scheduled also gets a 409, as does a request that finds the subscription being
changed by another request. Redelivering a delivery that is not `failed` gets a
409, and so does a request that finds the webhook endpoint or delivery being
changed by another request.

An invoice made for a subscription period has the subscription's id in its
read-only `subscription` field and the period in `period_start` and
`period_end`. Only subscriptions set this field. The invoice API ignores it,
and each subscription period gets at most one invoice.

Only webhook endpoints accept PUT. Customers, products, prices, subscriptions
and webhook endpoints cannot be deleted through the API, and webhook
deliveries cannot be created, changed or deleted through it. Only
draft invoices and their lines can be changed or deleted, and payments, refunds
and credit notes can never be changed or deleted. The audit log records
organization settings changes, membership changes, customer archives, product
activation and deactivation, price deactivation, invoices being finalized,
voided, marked uncollectible or paid, every payment, refund and credit note,
subscriptions being created, repriced, scheduled to cancel, canceled and
renewed, webhook endpoints being created and changed, and webhook deliveries
succeeding, failing for good and being redelivered. A webhook endpoint change
that leaves every value as it was (a reordered `event_types` list included)
writes nothing and records nothing. In Django admin, membership changes are
audited, but edits to customers, products, prices and webhook endpoints are
not. Invoices, invoice lines, invoice sequences, payments, refunds, credit
notes, subscriptions and webhook deliveries are view-only in Django admin. The
one exception is a draft invoice, which can be deleted from its own delete
page. Webhook endpoints can be added, edited and deleted in Django admin under
the API's rules for `url` and `event_types`. Admin never shows the signing
secret and generates one for each endpoint it adds. An endpoint's organization
cannot be changed once it is added, and an endpoint that has deliveries cannot
be deleted, nor can its organization.

## Import customers

Members and above can import a CSV through the API, and an operator can do it
from the command line:

```bash
curl -X POST -H "Authorization: Token <key>" -H "Content-Type: application/json" \
  -d '{"csv": "name,email\nAna,ana@example.com\n"}' \
  localhost:8000/api/orgs/acme/customers/import/
# {"created": 1, "updated": 0, "unchanged": 0}
uv run python manage.py import_customers acme customers.csv --dry-run
uv run python manage.py import_customers acme customers.csv
# created=1 updated=0 unchanged=0
```

The first line must be the header `name,email`. The command reads UTF-8 files.
Blank lines are skipped, and spaces around a name or an email are dropped. A row
whose email belongs to a customer of the organization, regardless of case, gives
that customer the row's name and keeps the email as it was stored. Any other row
creates a customer. Importing the same file again changes nothing.

If any row is invalid, nothing is saved. A row is invalid when it does not have
exactly two columns, its name or email would be refused for a new customer, its
email is on an earlier row, or its email is that of an archived customer. The
API answers 400 with one entry per invalid row, and the command exits 1 with the
same lines on stderr. The header is line 1:

```json
{"errors": [{"line": 3, "message": "email: Enter a valid email address."}]}
```

With `--dry-run` the command checks and counts the rows but saves nothing.

## Webhooks

An endpoint can subscribe to these event types. Each one has the same name as
the audit log action it reports:

`invoice.finalized`, `invoice.paid`, `invoice.voided`,
`invoice.marked_uncollectible`, `payment.created`, `refund.created`,
`credit_note.created`, `subscription.created`, `subscription.renewed`,
`subscription.canceled`, `membership.created`, `membership.updated`,
`membership.deleted`

Any other name, an empty list or a repeated name gets a 400. When one of these
events is recorded in the audit log, including renewals from `run_billing`,
each active endpoint of that organization that subscribes to it gets one
`pending` delivery in the same transaction. The delivery's attempt is due at
once. Its payload is:

```json
{"type": "invoice.paid", "created_at": "<the audit row's time>", "organization": "acme", "data": {"...": "the audit row's data"}}
```

The app only stores deliveries and never sends anything over the network.
Nothing in it calls an endpoint's `url`, so a delivery stays `pending` until a
sender reports an attempt through `webhooks.services.record_attempt(delivery,
ok, error=None)`. A successful attempt marks the delivery `succeeded`. After a
failed attempt the next one is due 1, 2, 4 and 8 minutes later, and the fifth
failure marks the delivery `failed`. A failed delivery can then be redelivered
through the API. Reporting an attempt on a delivery that is not `pending`
raises `DeliveryNotPending`.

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

## Verify

`scripts/verify.py` runs user flows through the real HTTP server:

```bash
uv run python scripts/verify.py --all
uv run python scripts/verify.py owner-invoice-paid-in-full
```

Each run migrates a new SQLite file in a temporary directory, seeds it with
`manage.py seed_demo`, starts `runserver` on a free port of `127.0.0.1` and
runs the flows in `verify/flows.yaml`. It prints one JSON line per flow:

```json
{"flow": "viewer-reads-but-cannot-write", "passed": true, "step": "create-customer-refused", "expected": {"status": 403}, "observed": {"status": 403}}
```

`step` is the first step that failed, or the last step when the flow passed.
`expected` is that step's `expect` from the flows file, and `observed` is what
the server answered for the same keys. The command exits 0 only when every flow
passed, and 2 for an unknown flow name. `--flows <file>` runs another flows file.
The server is stopped and the temporary directory removed when the run ends,
also on Ctrl-C.

`seed_demo` creates the organizations `north-demo` (the users `north-owner`,
`north-admin`, `north-member` and `north-viewer`, one per role) and
`south-demo` (`south-owner`), a customer `customer@example.com` and a product
with a one-off and a monthly price, all in USD. Running it again creates nothing
new. Passwords come from the `DEMO_PASSWORD` environment variable, which
`verify.py` sets to a new random value on each run.

To add a flow, append an entry to `verify/flows.yaml` with a `name`, the
seeded user it runs as (`who`), a one-sentence `description` and its `steps`.
Each step has a `name`, `method` and `path`, and optionally `as` (another
seeded user for that step), a `json` body, `expect` (`status`, and `json` with
dotted keys and their exact values, or `present` with keys that must have a
value) and `save` (a variable taken from a dotted key of the response, such as
`invoice: id` or `customer: results.0.id`; the step fails when that key is missing). Later steps use a saved value as
`{invoice}` in a path, or as `"{invoice}"` in a body to keep its type. The
comment at the top of the file lists the same keys.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DJANGO_SECRET_KEY` | a local-only key | Set it anywhere other than a local run. |
| `DJANGO_DEBUG` | `0` | `1` turns on Django's debug mode. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1,testserver` | Comma-separated host names. |
| `DJANGO_DB_PATH` | `db.sqlite3` in the repo root | The SQLite file. |
