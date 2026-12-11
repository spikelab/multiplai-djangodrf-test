# Evaluation Rubric

Weighted score = Σ(score × weight) / Σ(weights). The weights total 10: Spec Compliance 3, Code Architecture 2, Integration Coherence 2, Transactional Integrity & Concurrency 2, Test Quality 1. Scores of 4 and 2 fall between the anchors described below.

---

## Spec Compliance (weight: 3)

**Key checks, by block**

- **Periods**
  - `months_for` maps `month` to 1 and `year` to 12, multiplied by `interval_count`.
  - `boundary` clamps to `min(anchor_day, monthrange)`.
  - Each boundary is computed from the anchor day, not from the previous boundary. Anchor 31 gives Jan 31 → Feb 28 → **Mar 31**.
  - Time of day and UTC `tzinfo` are kept.
  - Leap-year cases are correct: 2028-02-29, and yearly anchor 29 gives 2029-02-28 and then 2030-02-28.
- **Model and migrations**
  - All fields are present, with `PROTECT` FKs and the `subscription_anchor_day_1_31` check constraint.
  - `__str__` uses the exact format.
  - `0001_initial` and `invoicing/0003_invoice_subscription` have the exact dependencies.
  - `Invoice.subscription` is nullable, `PROTECT`, with `related_name="invoices"`.
  - The `invoice_one_per_subscription_period` constraint exists.
  - `period_start` and `period_end` on `Invoice` are untouched.
- **Read API and admin**
  - Every member role can list and retrieve.
  - A non-member gets 404 `{"detail": "Not found."}`.
  - DELETE gets 405.
  - `SubscriptionAdmin` is view-only.
  - The Invoice admin and the invoice create/update serializers cannot set `subscription`, `period_start` or `period_end`.
  - `InvoiceReadSerializer` exposes `subscription` after `lines`.
- **Create**
  - Steps run in the specified order: hook → atomic → `lock_row(Organization)` → `recheck_caller` → re-read customer and price → validation.
  - Validation order is archived customer, then price inactive, then product inactive, then not recurring. Messages are literal.
  - Server-owned fields sent by the client are ignored.
  - `anchor = start.day`.
  - The first invoice is finalized with `issued_at = start`.
  - The line description uses a spaced en dash (U+2013).
  - Discount and tax are 0, and `due_at` follows the org's payment terms.
  - A `subscription.created` audit row is written: null → `active`, actor = requester.
- **PATCH**
  - Only `price` is applied.
  - The caller is re-checked before the fresh subscription read.
  - A price id outside the org gives 400 `INVALID_PK`, never 409, including on a canceled subscription.
  - A missing or same price is a no-op with no audit row, **before** the canceled check.
  - A canceled subscription gives 409 `ALREADY_CANCELED`.
  - `check_price_rules` runs, then the currency/interval/interval_count check, which gives `PRICE_MISMATCH`.
  - The audit row stores the price ids as strings.
- **Cancel**
  - `at_period_end` defaults to true.
  - `ALREADY_CANCELED` takes precedence over `ALREADY_SCHEDULED`.
  - An immediate cancel of a subscription already scheduled to cancel succeeds.
  - Period fields and invoices are never written.
  - `require_role` is honoured.
  - A deleted membership gives 404.
- **run_billing**
  - `--now` parsing: a naive value is read as UTC, an aware value is converted, and an invalid value raises `CommandError("Invalid --now value: <raw>")` before anything is billed.
  - Due subscriptions are listed in id order.
  - All outcome branches are handled as specified.
  - Missed periods are caught up.
  - Cancel at period end sets `canceled` with a null actor and creates no invoice.
  - `refusal_reason` uses the literal strings in the specified order. Archived customers and deactivated prices are **not** refusals.
  - Exactly one summary line is written in the exact format, and each refusal writes one stderr line.
- **Overlap**
  - A locked database counts as a skip and stops that subscription.
  - An `IntegrityError` is re-raised unless an invoice for `(sid, expected)` exists.
  - `resolve_conflict` checks its cases in the specified order.
  - `is_accepted_period_invoice` checks org, customer, currency and status ∈ {open, paid, uncollectible}.
  - `ADVANCED` counts nothing.
