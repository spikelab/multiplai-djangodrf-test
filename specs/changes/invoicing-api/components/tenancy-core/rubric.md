# Evaluation Rubric

Scoring: each dimension is scored 1–5. Intermediate scores (2, 4) are allowed when a submission falls between the described levels. Weighted total = Σ(score × weight) / Σ(weight).

Total weight: 8.

| Dimension | Weight |
|---|---|
| Spec Compliance | 3 |
| Code Architecture | 2 |
| Integration Coherence | 2 |
| Test Quality | 1 |

---

## Spec Compliance (weight: 3)

The WHEN/THEN scenarios across all ten capabilities, as allocated to Blocks 1–8. Verify these by reading the code and the matching test, not by trusting test names.

**Key checkpoints**

- **Token auth**
  - `POST /api/auth/token/` returns 200 `{"token"}`, and the same key on a second login.
  - Bad credentials and inactive users get 400 `non_field_errors`.
  - A missing password gets a field error. GET gets 405.
  - A bad token gets 401 `Invalid token.`.
  - Session and Basic auth give 401 with `WWW-Authenticate: Token`.
  - There is no register, users or signup route.
- **Rendering**
  - The API renders JSON only.
  - A browser `Accept` header gets JSON. `Accept: text/html` alone gets 406 as JSON, with no `<html`.
- **Status order and 404s**
  - The order is 401 → 404 → 403 → 405, through `required_role()` and `write_min_role()`.
  - A non-member and an unknown slug get byte-identical 404s.
  - Every `Http404` is normalized to `{"detail": "Not found."}`.
  - `Invalid page.` passes through unchanged.
- **Organization settings**
  - Any member reads them.
  - Only the owner PATCHes. Slug changes are ignored. `-1` gets 400 and `0` is allowed.
  - DELETE and PUT give 405 for the owner and 403 for everyone else.
  - `organization.updated` is written only on a real change.
- **Memberships**
  - Admin scope rules are enforced, along with the self-delete rule and the already-a-member and unknown-username 400s.
  - A no-op PATCH writes no row. A `username` sent on PATCH is ignored.
  - The last-owner 400 applies to delete and demote. An org with no owner is allowed.
  - Created, updated and deleted rows are written. The delete snapshot (`data` and `object_id`) is captured before the delete.
- **Customers**
  - Email uniqueness ignores case and is scoped per org, checked by the service and by a DB constraint.
  - An `IntegrityError` maps to the same 400.
  - Archive works once, and the second archive gets a 400. Default lists hide archived rows.
  - `include_archived`, `archived` and the `email` iexact filter work. Pagination is 50 per page.
- **Products**
  - Only admins and owners write.
  - Activation and deactivation rows are written. A rename writes no row.
  - Deactivating a product leaves its prices untouched.
- **Prices**
  - Currency is normalized.
  - `validate_price_fields` produces the exact messages.
  - `TenantPrimaryKeyRelatedField` rejects a product from another org.
  - After creation, only `active: false` is accepted, and every other change gets the fixed 400.
  - Equal values with `currency` normalized are accepted.
  - `price.deactivated` is written.
- **Audit log**
  - It is visible to admins and owners only, newest first.
  - It filters on the stored `object_type` and `object_id` with no lookup of the named record.
  - It is read-only through the API: 405 or 403 as specified.
  - The `record_event` JSON normalization works, and the row is rolled back with the caller's transaction.
- **Admin**
  - All six models are registered, unscoped and staff-only.
  - The Organization add form stores a default of 30.
  - Membership edits in admin are audited, including inline and bulk deletes.
  - Prices are immutable and cannot be deleted. Price add validation runs.
  - `organization` and `user` are fixed on change pages. The audit log is view-only.
- **Migrations**
  - The slug arrives in three migrations, and the data migration is reversible with collision suffixes and the `org` fallback.
  - `migrate` on an empty DB creates `authtoken_token`.
  - `makemigrations --check` reports no changes.
- **Frozen files**
  - `pyproject.toml`, `ci.yml`, `tests/test_smoke.py`, `config/views.py` and `manage.py` are unchanged.
  - `settings.py` changes only inside `INSTALLED_APPS` and `REST_FRAMEWORK`, and the final app order is correct.

