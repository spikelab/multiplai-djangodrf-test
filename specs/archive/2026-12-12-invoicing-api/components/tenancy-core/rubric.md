# Evaluation Rubric

## Code Architecture (weight: 2)

Score against the project's own documented standards first. Here those are the layering in the change's design: views → services → `tenancy.guard`/`tenancy.locking`/`tenancy.hooks` → models, and the import graph that `tests/test_layering.py` enforces. Only where the repo documents nothing, fall back to the twelve-smell baseline. Treat each smell as a labelled heuristic ("possible Feature Envy") and never as pass/fail on its own.

Do not flag design elements the change itself requires:
- the `hooks.before_transaction` seam, which is not Speculative Generality;
- `Role` as `TextChoices`;
- `PatchUpdateMixin` defining only `partial_update`;
- `TenantGenericViewSet` as the shared base.

Skip anything ruff already enforces.

| Score | Criteria |
|-------|----------|
| 5 | **Business rules sit in services and views stay thin.** Every guarded write lives in a `*/services.py` function. Each runs the same sequence in this order: hook, then `atomic()`, then `lock_row`, then `recheck_caller`, then fresh re-read, then validate, then save, then audit. Views only parse input, call the service inside `api_lock_conflict(...)`, and serialize the result. |
| | **Each cross-cutting rule exists once.** The membership-scope rule is only in `may_manage_membership`. Role comparisons go only through `Role`/`ROLE_RANK`/`role_at_least`, with no role-string literals compared in services. Membership audit rows are written only by `audit_membership_created/updated/deleted`. Price field rules are only in `catalog/validation.py`, shared by `PriceSerializer` and `PriceAddForm`. Tenant FK scoping is only in `TenantPrimaryKeyRelatedField`. |
| | **Module boundaries hold.** `customers` and `catalog` import only `tenancy` and `audit.services`. `tenancy` imports only `audit.services`. `audit` holds no domain logic. `TenantViewSetMixin` owns tenant resolution, `required_role` and `write_min_role`, with no per-viewset overrides. Names match the spec's interfaces. No dead code or test-only production methods. |
| 3 | **The layering broadly holds but has some leaks.** Examples: one or two views do validation or lock handling that belongs in a service; a role string is compared directly in one place; minor duplication, such as two services building the same audit snapshot inline; `write_min_role` logic is partly special-cased per viewset. The layering test passes, but some possible smells exist, such as Duplicated Code across services or Feature Envy in an admin hook reaching into serializer internals. |
| 1 | **The structure is broken.** Business logic sits in views or serializers. The lock/recheck sequence is copy-pasted inconsistently or missing in places. The admin writes audit rows through its own `record_event`/`MembershipSerializer` calls instead of the shared recorders. Membership-scope or price-validation rules are duplicated with divergent behaviour. Circular or forbidden imports violate the layering. Tenant filtering is scattered ad hoc instead of being in the base viewset and queryset. |

## Test Quality (weight: 1)

| Score | Criteria |
|-------|----------|
| 5 | **Tests check observable behaviour.** They assert exact status codes and exact JSON bodies: byte-identical 404 bodies, exact DRF error messages, and 405 `Method "X" not allowed.`. They also assert DB state after the call: row counts, field values, and the AuditLog count unchanged on refusal or rollback. |
| | **Patches are used only to inject faults.** Patches such as `lock_row` raising `OperationalError("database is locked")`, `email_taken` returning `False`, or `record_event` raising on a given call always come with assertions on the HTTP result and on persisted state. Nothing asserts only `.called` or `assert_called_*`. |
| | **Fresh-read rechecks use the real hook seam.** They use `tenancy.hooks.before_transaction` with real DB mutations, not mocks of the guard. |
| | **Concurrency is real.** Tests use the file-DB subprocess harness with `threading.Barrier(2)` and no fixed sleeps. They assert that no response is 500, plus the exact winner and loser outcomes and the exact audit-row counts. |
| | **Other edge cases are covered.** These include: the slug backfill forward and reverse through `MigrationExecutor`; pagination boundaries (51 items, `?page=99`); the audit `object_id` junk values; the price PATCH parse cases (`1999.5`, `true`, `"1999.0"`); and lock order checked through `CaptureQueriesContext`/`block_statements`. |
| | **Factories are plain functions** that save one row each. |
| 3 | **Most scenarios are tested with outcome assertions, but there are gaps.** Examples: some refusal tests check the status but not that state and AuditLog are unchanged; 404 bodies are compared loosely rather than byte-identically; a few tests over-mock collaborators; concurrency is covered for only some races; edge cases such as non-numeric `object_id` or PATCH parse ambiguity are partly missing. |
| 1 | **Tests do not verify behaviour.** Tests mainly interrogate mocks, or mock setup outweighs assertions. Mocks don't honour the real contract, for example a patched `lock_row` that raises a non-`OperationalError`. Concurrency is "tested" with `time.sleep` or not at all. Refusal paths do not check persisted state. Production code gained methods solely for tests. Many listed acceptance tests are missing. |

## Spec Compliance (weight: 3)

