# Evaluation Rubric

Scoring: each dimension is scored 1–5. Scores 4 and 2 are allowed for work that falls between the described levels. The weighted total is Σ(score × weight) / Σ(weights).

| Dimension | Weight |
|-----------|--------|
| Code Architecture | 2 |
| Test Quality | 1 |
| Spec Compliance | 3 |
| Integration Coherence | 2 |
| Transactional Safety & Tenant Isolation | 2 |

---

## Code Architecture (weight: 2)

This change documents its own structural standards in `tasks.md`. Score against those first:

- **Guarded-write sequence.** `hooks.before_transaction` → `atomic()` → `locking.lock_row` → `recheck_caller` → fresh re-read and ordered checks → write changed fields only → `record_event`. The view wraps the call in `api_lock_conflict`.
- **Seams.** Services reach hooks and locking through `from tenancy import hooks, locking`, and call `timezone.now()` through `django.utils.timezone`.
- **Layering.** `customers` and `catalog` may import `tenancy`. `audit` may import `tenancy`, `customers` and `catalog`. Any app may import `audit.services`. No other imports between project apps are allowed.
- **Shared pieces.** `TenantViewSetMixin` and `TenantGenericViewSet`, `PatchUpdateMixin`, `TenantPrimaryKeyRelatedField`, `CurrencyField` and `catalog.validation` are each defined once.
- **Models and serializers.** Every model has `__str__`. Serializers and admin forms list `fields` explicitly. Every list queryset has an explicit `order_by`.
- **Edit boundary.** In `config/settings.py`, only `INSTALLED_APPS` and `REST_FRAMEWORK` change. `config/urls.py` may change. Nothing else outside the new apps and tests changes.

Where these documented rules are silent, the fallback twelve-smell baseline applies as labelled heuristics. Write "possible Duplicated Code", "possible Feature Envy" and so on, and never treat a smell as a hard violation. Suppress any smell that the documented conventions endorse; for example, the hook seam with one production caller is not Speculative Generality. Skip anything ruff already enforces.

| Score | Criteria |
|-------|----------|
| 5 | Every guarded write in every service (settings, memberships, customers, products, prices) follows the documented seven-step sequence in the stated order. The seams are reached through module attributes, so monkeypatching `tenancy.hooks.before_transaction` and `tenancy.locking.lock_row` takes effect. Business rules live in `services.py`: last-owner, admin scope, email clash, price immutability and activation audit. Views stay thin: resolve, validate, call the service inside `api_lock_conflict`, serialize. `required_role()` and `write_min_role()` are implemented once in `TenantViewSetMixin` and driven by `min_roles`, with no per-viewset role if-chains. `PatchUpdateMixin` is reused, not copied. The only override is `PriceViewSet.partial_update`, which is justified because it passes raw data. Currency and price-shape rules live in `catalog.validation` and are reused by both the DRF serializer and the admin form. Import directions pass the `ast` layering test, with `audit.services` as the only cross-app exception. `config/settings.py` changes are confined to the two allowed blocks. `pyproject.toml`, `tests/test_smoke.py` and CI are untouched. Names carry domain meaning: `recheck_caller`, `email_taken`, `lock_row`, `record_event`. |
| 3 | The sequence is mostly followed, with one or two services deviating in a non-breaking way. For example, a check is made before the lock, or a module function is imported by name so one seam can't be patched in a single place. Some logic leaks into views or serializers. One or two possible smells appear, such as possible Duplicated Code across the role-check or audit-snapshot code in the three apps, or possible Repeated Switches on role strings outside `ROLE_RANK`/`role_at_least`. The layering test passes, but with a widened allowlist or a contrived workaround. Edits outside the allowed files are minor and harmless. |
| 1 | No consistent guarded-write pattern: locks, rechecks and audit calls are ad hoc, missing, or in the wrong order. Business rules are scattered across views, serializers, signals and admin, so changing a rule needs Shotgun Surgery. Imports between apps break the layering rules: for example `tenancy` imports `customers`, or `audit` models import service code. Seams are bypassed, for example through direct `from tenancy.locking import lock_row`. Forbidden files are edited: middleware, `DATABASES`, `pyproject.toml`, `test_smoke.py`, CI. Models lack `__str__` or use `fields = "__all__"`. |

---

## Test Quality (weight: 1)

