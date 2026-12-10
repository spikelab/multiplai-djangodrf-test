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