| Score | Criteria |
|-------|----------|
| 5 | Every scenario in every block is implemented and has a matching test. Status codes **and** exact response bodies match the spec byte-for-byte, including the 405 `Method "<X>" not allowed.` text, the last-owner and price-immutability details, and the three distinct 409 details. Refused and failed writes provably leave data and AuditLog counts unchanged. Audit rows carry the exact action, object_type, object_id, from_state and to_state, and data snapshots. Frozen files are untouched and the `settings.py` diff is confined to the two allowed blocks. Migrations are three-step, reversible and produce the specified slugs. |
| 3 | Core flows work: token login, tenant resolution, role checks, CRUD on all resources, audit rows for the main events, and admin registration. However, there are gaps in edge scenarios. Examples: the role-fallback 403-vs-405 ordering is wrong for some viewsets; a no-op PATCH still writes an audit row; the price PATCH accepts equal but unnormalized values incorrectly; the admin bulk delete is not audited; a 404 body differs between non-member and unknown slug; the 406 path returns HTML. At most a few scenarios are untested. No frozen file is modified. |
| 1 | Major requirements are missing or wrong. Examples: tenants leak across organizations; session or Basic auth is still accepted; the last-owner rule is not enforced; prices are mutable; audit rows are missing or written outside the transaction; the slug is added in one migration or the data migration is irreversible; frozen files (`pyproject.toml`, `ci.yml`, `test_smoke.py`, `config/views.py`) are edited, or settings outside `INSTALLED_APPS`/`REST_FRAMEWORK` are changed. |

---

## Code Architecture (weight: 2)

**Standards to apply.** The project documents its own conventions in the task overview, and these override the generic baseline:

- **Layering**, as enforced by `tests/test_layering.py`:
  - `customers` and `catalog` may import `tenancy`.
  - `audit` may import `tenancy`, `customers` and `catalog`.
  - Any app may import `audit.services`. No other cross-app imports are allowed.
- **Seams** are reached via `from tenancy import hooks, locking`, so that monkeypatching works.
- **Guarded-write order:**
  1. `hooks.before_transaction`
  2. `atomic`
  3. `locking.lock_row`
  4. `recheck_caller`
  5. Fresh re-read and checks, in the shared order
  6. `update_fields` write
  7. `record_event`
- **Views versus services.** Views wrap service calls in `api_lock_conflict`. Services never catch `OperationalError`.
- **Clock.** `timezone.now()` is read via `django.utils.timezone`.
- **Models and querysets.**
  - Every model defines `__str__`.
  - Serializers and admin forms use explicit `fields`, never `__all__`.
  - Every list queryset has an explicit `order_by`.
  - `# noqa: DJ001` appears only on `AuditLog.from_state`, `AuditLog.to_state` and `Price.interval`.

**Fallback.** Apply the twelve-smell baseline only where the conventions above are silent. Phrase those findings as heuristics ("possible Feature Envy", "possible Duplicated Code"). Do not flag anything ruff (E, F, W, I, B, UP, DJ) already enforces.

Likely hotspots for the baseline:

- Possible Duplicated Code across the near-identical guarded-write services, where a shared helper may or may not be warranted.
- Possible Repeated Switches on role strings, instead of `ROLE_RANK` and `role_at_least`.
- Possible Primitive Obsession in the `"active"` and `"inactive"` state strings.
- Possible Speculative Generality in extra hook points or unused mixin parameters.
- Possible Refused Bequest in `PriceViewSet.partial_update` overriding `PatchUpdateMixin`. This is sanctioned by the spec, so only flag it if the override drifts further.

| Score | Criteria |
|-------|----------|
| 5 | Every documented convention is followed. Specifically: the layering test passes on the real code; every guarded write follows the seven-step order exactly; seams are imported as modules; services raise DRF exceptions and never catch `OperationalError`. Role logic lives only in `tenancy.roles`, `tenancy.permissions` and `tenancy.viewsets`, so new viewsets declare only `min_roles`. Shared pieces (`PatchUpdateMixin`, `TenantPrimaryKeyRelatedField`, `CurrencyField`, `catalog.validation`, `record_event`) are reused, not re-implemented, by the API and admin paths. Views stay thin and business rules live in services. Any baseline smells noted are minor and clearly judgment calls. |
| 3 | The structure is broadly right and the layering test passes. However, there are some deviations. Examples: one or two services check before locking, or skip `recheck_caller`. A view contains business logic that belongs in a service. Price validation is duplicated between the admin form and the serializer instead of calling `catalog.validation`. A role check is hand-coded with string comparisons in a few places. A seam is imported by name, so monkeypatching it silently fails. There are several moderate baseline smells. |
| 1 | The architecture undermines the design. Examples: cross-app imports violate the allowed graph, or the layering test is weakened to pass. Locking and rechecks are absent or out of order, so the fresh-read guarantees do not hold. Services catch `OperationalError` or swallow errors. `"__all__"` appears in serializers or forms. Permission logic is scattered per view. Tenant filtering is ad hoc rather than centralized in `resolve_tenant`/`get_queryset`. Widespread duplication or tangled modules make later components hard to add. |

