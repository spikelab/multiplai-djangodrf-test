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

No route accepts PUT, and customers, products and prices cannot be deleted. The
audit log records organization settings changes, membership changes, customer
archives, product activation and deactivation, and price deactivation. In
Django admin, membership changes are audited, but edits to customers, products
and prices are not.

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
