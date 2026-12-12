## ADDED Requirements

### Requirement: Fresh clone passes every check
The check SHALL run on a fresh clone of the head of the webhooks-store branch, the commit that merges, not on a fresh clone of `main` after the merge. On that fresh clone, dependencies SHALL first be installed with `uv sync`. That install step is the only step allowed to use the network: it may download from the package index or use a uv cache already filled in the container. After it, `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run` SHALL all pass without Docker, a database server or outbound network access. The app and its test run SHALL open no outbound connection.

The verification report SHALL record the SHA of the branch-head commit it checked. A fresh-clone check of `main` after the merge is outside this build: it is done by the whole-repo review before the `base-v1` tag. The report SHALL NOT claim a result for `main` after the merge.

#### Scenario: All commands pass
- **WHEN** `uv sync` has run on a fresh clone of the head of the webhooks-store branch, and then each of the five commands is run with network services unavailable and `UV_OFFLINE=1` set
- **THEN** each exits 0, `pytest -q` reports no failures or errors, and `makemigrations --check --dry-run` prints `No changes detected`

#### Scenario: Report names the checked commit and makes no post-merge claim
- **WHEN** the verification report is produced for the five commands
- **THEN** it states the SHA of the webhooks-store branch head the fresh clone was made from
- **AND** it states no result for a fresh clone of `main` after the merge, and notes that this check is done by the whole-repo review before the `base-v1` tag

### Requirement: Measured app size
`cloc --include-lang=Python` SHALL be run over the app directories, with `tests/` and every `migrations/` directory excluded. `cloc` is not a project dependency and SHALL NOT be added to `pyproject.toml`. The verification run SHALL use only a `cloc` already present in the container; it SHALL NOT install `cloc` for this check, because the `uv sync` step is the only step allowed to use the network. The report SHALL show at least 3,000 lines of code. If it shows fewer, the work SHALL stop and report the count, and no scope or padding SHALL be added. If `cloc` is not present in the container or cannot be run, the report SHALL mark the size as `not measured`, quote the error output, and SHALL NOT claim that the 3,000-line goal is met.

#### Scenario: cloc count is reported
- **WHEN** the `cloc` command is run on the merged build
- **THEN** its Python `code` figure is at least 3,000, or the verification report states the exact figure and the shortfall

#### Scenario: cloc is unavailable
- **WHEN** `cloc` is not present in the container
- **THEN** no attempt is made to install it, the verification report marks the size `not measured`, quotes the error output of the failed `cloc` call, and does not state that the 3,000-line goal is met

### Requirement: Verification table
The final report SHALL include a table with one row for each of the five commands and the `cloc` count. Each command row SHALL be marked pass or fail, and the `cloc` row SHALL be marked pass, fail or `not measured`. Each row SHALL quote the output line that proves the result.

#### Scenario: Table lists every command with proof
- **WHEN** the verification report is produced
- **THEN** it has six rows, each command row marked pass or fail and the `cloc` row marked pass, fail or `not measured`, and each row quotes an output line from that run, such as the `pytest` summary line and the `cloc` Python line or its error