---

## Integration Coherence (weight: 2)

How the layers fit together end to end:

- settings and URL routing;
- the tenant router;
- permission, viewset, serializer and service layers;
- the audit app;
- Django admin;
- migrations;
- the subprocess concurrency harness against a file-based SQLite DB.

| Score | Criteria |
|-------|----------|
| 5 | **Routing.** `config/urls.py` places the `org-settings` route before `include(tenant_router.urls)`. Every tenant viewset is registered on the single `tenant_router` with the specified basenames, and `resolve()` gives `org_slug` for all routes. **Context and serializers.** `get_serializer_context` supplies `organization`, which `TenantPrimaryKeyRelatedField` consumes. `read_serializer_class` gives consistent response shapes across create and PATCH. **Audit snapshots.** The API services and admin hooks write identical snapshots, via the same serializer data, with the same actions and states. **Migrations.** They form a clean graph across `tenancy`, `customers`, `catalog` and `audit`. A fresh DB migrates and `makemigrations --check` is clean. **Concurrency.** The subprocess harness uses `DJANGO_DB_PATH`, migrates, runs real threads with their own clients and connections, and reports the DB path it saw. Write locks serialize concurrent requests into the specified 200/400/403/404 outcomes with no 500s. **Admin.** Admin edits and API edits observe the same invariants: price immutability, a fixed organization, and audited memberships. |
| 3 | The layers connect and happy paths work end to end, but there are seams. Examples: one response shape differs between create and retrieve. Admin membership changes are audited on the single-object path but not via the inline formset or `delete_queryset`. The concurrency harness works, but the subprocess silently uses the default DB, or thread connections are not closed. A migration depends on model imports instead of `apps.get_model`. Router ordering works only by accident. |
| 1 | The layers are disconnected or contradictory. Examples: routes shadow each other (the org-settings route is unreachable or swallowed by the router). The `organization` context is missing, so the related-field check never runs. Admin bypasses the invariants the API enforces. Audit data differs in shape between the paths. Migrations conflict or require manual steps. Concurrency tests do not actually exercise concurrent writers on a shared file DB, or produce 500s. |

---

## Test Quality (weight: 1)

The tests live under:

- `tests/<app>/test_*.py`, with an `__init__.py` in each directory;
- `tests/test_settings.py`, `tests/test_migrations.py`, `tests/test_layering.py`, `tests/test_tenant_access.py` and `tests/test_admin.py`.

The support modules are `factories`, `api`, `concurrency`, `concurrent_runner`, `concurrent_scenarios`, `sql` and `clock`. They must not match the `test_*.py` pattern.

| Score | Criteria |
|-------|----------|
| 5 | **Observable outcomes.** Tests assert outcomes: exact status code **and** exact JSON body; DB state before and after (row counts, field values); AuditLog row contents. Refusal tests always prove that nothing changed. **Faithful fakes.** Monkeypatches target the real seams (`tenancy.hooks.before_transaction`, `tenancy.locking.lock_row`, `audit.services.record_event`, `customers.services.email_taken`). Each replacement honors the real contract: the hook mutates real DB state, and the lock raises a genuine `OperationalError("database is locked")`. Every such test asserts the HTTP result and DB state, not `.called`. **Lock order and concurrency.** Lock order is verified with `CaptureQueriesContext` and `tests.sql.block_statements`, which has its own unit test. Concurrency uses `threading.Barrier` with no fixed sleeps. **Style and isolation.** Tests are plain typed functions. Factories are plain functions that work with no arguments. The migration test drives `MigrationExecutor` forward and back. No production code exists solely for tests: the hook and lock seams are specified design. |
| 3 | Most scenarios are covered with real assertions, with some weaknesses. Examples: some refusal tests check only the status, not the body or the unchanged DB. A few tests assert only that a mock was called. Some edge cases are missing (byte-identical 404 comparisons, `Invalid page.` passthrough, inline-formset audit). The concurrency tests use `time.sleep` for coordination. A few untyped helpers or class-based tests remain. |
| 1 | Tests are shallow or misleading. Examples: they assert only mock calls or status codes. Fakes do not match the real contract, such as a lock stub raising a generic `Exception`. There are no before-and-after DB checks, and the concurrency tests are absent or are not really concurrent. Tests share mutable state or depend on order. Support modules are collected as tests. `tests/test_smoke.py` is edited to make tests pass. Many specified acceptance criteria have no test. |