## ADDED Requirements

### Requirement: Component leaves main green
The PR for this component SHALL pass every repository check on a fresh clone of its branch.

#### Scenario: All checks pass
- **WHEN** `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file and `makemigrations --check --dry-run` run on a fresh clone
- **THEN** each command exits 0, and `makemigrations` reports no changes
