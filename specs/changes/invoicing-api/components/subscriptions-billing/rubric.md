# Evaluation Rubric

Scoring: each dimension is scored 1–5. Scores of 2 and 4 are for work that falls between the described levels. Weighted total = Σ(score × weight) / Σ(weights).

---

## Code Architecture (weight: 2)

Score against the project's documented standards first, such as CONTEXT.md, CONVENTIONS.md, ADRs, or `tests/test_layering.py`. If a documented standard endorses a pattern, do not flag it. Where the repo documents nothing, use the twelve-smell baseline. Treat each smell as a judgment call and phrase it that way, e.g. "possible Feature Envy". Skip anything ruff already enforces.

What this change should look like:
- **Layering.** `subscriptions` imports only from `{"tenancy", "customers", "catalog", "audit", "invoicing", "payments"}`, and `test_layering.py` passes. `invoicing` gets only a lazy or string FK back to `subscriptions.Subscription`, with no import cycle.
- **Module split.** Each concern has one home:
  - `periods.py` holds pure date arithmetic, with no ORM.
  - `invoices.py` (`build_period_invoice`) builds invoices.
  - `services.py` holds API-driven writes.
  - `billing.py` holds the run loop, `bill_next_period`, `resolve_conflict` and `refusal_reason`.
  - `messages.py` holds the literal strings.
  - The management command is a thin wrapper that parses `--now` and delegates to `billing.run`.
- **Reuse instead of re-implementation.** The change uses the existing pieces:
  - invoicing: `invoicing.admin.ViewOnlyAdmin`, `ReadFormMixin`, `ReadFormPatchMixin` and `TenantPrimaryKeyRelatedField`;
  - locking: `locking.lock_row`, `locking.api_lock_conflict` and `locking.is_database_locked`;
  - other services: `recheck_caller`, `hooks.before_transaction`, `audit_services.record_event`, `invoicing.builders.*` and `invoicing.services.finalize_invoice`.
- **Patchable seams.** Collaborators are reached through module attributes, e.g. `from invoicing import services as invoicing_services` and `from invoicing import builders`, so tests can patch them. Name-binding imports would defeat patching.
- **Single write seam.** `save_fields` performs every subscription save and always appends `updated_at`.
- **Statuses.** `SubscriptionStatus` is used instead of bare `"active"` / `"canceled"` literals scattered through the code (possible Primitive Obsession).
- **Outcome dispatch.** `OutcomeKind` and `PeriodOutcome` are dispatched in one place in `run`, not re-switched in several functions (possible Repeated Switches).

| Score | Criteria |
|-------|----------|
| 5 | Layering holds and the layering test passes. Every concern lives in its intended module. All existing helpers are reused, with no hand-rolled locking, role checks, admin read-only logic or invoice numbering. Patch seams are module-attribute lookups, and every subscription write goes through `save_fields`. The command is thin. The status enum and messages module are used consistently. At most one minor possible smell is noted, for example small duplication of the "lock → re-read" preamble that is justified by different lock targets. |
| 3 | The structure is broadly right, but there are a few possible smells. Examples: possible Duplicated Code between `bill_next_period` and `resolve_conflict` advance logic, or between the cancel paths in `services` and `billing`; status or message literals inlined in places; the management command holding loop logic; one helper re-implemented locally, such as a custom read-only admin instead of `ViewOnlyAdmin`. Layering still passes. |
| 1 | Layering is violated, or `test_layering.py` is weakened to pass. Business logic sits in views, serializers or the command. Builders or locking are duplicated instead of reused. Collaborators are imported by name, so the patch points named in the spec have no effect. Subscription saves bypass `save_fields`. Multiple possible Shotgun Surgery, Divergent Change or Feature Envy issues exist, e.g. `billing.py` reaching deep into invoice internals instead of using the builders and finalize service. |

---

## Test Quality (weight: 1)

Tests should verify observable outcomes: response status and body, fresh DB reads, invoice and audit row counts and values, stdout/stderr lines, and `reference_run` set equality. They should not check only that mocks were called.

