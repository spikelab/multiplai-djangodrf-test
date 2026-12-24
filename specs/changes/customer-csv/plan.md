# Plan: customer-csv

One import function used by an API action on customers and by a management command, so both follow the same rules.

- API: `POST /api/orgs/<slug>/customers/import/` with the JSON body `{"csv": "<text>"}`.
- Command: `python manage.py import_customers <slug> <file.csv> [--dry-run]`.

Estimate: 260 | 5 | this plan
Excluded: 220 | tests/ | tests
