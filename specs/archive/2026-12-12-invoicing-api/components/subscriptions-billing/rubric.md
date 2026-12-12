# Evaluation Rubric

Weighted total = Σ(score × weight) / Σ(weight). Weights: Spec Compliance 3, Code Architecture 2, Integration Coherence 2, Test Quality 1.

## Spec Compliance (weight: 3)

Check every WHEN/THEN scenario in the eight capability specs against both the implementation and a named test. The scenarios most at risk are:

- **Period arithmetic:** month-end and leap-day clamping to `min(anchor_day, monthrange)`. Later periods return to the anchor day (Jan 31 → Feb 28 → Mar 31). Results keep the UTC time of day and tzinfo.
- **Create:**
  - The period is set by the server. Client-sent `status`, `billing_anchor_day` and `current_period_start` are ignored.
  - The refusal checks run in the specified order and return the exact 400 bodies for archived customer, inactive price, inactive product and one-off price.
  - The first invoice is finalized with `issued_at == period_start`. Its line description uses the spaced U+2013 en dash.
  - The create is atomic when finalize fails.
- **PATCH:**
  - The steps run in the specified order: lock, recheck caller, fresh read, `price_id is None` no-op, tenant pk check, same-price no-op, canceled → 409, subscribable check, currency/interval/count mismatch.
  - An invalid pk returns 400 and never 409, even on a canceled subscription.
  - The same price returns 200 and writes no audit row, even when that price is inactive.
- **Cancel:**
  - `at_period_end` defaults to true.
  - Already canceled returns 409. A repeated scheduled cancel returns 409 with `ALREADY_SCHEDULED`.
  - An immediate cancel on a scheduled subscription is allowed.
  - Cancel never writes the period fields or touches invoices.
  - Two concurrent immediate cancels give exactly one 200 and one `canceled` row.
- **run_billing:**
  - `--now` parsing: naive input is read as UTC, aware input is converted to UTC, invalid input raises `CommandError("Invalid --now value: …")`.
  - Each period is billed in its own transaction. Missed periods are caught up.
  - `cancel_at_period_end` is handled before the refusal checks.
  - `refusal_reason` checks run in order and write exactly one stderr `not billed:` line.
  - An archived customer or a deactivated price or product is still billed.
  - The summary line is printed exactly once.
- **Skips (Block 7):**
  - A locked database (`is_database_locked`) and an `IntegrityError` on an existing period invoice are counted as skips. Any other error is re-raised.
  - `resolve_conflict` applies its first-match table.
  - `accepted_period_invoice` accepts only open, paid or uncollectible invoices that match the subscription's organization, customer and currency.
  - The run advances past an accepted invoice without counting it twice.
- **Stop/resume S1–S5:** each run is compared against `reference_snapshot` using the specified field tuples.
- **Audit:**
  - Event names, actors (requesting user, or `None` for the command), and string or ISO `from_state`/`to_state` match the table.
  - Each audit row is written in the same transaction as its change.
  - No audit row is written on a refusal or no-op.
- **Build checks:** ruff, `check`, pytest, migrate on empty SQLite, and `makemigrations --check --dry-run` all exit 0.

| Score | Criteria |
|-------|----------|
| 5 | Every scenario across all eight specs is implemented exactly as written, including the cases above: order of checks, exact error strings and bodies, status codes (400 vs 403 vs 404 vs 409), audit fields, and summary format. Each scenario maps to a test that asserts the specified outcome. Migrations depend on the specified predecessors, and `makemigrations --check` is clean. The four existing invoice tests are updated for the new `subscription` key, and the invoice body has 23 keys. |
| 3 | The main flows work: create with first invoice, price change, both cancel modes, multi-period catch-up, and the summary line. One or two edge scenarios are missing or approximate. Examples: the check order in PATCH differs so a canceled subscription with an unknown price gets 409, the stderr wording differs, the leap-year clamp after Feb 29 is wrong, or a skip is double-counted. Most scenarios have tests. |
| 1 | Core behaviour is missing or wrong. Examples: periods drift after a short month, the subscription is saved without its invoice (or the reverse) on failure, a canceled subscription is billed, `run_billing` stops on the first locked period or crashes on an existing invoice, audit rows are missing, or the build checks fail. |

## Code Architecture (weight: 2)

Score against the repo's documented standards first. These include the `tests/test_layering.py` allow-list (`subscriptions` may import only `tenancy`, `customers`, `catalog`, `audit`, `invoicing`, `payments`), the existing `ViewOnlyAdmin`, `ReadFormMixin`/`ReadFormPatchMixin`, `TenantGenericViewSet`, `TenantPrimaryKeyRelatedField`, `locking`, `hooks` and `recheck_caller` patterns, and the convention that messages live in `messages.py`.

Where the repo documents nothing, apply the twelve-smell baseline as labelled heuristics only. Write "possible X", never a hard violation. Skip anything ruff already enforces.

Likely hotspots in this change:

- **Possible Duplicated Code:**
  - `bill_next_period` and `resolve_conflict` both cancel-at-period-end and advance-and-audit.
  - The three services (create, change price, cancel) share the lock, recheck and re-read preamble.