| Score | Criteria |
|-------|----------|
| 5 | Tests are plain, fully type-hinted functions in `tests/<app>/test_*.py`, with `__init__.py` in each directory. They assert observable outcomes: exact status codes, exact JSON bodies, fresh DB reads after refused writes, and AuditLog counts and row contents. Every refused write asserts that nothing changed. Fresh-read tests use the real `before_transaction` hook to mutate state between the first check and the transaction, then verify the outcome. Lock-conflict tests patch `lock_row` to raise a real `OperationalError("database is locked")` and verify the 409 body and unchanged state. They also cover the case where `api_lock_conflict` re-raises other `OperationalError`s. Concurrency tests run in a subprocess against a file-based SQLite database, using `threading.Barrier(2)` and no fixed sleeps. They assert the pair of responses and the exact audit row count, and assert the DB path equals `tmp_path/db.sqlite3`. The lock-order test inspects real SQL through `CaptureQueriesContext`. The migration test runs forward, backward and back to the leaf through `MigrationExecutor`, calling `build_graph()` each time. Factories are plain functions. No production method exists only for tests. |
| 3 | Most acceptance criteria have tests with real assertions. However, some refusal tests check only the status code and not that state and audit are unchanged. Or a few tests lean on mock-call assertions (`assert_called_*`) where a DB read would show the outcome. Or the concurrency harness works but uses short sleeps or lacks the stderr-on-failure message. Some edge cases are missing, such as `?page=99` with one customer, the duplicate email bypassing `email_taken`, or the `--noinput` superuser. |
| 1 | Tests mostly interrogate mocks or check only `status_code == 200`. Mock setup outweighs assertions. Mocks do not honor the real contract: for example a patched `lock_row` returns a value instead of raising like SQLite. No concurrency, fresh-read or lock-conflict tests exist, or they use in-memory SQLite or fixed `time.sleep`. `tests/test_smoke.py` is edited. Production code gains test-only branches or methods. |

---

## Spec Compliance (weight: 3)

| Score | Criteria |
|-------|----------|
| 5 | All WHEN/THEN scenarios in the ten capability specs are implemented and tested, with the exact bodies the tasks give. **token-auth:** 200 `{"token"}`, the same key on a second login, the 400 `non_field_errors` cases, 405 on GET, 401 `Invalid token.`, no register routes. **api-platform-settings:** the session and Basic credentials each get 401 with `WWW-Authenticate: Token`. JSON-only rendering gives 406 for `text/html` and 200 JSON for the browser Accept string. Middleware and SQLite are unchanged. `PageNumberPagination` holds 50 per page. `INSTALLED_APPS` is in the stated order. **health-endpoint:** unchanged. **tenant-access:** byte-identical 404 for a non-member or unknown slug. `required_role()` falls back to viewer for reads, to owner for undeclared unsafe actions, and to `write_min_role()` for methods not offered, which gives 405 or 403 depending on rank. `Http404` becomes `NotFound()` and `Invalid page.` is untouched. **organization-settings:** owner-only PATCH, ignored `slug`, `min_value=0`, no create, PUT or DELETE route. **memberships:** checks in the order exists → admin scope → already-member → no-op → last owner, with the exact messages. **customers:** case-insensitive unique email by both the check and the DB constraint, archive semantics, default list filtering, `include_archived` and `archived` filters. **catalog:** product activation audit. Price validation messages are exact. Price immutability compares normalized values without a product lookup. **audit-log:** model fields, snapshot rules, admin/owner read access, filters on stored values, read-only API. **operator-admin:** six unscoped registrations, price immutability and no delete, view-only audit, fixed organization and user, audited membership edits including inline and `delete_queryset`. **migrations-and-checks:** three-step slug migration with the `-2`/`-3` and `org` fallback and a reverse, `makemigrations --check` clean, system check clean at WARNING. |
| 3 | The core flows work: login, tenant resolution, settings read and PATCH, memberships with the last-owner rule, customer CRUD and archive, product and price create and deactivate, audit read, admin registrations. Several exact-body or edge scenarios are missing or diverge. Examples: 404 bodies differ between a non-member and an unknown slug. The 405 vs 403 split for methods not offered is wrong for one viewset. A no-op PATCH writes an audit row. The price PATCH looks up `product`. The admin inline does not audit. The slug migration lacks a reverse or the clash suffixing. |
| 1 | Major requirements are missing or wrong. Session or Basic auth still works on the API. Cross-tenant data is reachable. The last-owner rule is not enforced. Prices are mutable after creation. Audit rows are missing for audited actions, or written for refused ones. Organization create or delete routes exist. Admin is tenant-scoped, or lets prices or audit rows be deleted. The slug is added in a single migration, or `makemigrations --check` reports changes. |

---

## Integration Coherence (weight: 2)