- Patches such as `finalize_invoice`, `bump_sequence`, `build_invoice` and `save_fields` should raise realistic errors, e.g. `OperationalError("database is locked")` or `InvoiceStateConflict(...)`. Tests should then assert DB state, not `.called`.
- Race tests should inject changes through `hooks.before_transaction` at the named points, not with sleeps.
- The concurrency scenario should use `threading.Barrier(2)` and close connections in each thread, with no fixed `time.sleep`.
- Time should be controlled with `tests.clock.freeze` or `--now`, never with wall-clock assumptions.
- Production code should not gain methods that exist only for tests. The hook points and `save_fields` are specified seams, so they are acceptable.

| Score | Criteria |
|-------|----------|
| 5 | Every acceptance criterion has a test in the named file: `test_subscription_periods`, `_model`, `_read_api`, `_create`, `_price_change`, `_cancel`, `test_billing_run`, `_stop_and_resume` and `_overlap`. S1–S5 tests carry the `test_S<n>_…` names. Assertions check fresh DB state, exact response bodies, exact audit row fields (actor, `from_state`, `to_state`, `data`) and unchanged counts on refusals. Edge dates are covered: anchors 29, 30 and 31, leap years, and yearly anchor 29. `block_statements` ordering is asserted. Mocks honor the real contract, e.g. a locked error is a real `OperationalError` that `is_database_locked` recognizes. There are no sleeps and no mock-only assertions. |
| 3 | Most criteria are tested with outcome assertions, but some gaps exist. Examples: refusal tests check status and body but not unchanged counts or audit rows; the reference comparisons use fewer fields than specified; a few tests assert only `mock.called`; one race is simulated by direct ORM edits before the request instead of through the hook. |
| 1 | Large parts of the acceptance criteria have no tests. Tests mostly interrogate mocks, or mock setup dominates. Patched errors don't match real behavior, e.g. a generic `Exception` where a locked `OperationalError` is required. Concurrency relies on `time.sleep`. Assertions are loose (status code only) or exist only to make tests pass. Existing key-set tests (`INVOICE_KEYS`, `READ_KEYS`) are deleted instead of extended. |

---

## Spec Compliance (weight: 3)

Check every WHEN/THEN scenario in subscription-periods, subscription-model, subscription-api, subscription-invoicing, billing-run, billing-stop-and-resume, subscription-audit and subscriptions-build-checks. Specifically:

- **Periods.** Boundaries are computed from the anchor day, not chained from the previous boundary. A short month clamps to its last day. Time of day and UTC `tzinfo` are kept. `month` = 1 month, `year` = 12 months, and both are multiplied by `interval_count`.
- **Model and migrations.**
  - Model: exact fields and defaults, all three FKs with `PROTECT`, and `CheckConstraint` named `subscription_anchor_day_1_31`.
  - Migrations: dependencies as listed. `Invoice.subscription` is nullable with `PROTECT` and `related_name="invoices"`. `UniqueConstraint` is named `invoice_one_per_subscription_period`.
  - `makemigrations --check` is clean.
- **Admin.** Subscription admin is read-only: add, change POST and delete POST return 403, and change GET returns 200. Invoice link fields are read-only in admin, with no `name="subscription"` input.
- **API reads and roles.**
  - Every role can list and retrieve. A non-member gets 404 `{"detail": "Not found."}`. DELETE gets 405.
  - Only admin and owner can create, PATCH or cancel. Member and viewer get 403 with the exact message.
- **Create.**
  - Client-sent server fields are ignored. Validation order and exact messages match the spec, and missing or other-org pks get `INVALID_PK`.
  - The org row is locked before the re-reads.
  - The first invoice is finalized with `issued_at = period_start` and `due_at` from payment terms. The line description uses an en dash, U+2013.
  - A failure rolls everything back, and a locked DB returns 409 with `SUBSCRIPTION_LOCKED`.
- **PATCH.** Only `price` is applied.
  - Sending the same or no price is a no-op with no audit row, even on a canceled subscription or a deactivated current price.
  - An other-org or missing price returns 400, never 409.
  - A canceled subscription returns 409 `ALREADY_CANCELED`.
  - A currency, interval or interval_count mismatch returns 400 `PRICE_MISMATCH`.
  - The caller is re-checked before the fresh read.