- **S1–S5**
  - Each test is present under its required name.
  - Each compares against `reference_run` on the specified tuple fields.

| Score | Criteria |
|-------|----------|
| 5 | Every WHEN/THEN scenario across all six blocks is implemented and has a test that checks it. This includes the ordering-sensitive rules: the no-op check before the canceled check in PATCH, `INVALID_PK` before 409, and the order of validation and refusal reasons. All literal messages, summary and stderr formats, constraint names and migration dependencies match exactly. Anchor-day arithmetic is correct for clamped months and leap years. All five stop-and-resume tests (S1–S5) exist under their required names and compare against `reference_run`. |
| 3 | The main flows work: create with a finalized first invoice, price change, both cancel modes, and a renewal run with catch-up and a summary line. Gaps remain in edge scenarios. Examples: the no-op path writes an audit row, a canceled subscription returns 409 for a foreign price, a boundary is chained from the previous day (Mar 28 instead of Mar 31), a message or format string is slightly off, a refusal reason is missing, or one or two of S1–S5 or the overlap scenarios are absent or only partly asserted. |
| 1 | Large parts of the spec are missing or wrong. Examples: no `run_billing` command or no catch-up, the first invoice is not finalized on create, periods ignore the anchor day, client-sent server fields are applied, roles are not enforced on writes, or the invoice link is writable through the API or admin. Many scenarios have no test. |

---

## Integration Coherence (weight: 2)

**Key checks**

- **Wiring**
  - `"subscriptions"` is appended to `INSTALLED_APPS` after `"payments"`.
  - `tenant_router.register("subscriptions", …)` is added.
  - `tests/test_layering.py` gains the `PACKAGES` entry and `ALLOWED["subscriptions"]`.
  - `INVOICE_KEYS` and `READ_KEYS` gain `"subscription"`.
- **Reuse of existing modules**
  - Existing pieces are reused, not reimplemented: `TenantGenericViewSet`, `TenantPrimaryKeyRelatedField`, `ReadFormMixin`/`ReadFormPatchMixin`, `PatchUpdateMixin`, `locking.lock_row`, `locking.api_lock_conflict`, `locking.is_database_locked`, `hooks.before_transaction`, `recheck_caller`, `audit_services.record_event`, `invoicing.admin.ViewOnlyAdmin`, `invoicing.builders`, and `invoicing.services.finalize_invoice`.
  - Invoicing is imported as a module (`from invoicing import services as invoicing_services`, `from invoicing import builders`) so tests can patch it.
- **API behaviour**
  - Error envelopes match the rest of the API: 400 field dicts, 403/404/409 `{"detail": …}`, and the read form returned from writes.
  - Datetimes come back as aware UTC, both through the API and from the database.
- **Cross-component effects**
  - Subscription-created invoices go through the normal invoice lifecycle: numbering via `InvoiceSequence`, an `invoice.finalized` audit row, and `due_at` from payment terms.
  - They show up correctly in the existing invoice read endpoints.
- **Build checks**
  - `ruff check`, `manage.py check`, the full `pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run` all pass.

| Score | Criteria |
|-------|----------|
| 5 | The subscriptions app plugs into the existing tenancy, catalog, customers, invoicing, payments and audit layers using only their public seams and conventions. All settings, URL, layering and key-set test updates are made, and the layering test passes with exactly the allowed imports. Subscription invoices are indistinguishable from other finalized invoices in numbering, audit, `due_at` and the read API. Error responses use the same shapes as the existing endpoints. The full repository check suite is green on a fresh clone. |
| 3 | The feature works end to end, but some integration is uneven. Examples: one existing helper is reimplemented locally (a local lock or role check), `finalize_invoice` is imported by name so the spec's patch targets don't take effect, one key-set test or the layering `ALLOWED` entry is missing or too broad, or one error path returns a non-standard body. Most build checks pass, with minor failures that are easy to fix. |
| 1 | The app bypasses existing layers. Examples: it writes invoice numbers or sequences directly, skips the finalize service, hand-rolls permission checks, or imports from disallowed packages. Or the wiring is incomplete: the app is not installed, the route is not registered, or a migration conflicts or is missing. Existing invoice tests break, or the build checks fail. |