This dimension covers whether the HTTP API, the service layer, Django admin, the audit trail, settings and migrations behave as one system with consistent contracts.

| Score | Criteria |
|-------|----------|
| 5 | Every tenant viewset is registered on the single `config.urls.tenant_router`, mounted at `api/orgs/<slug:org_slug>/`. The org retrieve/PATCH route comes before `include(tenant_router.urls)`, and `resolve()` gives `org_slug == "acme"` for all six paths. Error contracts are uniform across viewsets: 401 + `WWW-Authenticate: Token`, 403 permission body, 404 `{"detail": "Not found."}`, 405 `Method "<X>" not allowed.`, 409 with the resource-specific detail, 400 field dicts. Every list is paginated with `count`, `next`, `previous` and `results`. Audit rows written by services and by admin hooks (`save_model`, `delete_model`, `delete_queryset`, `save_formset`) have the same shape: `MembershipSerializer`/`CustomerSerializer`/`ProductSerializer`/`PriceSerializer` data normalized through `JSONRenderer`, the right states, and `object_id` captured before delete. The API audit-log endpoint shows these rows newest first and filters them. Admin price rules reuse `catalog.validation`, so the API and admin refuse the same inputs with the same messages. `INSTALLED_APPS` order, the migration dependencies (`audit` → `tenancy`, `customers`, `catalog`; `catalog/0002` → `0001`), and the subprocess harness (`migrate` from a template copy) work together. A fresh clone passes `ruff`, `check`, `pytest`, a `migrate` to an empty file and `makemigrations --check`. The concurrency runner uses the same settings module and `DJANGO_DB_PATH` as production. |
| 3 | The pieces integrate, but with seams that show. One viewset returns a non-standard 404 or 405 body, or misses pagination. Admin-made membership changes write audit rows with a different `data` shape, or a different actor handling, from the API. Admin price validation duplicates the rules instead of calling `catalog.validation`. The migration graph works but needs a manual step on a fresh database, or the concurrency harness depends on test-runner state. |
| 1 | The surfaces disagree. Admin bypasses rules the API enforces: edits immutable prices, changes `organization`, or writes no audit rows. Audit rows from different writers are incompatible, or don't appear in the audit-log endpoint. Routes are mounted inconsistently, so some tenant viewsets sit outside `/api/orgs/<slug>/`. A migration order or `INSTALLED_APPS` order makes `migrate` fail on an empty database. The full gate fails on a fresh clone. |

---

## Transactional Safety & Tenant Isolation (weight: 2)

This dimension covers correctness under concurrency and across tenants: SQLite write locks, fresh-read rechecks, atomic audit writes and organization scoping.

| Score | Criteria |
|-------|----------|
| 5 | `lock_row` (`UPDATE ... SET pk = pk`) is the first statement inside each service transaction, on the right row. The organization row is locked for settings, memberships, customer create and update, and product and price create. The resource row is locked for customer archive, product PATCH and price PATCH. All checks read after the lock, as the `CaptureQueriesContext` test proves. `recheck_caller` re-reads membership and role under the lock and raises `NotFound`/`PermissionDenied`. The last-owner count is taken under the lock, so the concurrent demote, remove and mutual-demote scenarios leave exactly one owner with no 500. `record_event` runs in the same `atomic()`, so a raise rolls back both the write and the audit row. A `database is locked` error becomes a 409 and nothing else is swallowed. Email uniqueness is enforced by `Lower("email")`+org `UniqueConstraint` with a nested `atomic()` that maps `IntegrityError` to 400. Every queryset filters by `self.organization`. `TenantPrimaryKeyRelatedField` scopes related ids. A body `organization` is ignored. Cross-tenant ids get 404 or the `Invalid pk` 400, never data leakage. Every FK is `PROTECT` and the admin delete is refused. Only changed fields are saved (`update_fields`). |
| 3 | Locking and rechecks exist for most writes, but one path checks before locking, or reads the target before the lock. As a result one concurrency scenario is flaky or produces a duplicate audit row. Tenant scoping is correct for querysets, but a related-field or body-`organization` path relies on a later check rather than on scoped lookup. `IntegrityError` mapping is present for create but missing for PATCH. |
| 1 | There are no row locks, or `select_for_update` is relied on alone, which is a no-op on SQLite. Rechecks run on stale objects. Concurrent requests can remove the last owner, double-write audit rows or return 500. Audit rows are written outside the transaction or after commit. `OperationalError` is broadly swallowed. Querysets are unscoped, or a client-supplied `organization` is honored, so data crosses tenants. FKs cascade-delete tenant data. |