- **Cancel.**
  - `at_period_end` defaults to true. Already canceled → 409; already scheduled → 409.
  - An immediate cancel of a scheduled subscription is allowed.
  - Period fields and invoices are never written.
  - Demotion → 403; removed membership → 404.
  - Two concurrent cancels give one 200 and one 409, with no 500.
- **run_billing.**
  - `--now` parsing: a naive value is read as UTC, and an invalid value raises `CommandError` before any billing.
  - Missed periods are caught up, each in its own transaction under `lock_row`.
  - Precedence: `NOT_ACTIVE`, then `SKIPPED_ALREADY_BILLED`, then `NOT_DUE`, then cancel-at-period-end (null actor, periods unchanged), then refusal, then bill.
  - Refusal reasons have the exact wording and stderr line format. Archived customers and inactive prices are still billed.
  - Other exceptions end the run and keep earlier periods committed.
  - The summary line has the exact format.
- **Overlap (Block 6).**
  - A locked DB skips the period and the run continues. Other `OperationalError`s propagate.
  - `IntegrityError` is handled only when an invoice for `(sid, expected)` exists.
  - `resolve_conflict` follows the six-case precedence. `is_accepted_period_invoice` checks org, customer, currency and status ∈ {open, paid, uncollectible}.
  - `ADVANCED` adds no count.
- **Audit.** `created`, `price_changed`, `cancel_scheduled`, `canceled` and `renewed` are each recorded with the correct actor (null for the command), states as strings or ISO, in the same transaction.
- **Build checks.** ruff, check, pytest, migrate on an empty DB, and `makemigrations --check` all exit 0.

| Score | Criteria |
|-------|----------|
| 5 | Every scenario across all eight specs is implemented exactly. Messages, ordering of checks, counts, status codes, audit fields and summary format match the spec literally, and each scenario has a passing test. All build checks pass on a fresh clone. |
| 3 | Core flows work (create, PATCH, cancel, renewal, catch-up, S1–S3), but some scenarios deviate or are missing. Examples: wrong precedence between the canceled check and price validation, so other-org prices return 409; an en dash replaced by a hyphen; `ADVANCED` counted in the summary; locked-DB handling swallowing all `OperationalError`s; one or two S4 or overlap scenarios unimplemented. Build checks pass. |
| 1 | Major requirements are missing or wrong. Examples: periods chained from the previous boundary, so anchor-31 drift occurs; create not atomic with its invoice; the run billing several periods in one transaction, or not resuming correctly; no uniqueness constraint; roles unenforced; audit rows missing or with wrong actors; or any repository check failing. |

---

## Integration Coherence (weight: 2)

This change touches the model, migrations, admin, REST API, services, the management command and existing invoicing code. The layers must agree with each other and with existing components.

- **Invoicing integration.**
  - `InvoiceReadSerializer` exposes `subscription` after `lines` as read-only.
  - The create and update serializers keep ignoring `subscription`, `period_start` and `period_end`.
  - Existing invoice tests are extended, not broken.
  - Finalize goes through `invoicing.services.finalize_invoice`, so numbering, `invoice.finalized` audit and due dates stay owned by invoicing.
- **Wiring.**
  - `"subscriptions"` is placed in `INSTALLED_APPS` after `"payments"`, consistent with `LATER_COMPONENT_APPS`.
  - The `tenant_router` registration is present.
  - Migration dependencies on `tenancy 0004`, `customers 0001`, `catalog 0001` and `invoicing 0002` resolve from an empty DB.
- **Shared rules between API and run.**
  - The API (`check_price_rules`) and the run (`refusal_reason`) intentionally differ on archived and inactive entities, and the code keeps that difference explicit.
  - API services and run billing share `build_period_invoice`, `save_fields` and `record_subscription_event`.
  - A PATCH applies forward-only on the next run (S5).
  - A cancel from the API and the run's cancel-at-period-end produce consistent states and audit rows.
  - Stale instances are never trusted, because services re-read by pk.
- **Error mapping.**
  - `ValidationError` → 400, `Conflict` → 409, a locked DB → 409 `SUBSCRIPTION_LOCKED` on API paths, and a locked DB → skipped on the run path.
  - Unexpected errors propagate rather than turning into 500s or silent skips.
