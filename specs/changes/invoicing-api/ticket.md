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
