# Evaluation Rubric

Weighted score = Σ(score × weight) / Σ(weight). Total weight = 8.

| Dimension | Weight |
|-----------|--------|
| Spec Compliance | 3 |
| Code Architecture | 2 |
| Integration Coherence | 2 |
| Test Quality | 1 |

---

## Spec Compliance (weight: 3)

Score this against the WHEN/THEN scenarios in the eleven spec capabilities: api-platform-settings, token-auth, health-endpoint, tenant-access, organization-settings, memberships, customers, catalog, audit-log, operator-admin and migrations-and-checks. Score it also against the acceptance criteria of tasks 1–11.

Check exact status codes and byte-identical bodies, for example:
- `{"detail": "Not found."}`
- `{"detail": "Method \"DELETE\" not allowed."}`
- `{"detail": "The organization must keep at least one owner."}`
- `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- the 409 lock-conflict messages for each resource

| Score | Criteria |
|-------|----------|
| 5 | Every scenario is implemented and covered by a test that asserts the exact status and body, including these: **Auth.** The API is token-only and JSON-only. Session and Basic each get 401 with `WWW-Authenticate: Token`. `Accept: text/html` gets 406 JSON. The `INSTALLED_APPS` order, the exact `REST_FRAMEWORK` keys, and unchanged `MIDDLEWARE`/`DATABASES` all hold. **Tenant access.** Responses come in the order 401 → 404 → role check. Unknown slugs and non-members get the same 404. **Role defaults.** An undeclared unsafe action falls back to owner. An undeclared read falls back to viewer. A method not offered gets 405 at or above the write minimum and 403 below it. **Memberships.** Admin scope is enforced. Self-leave works. The last-owner rule holds under every path, including two-owner races resolving to 200/400, 204/404 or 200/403 and never 500. An organization with no owner is still usable. **Customers.** Email is unique per organization ignoring case: the service checks, the `Lower` constraint backs it, and an `IntegrityError` maps to 400. Archive and its list filters work, and pagination at 50 gives "Invalid page." **Prices.** Currency is normalized. Interval rules are enforced, both as a `CheckConstraint` and as a validation message. Product ids are org-scoped with an `Invalid pk` 400 on create. After creation, only deactivation is allowed: the fixed 400 is compared against the fresh read, and a `product` change never gets `Invalid pk`. **Audit.** Exactly the specified actions write rows, with the right states and snapshots. Delete rows capture `object_id` and data before the delete. No-op and refused changes write nothing. The audit-log API is admin-only, read-only, ordered newest first, and its filters return an empty page instead of 400/404. **Migrations.** The slug arrives in a three-step migration with a reversible backfill (`acme-co`, `acme-co-2`, `acme-co-3`, `org`). **Admin.** Every model is registered unscoped. Admin membership changes are audited. Prices are immutable and undeletable in admin. AuditLog is view-only. **Untouched files.** `ci.yml`, `test_smoke.py`, `config/views.py` and the `pyproject` dependencies, pytest config and ruff config are unchanged. All five fresh-clone commands pass. |
| 3 | The core flows work: token login, tenant resolution, settings GET/PATCH, membership CRUD with the last-owner rule, customers, products, prices and the audit-log read. Most scenarios are tested. Some gaps remain, for example: <br>• error bodies differ in wording or shape; <br>• a method not offered returns 403 where 405 is required, or the reverse; <br>• some hook (fresh-read) or lock-conflict (409) scenarios are missing for one or two resources; <br>• a no-op PATCH writes an audit row; <br>• the price PATCH compares raw input without normalizing it; <br>• the concurrency scenarios exist but do not assert "exactly one row, no 500"; <br>• admin audit coverage misses `delete_queryset` or the inline delete. |
| 1 | Major requirements are missing or wrong, for example: <br>• session or Basic auth still works; <br>• non-members get 403, or a different 404 body from unknown slugs; <br>• the last org owner can be removed or demoted; <br>• races can return 500; <br>• the email clash check is case-sensitive or missing; <br>• prices are mutable after creation; <br>• audit rows are missing, duplicated, or written outside the change's transaction; <br>• the slug migration is a single step or cannot be reversed; <br>• protected files such as the CI file or the smoke test were edited; <br>• the fresh-clone checks fail. |

---

## Code Architecture (weight: 2)

**Documented standards come first.** The change itself documents several standards:
- the layering rules enforced by `tests/test_layering.py`:
  - `customers` and `catalog` import only `tenancy`, plus `audit.services`;
  - `tenancy` imports none of the other three, except `audit.services`;
  - `audit` imports only `tenancy`, `customers` and `catalog`;
- the service-layer guarded-write pattern: hook → `atomic` → `lock_row` → `recheck_caller` → fresh re-read → checks → write → `record_event`;
- the `tenancy.hooks.before_transaction` seam, which is called through the module so tests can patch it;
- the `TenantViewSetMixin` / `TenantGenericViewSet` base that every tenant viewset uses.

Do not flag these as smells. In particular, the `before_transaction` no-op hook is a specified test seam, not Speculative Generality. Any CONTEXT.md, CONVENTIONS.md or ADR in the repo overrides the fallback baseline below.

**Fallback baseline.** Where no repo standard applies, score against the twelve-smell baseline. Phrase every finding as a judgment call ("possible Duplicated Code"), and skip anything ruff already enforces. Smells to look for in this change include:
- **Duplicated Code.** The lock/recheck/re-read sequence is copy-pasted across services with drift, or the admin audit logic is repeated between `save_formset`, `save_model` and `delete_queryset` without a shared helper.
- **Repeated Switches.** Role comparisons are written as `if role in (...)` chains instead of `ROLE_RANK` and `role_at_least`.
- **Primitive Obsession.** Role, price type or interval strings are spelled out ad hoc instead of using `Role` or the model choices.
- **Feature Envy.** Views carry business rules that belong in services.
- **Middle Man.** Viewsets do nothing but delegate.

| Score | Criteria |
|-------|----------|
| 5 | **Layering and placement.** The layering test passes. Every write goes through a service function. Views only parse input, call the service inside `api_lock_conflict`, and serialize the result. Tenant scoping lives in the base mixin and in `TenantPrimaryKeyRelatedField`, not in each view. **Single sources.** The guarded-write steps are consistent across all services, and shared helpers (`lock_row`, `recheck_caller`, `record_event`, `api_lock_conflict`) are each used from one place. Role logic goes through `role_at_least` and `ROLE_RANK` alone. Price validation (`normalize_currency`, `validate_price_fields`) is shared between the API serializer, the price PATCH comparison and the admin add form. **Models.** Model constraints mirror the service checks. **Admin.** The admin modules reuse `record_event` and the serializers for snapshots instead of building their own. Any possible smells are minor and clearly labelled heuristics. |
| 3 | The overall structure follows the plan, with some leakage, for example: <br>• one or two views perform validation or audit writes directly; <br>• the guarded-write steps drift in order or detail between services (still correct, but inconsistent); <br>• role checks are partly re-implemented with literal tuples; <br>• admin audit code is duplicated across hooks; <br>• price rules are duplicated rather than shared between the API and admin. <br>A few "possible" smells such as Duplicated Code or Repeated Switches remain, but none breaks the layering. |
| 1 | The layering is violated, for example `tenancy` imports `customers`, or `audit` models are imported across layers in a way the layering test forbids. Business rules are scattered across views, serializers and admin, with no service layer. Tenant filtering is done ad hoc in each view, or is missing in places. Role logic is duplicated in many ad-hoc switches. Audit writes happen outside the change's transaction. There are dead abstractions or several divergent copies of the lock pattern. |

---

## Integration Coherence (weight: 2)

Integration here means the API, the services, the models and migrations, Django admin and the test harness working as one system. The data and rules must hold no matter which surface makes a change.

| Score | Criteria |
|-------|----------|
| 5 | **One set of rules on every surface.** <br>• The API and admin share the same audit format (actions, from/to states, serializer snapshots). Admin membership changes write rows indistinguishable from API ones, apart from the actor. <br>• An organization and owner created in admin are usable from the API at once, and admin is exempt from the last-owner rule as specified. <br>• Price creation rules are identical in the API serializer and in `PriceAddForm`, including the cross-organization product rejection. Price immutability holds in both, and reactivation is refused in both. <br>• `organization` is read-only on every admin change page. <br>• Snapshots go through `json.loads(JSONRenderer().render(...))`, so a stored `data` value equals the API's GET output. <br>**Schema and database.** <br>• Migrations, models and DB constraints agree (`makemigrations --check` is clean). `catalog` has a single regenerated 0001. <br>• `PROTECT` FKs block cascading deletes from both the ORM and admin. <br>• `DJANGO_DB_PATH` is honored by settings, the migrate checks and the concurrency subprocess harness. <br>**Routing and harness.** <br>• The settings route and `tenant_router` coexist at `api/orgs/<org_slug>/` without shadowing each other, and `resolve()` works for all six endpoints. <br>• The concurrency harness drives the real HTTP stack against a real file DB across processes and threads, and closes its connections. <br>**Baseline.** The existing health endpoint, admin login and smoke tests are unaffected. |
| 3 | The surfaces mostly agree, with one or two seams, for example: <br>• admin audit rows differ slightly in data shape from API rows; <br>• the admin price add form misses one API rule; <br>• `organization` is editable on one admin change page; <br>• snapshot `data` is stored un-normalized (Decimal or datetime objects), so it does not round-trip to equal the GET output; <br>• the concurrency harness works but leaks connections, or relies on the in-memory DB for part of its setup. |
| 1 | The surfaces contradict each other, for example: <br>• admin can mutate prices or delete them; <br>• admin membership changes write no audit rows; <br>• the API and admin apply different validation; <br>• models and migrations drift, so `makemigrations --check` fails; <br>• routes collide, so `/api/orgs/<slug>/` or a router endpoint is unreachable; <br>• settings ignore `DJANGO_DB_PATH`; <br>• concurrency tests run against a shared in-memory DB and prove nothing; <br>• the health endpoint or admin session login broke. |

---

## Test Quality (weight: 1)

| Score | Criteria |
|-------|----------|
| 5 | **Observable outcomes.** Tests go through the public HTTP surface (APIClient with a token, or the Django test Client for admin) and assert observable outcomes: <br>• the status code and the exact JSON body; <br>• the database state after the call, such as role unchanged, row counts or `archived_at`; <br>• the AuditLog count and row contents. <br>**Doubles and seams.** <br>• Refused and conflicting paths assert that nothing changed, not just the status. <br>• Hook tests mutate real rows through the `before_transaction` seam and check the fresh-read behavior. <br>• Patches such as `lock_row` raising `OperationalError("database is locked")`, `email_taken` returning `False`, or `record_event` raising simulate failure faithfully to the real contract, and are followed by DB assertions. <br>• No production code exists only to serve tests; the hook seam is spec-mandated. <br>**Concurrency and ordering.** <br>• Concurrency scenarios use `threading.Barrier` against a file DB and assert "no 500" plus exact audit row counts. They use no fixed sleeps. <br>• The lock-order test inspects real SQL through `CaptureQueriesContext`. <br>• The migration test uses `MigrationExecutor` forward and back, and restores the leaf nodes in teardown. <br>**Hygiene.** Factories are plain functions. Fixtures are small and readable. Edge cases are covered: page past the end, case-folded email, blank fields, server-set fields ignored, and foreign or unknown ids. |
| 3 | Most behavior is tested through the API with status and body checks, but: <br>• several refusal tests omit the "nothing changed" DB check; <br>• some audit assertions check only the count, not the action, states or `data`; <br>• a few tests assert only that a mock was called; <br>• the concurrency tests are present but weakly asserted; <br>• some fixtures are heavier than the assertions they support. |
| 1 | Tests mainly interrogate mocks (`.called`, `assert_called_*`) with no outcome assertions. Mock setup outweighs assertions. Mocks diverge from the real contract, for example a fake lock error that real code would never raise. Concurrency is "tested" with `time.sleep` or not at all. Migrations are untested. Production methods were added only for tests. Large parts of the acceptance criteria have no test at all. |