- **Datetimes.** Datetimes are aware UTC end to end: API input and output, the DB, ISO strings in audit rows, and `--now` parsing.

| Score | Criteria |
|-------|----------|
| 5 | All layers agree. Read, create and update serializer behavior is consistent between subscriptions and invoices. Admin, API and command cannot put a subscription into a state another layer rejects, as proven by the admin-reprice and client-link tests. Shared builders and services are used by both API and run paths. Error-to-HTTP and error-to-skip mappings are consistent. Datetimes are UTC everywhere. Existing invoicing and payments tests still pass unchanged except for the specified key-set additions. |
| 3 | Integration works for the main paths, with some friction. Examples: duplicated invoice-building logic in the run versus create, at risk of drift; an inconsistent error mapping on one path, e.g. a locked DB on cancel surfacing as 500; a serializer exposing `subscription` but not marking it read-only in one place; minor naive-datetime handling that tests happen not to catch. |
| 1 | Layers conflict. Examples: clients or admin can set invoice link fields; the run bypasses the finalize service and so breaks numbering or audit; migrations don't apply from an empty DB or conflict with models; the app ordering breaks `test_settings`; existing invoicing tests break or were edited to hide regressions; API and run produce inconsistent subscription states for the same action. |

---

## Transactional & Concurrency Correctness (weight: 2)

This dimension covers the correctness of locking, fresh reads, atomic scope and race handling. These are the core risk areas of this change.

- **Lock before read.** Each write takes its lock first: create locks the `Organization` row, and PATCH, cancel, `bill_next_period` and `resolve_conflict` lock the `Subscription` row. Only then do the role re-check and fresh `SELECT`s run. `block_statements` should show an `UPDATE` as the first statement.
- **Hook placement.** `hooks.before_transaction` is called before `atomic()` at the exact named points:
  - `subscriptions.create_subscription`
  - `subscriptions.change_price`
  - `subscriptions.cancel_subscription`
  - `subscriptions.billing_period`
  - `subscriptions.billing_conflict`
- **Transaction scope.** There is one `atomic()` per billed period, so a failure rolls back only that period's invoice, `invoice.finalized`, `subscription.renewed` and advance. Earlier periods stay committed.
- **Idempotent reruns.** `expected_start` and `current_period_start` comparisons make reruns safe (S1, S3). A period billed by another writer becomes `SKIPPED_ALREADY_BILLED` and is never double-billed.
- **Locked database.**
  - On the API, `api_lock_conflict` maps it to 409, and nothing is partially written: the sequence, counts and audit rows are unchanged.
  - In the run, it is caught only when `is_database_locked(exc)` is true. The period is counted as skipped and the run continues.
- **Uniqueness conflicts.** `IntegrityError` is handled only when the conflicting invoice actually exists. Resolution happens in a new atomic with a fresh lock, never inside the failed transaction. Unusable invoices are refused, never adopted or modified.
- **Concurrent cancels.** These yield exactly one state change and one `subscription.canceled` row.

| Score | Criteria |
|-------|----------|
| 5 | Every write path locks before its fresh reads, and statement-order tests prove it. Hooks sit outside the transaction at the spec'd points. Atomic scope is per period. The rerun and overlap scenarios (S1–S5) hold. Exception handling is narrow: only locked `OperationalError` and the verified `IntegrityError` are absorbed, and everything else propagates after rolling back just the current period. Nothing is left half-written on any failure path. |
| 3 | Locking and atomicity are mostly right, with a gap. Examples: one path reads before locking; `select_for_update` used inconsistently with the `lock_row` approach; `IntegrityError` handled without checking that the conflicting invoice exists; `resolve_conflict` running inside the broken transaction on one path. The main tests still pass. |
| 1 | Billing wraps the whole run or multiple periods in one transaction. Exceptions are broadly swallowed, e.g. bare `except Exception` or any `OperationalError`. Fresh reads are missing, so stale instances overwrite advanced periods. Races can double-bill or double-cancel. Locked-DB failures leave partial invoices, sequence bumps or audit rows. Concurrent cancels can return 500. |