---

## Transactional Integrity & Concurrency (weight: 2)

**Key checks**

- **Lock before read**
  - The write lock is the first statement: an `UPDATE tenancy_organization` on create, an `UPDATE subscriptions_subscription` on PATCH, cancel and billing.
  - Every membership, customer, price, product and subscription SELECT comes after the lock.
  - Services trust only `pk` from incoming instances and re-read fresh state, so a stale instance cannot overwrite an advanced period.
- **Hook placement**
  - `hooks.before_transaction` is called outside and before `atomic()` at every specified point.
- **All-or-nothing writes**
  - Each create and each billed period is all-or-nothing: subscription row, invoice, line, sequence bump, `invoice.finalized` row and `subscription.renewed` row.
  - A failure leaves the `InvoiceSequence` row and the audit count unchanged.
  - Earlier periods stay committed when a later period fails.
- **Locked-database handling**
  - `OperationalError` "database is locked" maps to 409 `SUBSCRIPTION_LOCKED` in the API and to a skip in the run.
  - Any other `OperationalError` is re-raised.
  - `InvoiceStateConflict` from finalize surfaces as 409 in the API and ends the run.
- **Uniqueness conflicts**
  - The `IntegrityError` is caught outside the broken atomic.
  - `resolve_conflict` runs in a fresh `atomic()` with its own lock and re-read.
  - The run never adopts an unusable invoice.
- **Concurrent cancels**
  - Two concurrent immediate cancels produce one 200 and one 409, no 500, and exactly one canceled row.
  - The scenario closes connections in each thread.

| Score | Criteria |
|-------|----------|
| 5 | Every write path takes the lock first, re-reads inside the transaction, and re-checks the caller's role inside it. Transaction boundaries match the spec exactly: one atomic per create and one per billed period, with a separate atomic for conflict resolution. Failures roll back the sequence bump and audit rows. Exception handling is narrow: only locked-database errors and the confirmed uniqueness conflict are absorbed, and everything else propagates. The tests show this through statement-order checks with `block_statements`, races injected through the hooks, and the threaded scenario. |
| 3 | Locking and atomicity are mostly right, with one weak spot. Examples: one service reads before locking, the role re-check happens outside the transaction, a broad `except Exception` or `except OperationalError` hides non-lock errors, or the `IntegrityError` path doesn't confirm the existing invoice before skipping. Alternatively, the behaviour is correct but the statement-order or rollback tests are missing. |
| 1 | Race conditions are unhandled. Examples: decisions are made on stale in-memory instances, the lock is missing, invoice and period advance commit separately (allowing double billing or gaps), locked-database errors surface as 500s, or the conflict handler catches `IntegrityError` inside the broken atomic. Concurrent cancels can produce a 500 or two audit rows. |

---

## Code Architecture (weight: 2)

**Repo standards take precedence.** The repository documents its own structure, and that wins over the generic baseline:

- The import boundaries enforced by `tests/test_layering.py` (`ALLOWED`).
- The existing seam patterns: `hooks`, `locking`, `recheck_caller`, `ReadForm*` mixins and `ViewOnlyAdmin`.
- The decomposition this spec mandates: `periods.py`, `services.py`, `invoices.py`, `billing.py` and `messages.py`.

Do not flag anything those standards endorse. For example, `save_fields` and `hooks.before_transaction` are spec-required seams, not speculative generality or test-only methods.

**Baseline heuristics for everything else.** For areas the repo doesn't cover, use the baseline smells as heuristics and phrase findings as "possible X". Areas to look at:

- **`periods.py`** should be pure and free of the ORM.
- **Views** should stay thin, delegating to services.
- **Messages and refusal reasons** should be built from constants rather than scattered string literals (possible Duplicated Code or Primitive Obsession).
- **`OutcomeKind` and `SubscriptionStatus`** should be used instead of bare strings (possible Primitive Obsession).
- **Shared cancel-at-period-end logic** appears in both `bill_next_period` and `resolve_conflict`. Look for possible Duplicated Code; extracting a helper is welcome.
- **Outcome handling in `run`** should stay readable, without repeated if-chains on the outcome kind (possible Repeated Switches).
- **Subscription → price → product navigation** should not spread across layers (possible Message Chains).
- **`billing.py`** should not mix CLI parsing with billing logic (possible Divergent Change).

| Score | Criteria |
|-------|----------|
| 5 | The modules follow the spec's decomposition and the repo's layering rules exactly. Period arithmetic is pure and reusable. Services own the transactions and rules, views and the command are thin adapters, and messages and reasons are centralised. Domain concepts use enums and dataclasses (`OutcomeKind`, `PeriodOutcome`, `Summary`). Shared logic, such as cancel-at-period-end and the audit-event recording, lives in one place. No baseline smells are notable beyond what the repo endorses. |
| 3 | The structure is sound overall, with a few possible smells. Examples: the cancel-at-period-end branch is duplicated between billing and conflict resolution, some message literals are inlined, outcome kinds are compared as strings in places, or the command handler contains some billing logic. None of these blur module boundaries or break layering. |
| 1 | Boundaries are blurred. Examples: business rules live in views or serializers, period math is embedded in several places, billing logic sits inside the management command, invoicing internals are reached into directly instead of through `builders` and `services`, or the layering test fails. Several smells are significant (duplicated validation chains, large divergent modules, magic strings throughout). |

---

## Test Quality (weight: 1)

**Key checks**

- **Assertions on observable outcomes**
  - Tests assert HTTP status and body, re-read the database (`refresh_from_db` or a fresh query), and check invoice and subscription counts, `InvoiceSequence` state, audit rows (action, actor, from/to), and stdout/stderr lines.
- **Faithful mocks**
  - Patches target only the spec's seams: `invoicing.services.finalize_invoice`, `invoicing.services.bump_sequence`, `invoicing.builders.build_invoice` and `subscriptions.services.save_fields`.
  - They raise the real collaborators' exceptions: `OperationalError("database is locked")` and `InvoiceStateConflict(...)`.
  - Success paths run the real finalize logic.
- **Deterministic time**
  - The clock is frozen with `tests.clock.freeze` or an explicit `--now`.
  - The concurrency scenario uses `threading.Barrier`, with no fixed sleeps.
- **Edge cases**
  - Month-end clamping, leap years, yearly anchor 29, cross-org ids, a deactivated price or product that is still billed, and all four unusable-invoice kinds are covered.
- **Reference comparisons**
  - Comparisons use `reference_run`, which rolls back fully.
  - S1–S5 compare the specified tuple sets rather than spot-checking a single invoice.

| Score | Criteria |
|-------|----------|
| 5 | The tests check behaviour through outcomes: responses, fresh database reads, audit rows, sequence state and command output. Every rollback test proves nothing was written, including the sequence and audit counts. Mocks honour the real exception contracts, and success paths use real collaborators. Time is deterministic and there are no sleeps. Edge cases and race injections are thorough. The reference-run comparisons are exact and the helpers are reusable. |
| 3 | The tests cover the main scenarios with meaningful assertions, but have gaps. Examples: some rollback tests check only the status code and not that the database is unchanged, a few tests rely on in-memory instances, some edge cases (leap year, foreign-org ids on a canceled subscription) are missing, or mock setup is heavy in places but still followed by outcome assertions. |
| 1 | The tests mostly interrogate mocks (`assert_called_once`, `.called`) without asserting outcomes. Mocks raise exceptions the real code never raises, or stub out finalize so the invoice lifecycle is never exercised. Fixed `time.sleep` calls are used for concurrency. Production methods are added only for tests beyond the spec's seams. Stop-and-resume and overlap behaviour is untested. |