| Score | Criteria |
|-------|----------|
| 5 | **Every WHEN/THEN scenario across all ten capability specs is implemented and has a test,** including all of the following. |
| | **Settings and auth.** `REST_FRAMEWORK` holds exactly the listed keys. `INSTALLED_APPS` has its final order. MIDDLEWARE, DATABASES and AUTH_USER_MODEL are unchanged. The API is token-only (session and Basic give 401 with `WWW-Authenticate: Token`). Rendering is JSON-only (`text/html` gives 406 as JSON). No signup routes exist. |
| | **Tenant access.** The order is 401, then the identical 404 for non-member or unknown slug, then the role check. `required_role`/`write_min_role` follow the spec's fallbacks, giving 405 at or above the write minimum and 403 below it. Querysets and related-id fields are scoped to the organization. Server-set fields are read-only. |
| | **Organization settings and memberships.** Settings PATCH is owner-only, the slug is immutable, and there are no create, replace or delete routes. Memberships follow the admin-scope rule, anyone may leave, the last-owner 400 applies, username is ignored on PATCH, and unchanged PATCHes write no audit row. |
| | **Customers.** Email is unique per organization ignoring case, enforced on the fresh read and backed by the constraint, with `IntegrityError` mapped to the same 400. Archived customers are hidden by default, the listed filters work, archive is 200 then 400 on a repeat, and the archive audit row holds a snapshot. |
| | **Products and prices.** Products: admin-only writes and activation audit rows. Prices: creation rules, currency upper-cased, and only `active: false` allowed after creation, compared against the fresh read after parsing with the serializer's field objects. |
| | **Audit log and admin.** The audit log is admin-only, newest first, with stored-value filters that never return 400 or 404, and is read-only through the API. Admin registrations are unscoped, with inline first-owner support, audited membership changes including `delete_queryset` all-or-nothing, an immutable Price change page, a validating Price add form, and a view-only AuditLog. |
| | **Migrations and checks.** The slug arrives in three migrations with a reversible backfill. `catalog` has a single initial migration. `makemigrations --check` is clean. The CI file, `tests/test_smoke.py`, `config/views.py` and the pyproject sections are unchanged. |
| 3 | **Core flows work, but some scenarios are missing, untested or slightly off.** Examples: an error message text differs; a 404 body differs between non-member and unknown slug; 403 is returned where 405 is specified, or the reverse; an audit row is written for a no-op change; one concurrency race can still produce 500; or an admin path skips auditing. |
| 1 | **Major requirements are absent or wrong.** Examples: session or Basic auth still accepted; the browsable API still enabled; tenant data leaks across organizations; the last-owner rule missing; prices mutable after creation; the audit log writable or unscoped; the slug migration not split or not reversible; or protected files such as `test_smoke.py`, the CI file or MIDDLEWARE modified. |

## Integration Coherence (weight: 2)

| Score | Criteria |
|-------|----------|
| 5 | **The settings, URL wiring, models, migrations, services, API viewsets and Django admin form one consistent system.** |
| | **URL wiring.** The settings route is defined before `include(tenant_router.urls)` at `api/orgs/<slug:org_slug>/`. All five viewsets are registered on the single `tenant_router`, and `resolve()` yields `org_slug` for all six paths. `admin/` and `api/health/` are untouched. |
| | **API and admin produce identical audit rows** for the same membership change, through the shared recorders. Admin is explicitly exempt from the last-owner rule, but API-side invariants hold everywhere else. |
| | **Validation is shared.** The Price add form and the API reject the same inputs with the same messages, including `interval_count` ≥ 1 and foreign-product `Invalid pk`. |
| | **Lock and conflict messages are consistent.** They match the row actually locked ("organization" vs "customer"/"product"/"price"), and `api_lock_conflict` converts only locked-database errors to 409. |
| | **Database and harness integrity.** `PROTECT` FKs make admin deletes of referenced rows fail safely. The concurrency subprocess honours `DJANGO_DB_PATH`. Every command run from a fresh clone passes (ruff, check, pytest, migrate, makemigrations --check) with no network services. |
| 3 | **The pieces work together, with minor seams.** Examples: an admin form message diverges slightly from the API's; a lock-conflict message names the wrong resource; the router order works but is fragile; one admin path audits through a different code route with equivalent output; or the fresh-clone run needs a manual step. |
| 1 | **Layers disagree.** Examples: admin and API enforce different price or membership rules; admin edits skip auditing, or audit with a different data shape; a viewset is not registered or shadows the settings route; migrations do not match the models; `makemigrations --check` reports changes; or the test suite passes only against an in-memory DB while the concurrency harness or a fresh clone fails. |

## Concurrency & Data Integrity (weight: 2)

| Score | Criteria |
|-------|----------|
| 5 | **Every guarded write takes the right lock before any re-read.** It does `lock_row` on the specified row inside `atomic()` before re-reading any data it depends on: Organization for settings, memberships, creates and customer edits; Customer for archive; Product or Price for their PATCHes. Captured SQL shows the `UPDATE "tenancy_organization"` first in the block. |
| | **Every rule is checked on the fresh read.** `recheck_caller` re-reads the caller's membership with `select_for_update()`, giving 404 if missing or 403 if the rank is too low. Target existence, the last-owner count, email clashes, already-archived and price immutability are all evaluated on post-lock data. |
| | **Races resolve deterministically and never return 500.** Losers get 400, 403 or 404 as specified. Identical concurrent changes write exactly one audit row. |
| | **Audit rows commit or roll back with the change.** They are written in the same transaction, so a `record_event` failure rolls back the change. Delete rows capture the pk and serializer data before `delete()`. Snapshots are JSON-normalized and later edits do not alter them. |
| | **DB constraints back up the service checks.** These are the CheckConstraints, the per-organization case-insensitive email unique constraint, the membership unique constraint, and PROTECT FKs. |
| 3 | **Locking and rechecks exist on most paths, but some gaps remain.** Examples: a re-read happens before the lock on one path; one service skips `recheck_caller`; an `IntegrityError` surfaces as 500 in a rare race; an audit row is written outside the change's transaction on one path; or one concurrency scenario is flaky. |
| 1 | **Writes are not protected.** They rely on request-time data without locking or rechecking. Concurrent requests can produce 500s, duplicate audit rows, zero owners or duplicate emails. Audit writes are not transactional with the change. Lock errors are not converted to 409, or every `OperationalError` is converted indiscriminately. |