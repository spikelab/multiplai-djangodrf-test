## ADDED Requirements

### Requirement: Organization slug arrives in three migrations
`Organization.slug` SHALL be added in three migrations: (1) add it nullable, (2) a data migration that fills it from the name using `apps.get_model`, with a reverse function, and (3) make it non-null and unique. The data migration SHALL slugify the name, use `org` when the slugified name is empty, and add `-2`, `-3` and so on, on a clash.

#### Scenario: Forward fills unique slugs
- **WHEN** a test migrates to step 1, inserts organizations named "Acme Co", "Acme Co" and "Acme-Co", then migrates forward through step 2
- **THEN** their slugs are `acme-co`, `acme-co-2` and `acme-co-3`, in insertion order, and all differ

#### Scenario: Empty slugified name
- **WHEN** an organization named "!!!" exists at step 1 and the data migration runs forward
- **THEN** its slug is `org`

#### Scenario: Reverse clears slugs
- **WHEN** the test then migrates back to step 1
- **THEN** every Organization row has a null slug

#### Scenario: Final schema enforces uniqueness
- **WHEN** after all migrations a test creates two organizations with the same slug
- **THEN** an `IntegrityError` is raised

### Requirement: Migrate and makemigrations checks run in pytest; CI file unchanged
`.github/workflows/ci.yml` SHALL stay as it is, running `ruff`, `manage.py check` and `pytest` on pull requests only (R25 unchanged, default of Q7). CI therefore runs on each PR's head, not on merge commits to `main`; that `main` stays green after each merge is shown by the fresh-clone check of `main`. A pytest test SHALL run `migrate` on an empty SQLite file and `makemigrations --check --dry-run`, so CI enforces both through `pytest -q`. The baseline is the file on `main`; the PR reviewer confirms that `git diff main -- .github/workflows/ci.yml` is empty.

#### Scenario: Migrate on an empty file
- **WHEN** the test runs `migrate` in a subprocess with `DJANGO_DB_PATH` pointing to a new empty file
- **THEN** the command exits 0

#### Scenario: Models and migrations agree
- **WHEN** the test runs `makemigrations --check --dry-run`
- **THEN** the command exits 0 and prints `No changes detected`

#### Scenario: CI file is unchanged
- **WHEN** the reviewer runs `git diff main -- .github/workflows/ci.yml` on the PR branch
- **THEN** the output is empty

### Requirement: System check stays clean at WARNING
`test_system_check_passes` in `tests/test_smoke.py` SHALL stay as it is and SHALL keep passing with every new app, model and admin registration (R23 unchanged). The baseline is that test on `main`; the PR reviewer confirms with `git diff main -- tests/test_smoke.py` that it is unedited.

#### Scenario: Check passes
- **WHEN** `uv run pytest -q tests/test_smoke.py::test_system_check_passes` runs on the PR branch
- **THEN** it passes

### Requirement: No new runtime dependency
The runtime dependencies in `pyproject.toml` SHALL stay Django 5.2, djangorestframework 3.18 and django-filter (R26 unchanged). `rest_framework.authtoken` ships with djangorestframework. The baseline is the `[project].dependencies` list on `main`; the PR reviewer confirms it with `git diff main -- pyproject.toml`.

#### Scenario: Dependency list unchanged
- **WHEN** the reviewer compares `[project].dependencies` in `pyproject.toml` on the PR branch with `main`
- **THEN** the lists are identical

### Requirement: Pytest configuration unchanged
The pytest config in `pyproject.toml` SHALL keep `DJANGO_SETTINGS_MODULE = "config.settings"` and `testpaths = ["tests"]` (R27 unchanged). New tests SHALL go in `tests/` by app, with plain-function factories for users, organizations, memberships, customers, products and prices in `tests/factories.py`. The baseline is the `[tool.pytest.ini_options]` table on `main`; the PR reviewer confirms it with `git diff main -- pyproject.toml`.

#### Scenario: Pytest config unchanged
- **WHEN** the reviewer compares `[tool.pytest.ini_options]` on the PR branch with `main`
- **THEN** the tables are identical

#### Scenario: Factories are plain functions
- **WHEN** a test imports the user, organization, membership, customer, product and price factories from `tests.factories` and calls each with no arguments
- **THEN** each returns a saved model instance

### Requirement: Migrations stay excluded from ruff
`pyproject.toml` SHALL keep `extend-exclude` covering `migrations/` under ruff, so the hand-written data migration is not linted (R28 unchanged). The baseline is the `[tool.ruff]` table on `main`; the PR reviewer confirms it with `git diff main -- pyproject.toml`.

#### Scenario: Ruff config unchanged and clean
- **WHEN** `uv run ruff check .` runs on a fresh clone of the PR branch
- **THEN** it exits 0, and `[tool.ruff]` matches `main`

### Requirement: Fresh clone passes every check
On a fresh clone of the PR branch, and on a fresh clone of `main` after the PR merges, `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file and `makemigrations --check --dry-run` SHALL all pass, with no network services available.

#### Scenario: All commands pass
- **WHEN** the five commands run in order on a fresh clone inside the container
- **THEN** each exits 0

#### Scenario: Main stays green after merge
- **WHEN** the PR has merged and the five commands run in order on a fresh clone of `main` inside the container
- **THEN** each exits 0