- **Possible Repeated Switches:** `OutcomeKind` is dispatched in more than one place inside `run`.
- **Possible Primitive Obsession:** raw `"active"`/`"canceled"` or `"month"`/`"year"` strings appear instead of `SubscriptionStatus` or the interval checks in `periods.py`.
- **Possible Feature Envy:** `billing.py` reaches into invoice internals instead of using `builders` and `finalize_invoice`.
- **Possible Speculative Generality:** extra parameters or hooks beyond the specified seams (`save_fields`, `before_transaction` points, `require_role`).

| Score | Criteria |
|-------|----------|
| 5 | Responsibilities are clearly separated: `periods.py` is pure date math with no ORM, `services.py` holds API-facing mutations, `billing.py` holds run orchestration and per-period transactions, and views are thin wrappers that call services inside `api_lock_conflict`. The layering test passes with the specified allow-list. Invoices are created only through `invoicing.builders` and `invoicing.services.finalize_invoice`, never by reimplementing numbering or totals. All user-facing and operator strings come from `subscriptions/messages.py`, and `billing.py` has no inline message literals. Shared steps (cancel-at-period-end, advance-and-renew) are factored, or the duplication is minimal and deliberate. `save_fields` is the single write seam. Baseline smells are absent, or are noted only as minor possibilities. |
| 3 | The structure broadly follows the repo's patterns, with some leakage. Examples: business rules sit partly in the view or serializer, some message strings are inline, the cancel and advance logic is copy-pasted between `bill_next_period` and `resolve_conflict`, or status and interval strings are used where enums or helpers exist. Layering still passes. |
| 1 | Module boundaries are violated. Examples: forbidden imports that fail or bypass the layering test, invoice rows or sequence numbers built by hand in `subscriptions`, ORM logic in `periods.py`, mutations in views without services, or no locking or hook seams. Several baseline smells are clearly present and hurt maintainability. |

## Integration Coherence (weight: 2)

This dimension covers how the new `subscriptions` app fits with its neighbours across the stack: `tenancy`, `customers`, `catalog`, `invoicing`, `payments` and `audit`, plus the REST API, Django admin and management command.

| Score | Criteria |
|-------|----------|
| 5 | **Invoice integration:** the invoice ↔ subscription link is added by a migration in `invoicing` that depends on `subscriptions.0001_initial`, with `PROTECT` and the `(subscription, period_start)` unique constraint. The link appears read-only as the last key of `InvoiceReadSerializer`. Invoice write serializers and admin forms silently ignore the link and period fields. Existing invoice API contracts are otherwise unchanged. |
| | **Shared infrastructure:** routes are registered on `tenant_router` and behave like the other tenant resources (404 for non-members, role gating via `min_roles`, 405 on DELETE). Subscription and Invoice admin are both view-only. API calls and `run_billing` use the same services, period math and audit vocabulary, so a subscription created over the API is billed correctly by the command. |
| | **Locking and transactions:** every write takes the write lock first (`UPDATE "tenancy_organization"` on create, `UPDATE "subscriptions_subscription"` on PATCH, cancel and billing) before any fresh SELECT. `before_transaction` hook points use the specified names. Locked-database errors become 409 with `SUBSCRIPTION_LOCKED` in the API and skips in the run, and are never 500. Everything is timezone-aware UTC end to end. |
| 3 | The app works with its neighbours, with some seams. Examples: the invoice read form gains the key but some existing invoice tests are not updated, the admin lets the link be edited, lock order is right on most paths but a SELECT precedes the lock on one, or the API and command use slightly different period or audit conventions. |
| 1 | The integration is broken. Examples: a migration cycle or missing dependency, the invoice API exposes a writable subscription link, routes are not tenant-scoped (cross-org reads are possible), the command bypasses the finalize service or audit, locks are missing so races produce duplicate invoices or 500s, or naive datetimes reach the database. |

## Test Quality (weight: 1)

| Score | Criteria |
|-------|----------|
| 5 | **Observable outcomes:** tests assert database state, response bodies, audit rows, the stderr and stdout lines, and the `InvoiceSequence` row. They do not stop at checking that mocks were called. |
| | **Fault injection:** patches (`finalize_invoice`, `bump_sequence`, `build_invoice`, `save_fields`) raise realistic errors, such as `OperationalError("database is locked")` or `InvoiceStateConflict`, at the real seams. Every injected failure is followed by assertions that counts and state are unchanged. |
| | **Races and clocks:** race tests use the `before_transaction` hooks and the barrier-based `concurrent_immediate_cancels` scenario, never fixed sleeps. Lock order is checked with `CaptureQueriesContext`/`block_statements`. The clock is frozen with `tests.clock.freeze`, and all datetimes are aware UTC. |
| | **Edge cases and comparisons:** the period table covers short months, leap years and multi-year periods. Stop/resume tests compare against `reference_snapshot` taken before the fixture is built. Factories (`make_subscription`, `make_invoice(subscription=…)`) keep setup lighter than the assertions. No production methods exist only for tests beyond the specified seams. |
| 3 | Most scenarios are tested with real assertions, but some are thin. Examples: only `status_code` is checked without the body, a patched failure asserts that an exception was raised but not that counts are unchanged, races are covered only by mocks, or snapshot comparisons are partial. A few mock-only assertions appear. |
| 1 | Tests mostly interrogate mocks (`assert_called_once`) with no outcome checks. Other failures: the concurrency, lock-order or stop/resume tests are missing; sleeps are used for synchronization; mocks don't follow the real collaborator's contract (for example, a fake `finalize_invoice` that doesn't number the invoice); or tests depend on wall-clock time. |