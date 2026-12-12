# Design: Multi-tenant invoicing and subscriptions API (MLT-68)

## Context

**What exists today.** I re-read each of these files at this commit.

- `config/settings.py`
  - `INSTALLED_APPS` (lines 24–33) lists the Django contrib apps, `rest_framework` and `django_filters`.
  - `REST_FRAMEWORK` (lines 87–90) sets only `DEFAULT_PERMISSION_CLASSES = ["rest_framework.permissions.IsAuthenticated"]` and `DEFAULT_FILTER_BACKENDS = ["django_filters.rest_framework.DjangoFilterBackend"]`.
  - `DATABASES` (lines 64–69) is one SQLite file. Its path is `DJANGO_DB_PATH`, defaulting to `BASE_DIR / "db.sqlite3"`, and no `OPTIONS` are set. So each connection uses the `sqlite3` driver's default busy timeout and Django's deferred `BEGIN`.
  - `TIME_ZONE = "UTC"` and `USE_TZ = True` (lines 79–81).
- `config/urls.py` routes only `admin/` and `api/health/` (lines 6–9).
- `config/views.py` defines `health()`, decorated with `@api_view(["GET"])` and `@permission_classes([AllowAny])`. It returns `{"status": "ok"}`.
- `tests/test_smoke.py` has two tests:
  - `test_system_check_passes` runs `call_command("check", fail_level="WARNING")`.
  - `test_health_answers_without_login` checks the health endpoint.
- `pyproject.toml`
  - Pins `django>=5.2.20,<5.3`, `djangorestframework>=3.18.3,<3.19` and `django-filter>=26.2`. `uv.lock` resolves these to 5.2.20, 3.18.3 and 26.2, with pytest-django 4.14.0.
  - pytest uses `DJANGO_SETTINGS_MODULE = "config.settings"`, `python_files = ["test_*.py"]` and `testpaths = ["tests"]`.
  - ruff uses `line-length = 100`, `target-version = "py312"`, `extend-exclude = ["**/migrations/*.py"]` and `select = ["E", "F", "W", "I", "B", "UP", "DJ"]`.
  - `[tool.uv] package = false`, so every app must be a top-level package in the repository root.
- `.github/workflows/ci.yml` runs `uv sync --locked`, `uv run ruff check .`, `uv run python manage.py check` and `uv run pytest -q` on pull requests only.
- `manage.py:main()` sets `DJANGO_SETTINGS_MODULE` with `setdefault` and dispatches commands.

**What this design covers.** It is the single build plan for the four components in `components.md`:

| Component | Depends on |
|---|---|
| `tenancy-core` | — |
| `invoices-payments` | `tenancy-core` |
| `subscriptions-billing` | `tenancy-core`, `invoices-payments` |
| `webhooks-store` | all three above |

They merge in that order, and `main` must stay green after each merge.

- Shared rules R1, R2, R11, R12, R16, R20 and R25 belong to `tenancy-core`. Later components extend the files those rules name (`config/settings.py`, `config/urls.py`, `tests/factories.py`). They do not create parallel modules.
- Every contract between components is defined once, in the section of the component that provides it. Consumers cite it by name.

**How the reference doc applies.** The prescribed practice is `django-drf-best-practices.md`. Its MySQL, Celery, Redis, Channels and async guidance does not apply: the proposal forbids those services, and the app is WSGI on SQLite. The departures are listed under D12.

## Global Constraints

- Python: `requires-python = ">=3.12"`. Code targets ruff `target-version = "py312"`, with `line-length = 100`.
- Runtime dependencies stay exactly `django>=5.2.20,<5.3`, `djangorestframework>=3.18.3,<3.19` and `django-filter>=26.2`. No dependency is added to `[project]` or `[dependency-groups]`.
- Do not edit `[tool.pytest.ini_options]`, `[tool.ruff]`, `.github/workflows/ci.yml`, `tests/test_smoke.py`, `config/views.py`, `manage.py` or `DATABASES` / `MIDDLEWARE` / `TIME_ZONE` / `USE_TZ`.
- App package names, which are also the `INSTALLED_APPS` entries, in this order: `tenancy`, `customers`, `catalog`, `audit`, `invoicing`, `payments`, `subscriptions`, `webhooks`. They come after `"rest_framework.authtoken"`, which comes after `"django_filters"`.
- Final `REST_FRAMEWORK` keys and values:
  - `"DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"]`
  - `"DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"]`
  - `"DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"]`
  - `"DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]`
  - `"DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination"`
  - `"PAGE_SIZE": 50`
  - `"TEST_REQUEST_DEFAULT_FORMAT": "json"`
- URL prefixes:
  - token login: `api/auth/token/`;
  - organization settings: `api/orgs/<slug:org_slug>/`;
  - tenant router: included at `api/orgs/<slug:org_slug>/`.
- Route basenames and prefixes on `tenant_router`:
  - `tenancy-core`: `memberships`, `customers`, `products`, `prices`, `audit-log`
  - `invoices-payments`: `invoices`, `invoice-lines`, `payments`, `refunds`, `credit-notes`
  - `subscriptions-billing`: `subscriptions`
  - `webhooks-store`: `webhook-endpoints`, `webhook-deliveries`
- Action URL segments: `finalize`, `void`, `mark-uncollectible`, `archive`, `cancel`, `redeliver`.
- Role values: `"owner"`, `"admin"`, `"member"`, `"viewer"`. Rank order: viewer (0) < member (1) < admin (2) < owner (3).
- Exact shared response bodies:
  - `{"detail": "Not found."}`
  - `{"detail": "You do not have permission to perform this action."}`
  - `{"detail": "Method \"<METHOD>\" not allowed."}`
  - `{"detail": "Invalid page."}`
  - `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}`
- Lock-conflict 409 bodies, which differ by the row being locked:
  - `"The organization is being changed by another request. Try again."`
  - `"The customer is being changed by another request. Try again."`
  - `"The product is being changed by another request. Try again."`
  - `"The price is being changed by another request. Try again."`
  - `"The invoice is being changed by another request. Try again."`
  - `"The subscription is being changed by another request. Try again."`
  - `"The webhook endpoint is being changed by another request. Try again."`
  - `"The delivery is being changed by another request. Try again."`
- Locked-database detection: `isinstance(exc, django.db.OperationalError) and "database is locked" in str(exc)`.
- Write-lock statement: `Model.objects.filter(pk=pk).update(**{Model._meta.pk.attname: F(Model._meta.pk.attname)})` (`update(pk=...)` raises `FieldDoesNotExist` in Django 5.2: `pk` is not a field name), called only through `tenancy.locking.lock_row(model, pk)`.
- Invoice number format: `f"INV-{n:06d}"`, starting at `INV-000001`.
- Money: integer minor units only. Percentages are `DecimalField(max_digits=5, decimal_places=2)`. Rounding uses `decimal.ROUND_HALF_UP`. The token `float` must not appear in money or percentage code in `invoicing/` or `payments/`.
- Clock: application code calls `timezone.now()` through `from django.utils import timezone`. Never `from django.utils.timezone import now`, so tests can freeze the clock by monkeypatching `django.utils.timezone.now`.
- Test hook seam: services call `hooks.before_transaction("<point>", **ctx)` through `from tenancy import hooks`. Never `from tenancy.hooks import before_transaction`.
- Lock seam: services call `locking.lock_row(...)` through `from tenancy import locking`.
- Every FK to `Organization`, `Customer`, `Product`, `Price`, `Invoice`, `Payment`, `Subscription`, `WebhookEndpoint` and `settings.AUTH_USER_MODEL` uses `on_delete=models.PROTECT`. The one exception is `LineItem.invoice`, which uses `on_delete=models.CASCADE`.
- User FKs use `settings.AUTH_USER_MODEL`. Cross-app relations use string references such as `"customers.Customer"`.
- `CheckConstraint` uses `condition=` (Django 5.1+), not `check=`.
- `# noqa: DJ001` (nullable string field) is allowed only on `AuditLog.from_state`, `AuditLog.to_state`, `Invoice.number`, `Price.interval` and `Organization.slug` (the latter only in migration step 1's model state).
- Every model defines `__str__`, as ruff DJ008 requires. Serializers and admin forms list `fields` explicitly, never `"__all__"`.
- Webhook event types, in stored order:
  1. `invoice.finalized`
  2. `invoice.paid`
  3. `invoice.voided`
  4. `invoice.marked_uncollectible`
  5. `payment.created`
  6. `refund.created`
  7. `credit_note.created`
  8. `subscription.created`
  9. `subscription.renewed`
  10. `subscription.canceled`
  11. `membership.created`
  12. `membership.updated`
  13. `membership.deleted`
- `run_billing` output:
  - summary line: `run_billing: subscriptions_billed=<n> invoices_created=<n> subscriptions_canceled=<n> periods_skipped=<n>`
  - stderr refusal: `run_billing: subscription <id> not billed: <reason>`
- Webhook backoff after failure n (1–5): `next_attempt_at = now + timedelta(minutes=2 ** (n - 1))`. Failure 5 sets `status = "failed"` and keeps that value.

## Decisions

### D1. App layout: one top-level package per app, with models, services, selectors and views split

Each app (`tenancy/`, `customers/`, …) holds:

- `apps.py` and `models.py`;
- `serializers.py`, split into read and write serializers once they diverge;
- `services.py` (guarded writes) and, where reads need filtering or prefetching, `selectors.py`;
- `views.py`, `filters.py`, `admin.py` and `migrations/`.

The packages sit in the repository root because `[tool.uv] package = false` puts only the root on `sys.path` (`pyproject.toml:20-21`).

- **Rule (reference doc §1):** single-model rules live on the model or its queryset. Any write that is guarded, spans several models or writes an audit row goes in a keyword-only service function that opens its own `transaction.atomic()`. Views only parse input, call one service and serialize the result.
- **Alternative 1 — fat models/serializers** (Bennett's position). Rejected: every write here takes a lock, re-reads several models and writes an audit row. That is exactly the cross-model orchestration the reference doc gives to services.
- **Alternative 2 — one big `api` app.** Rejected: the proposal names eight apps, and the PR split follows them.

**Layering**, enforced by `tests/test_layering.py`, an `ast` import scan with no new dependency:

- `tenancy` ← `customers`, `catalog` ← `audit` ← `invoicing` ← `payments` ← `subscriptions` ← `webhooks`.
- A module may import only modules to its left, plus `tenancy`.
- Sanctioned exception 1: any app may import `audit.services`, for the `record_event` calls of D7 (`from audit import services as audit_services`).
- Sanctioned exception 2: `audit.services` imports `webhooks.services` (see D7).

### D2. Concurrency: take SQLite's write lock first, then re-read (the shared guarded-change rule)

SQLite has no row locks. `DATABASES` stays unchanged, so Django opens deferred transactions, and a read-then-write transaction can fail at once with `database is locked`.

**Pattern.** Every guarded change follows the same five steps:

```python
from tenancy import hooks, locking
from tenancy.guard import recheck_caller

def some_change(*, target, actor, require_role="member", ...):
    hooks.before_transaction("app.some_change", target_id=target.pk)
    with transaction.atomic():
        locking.lock_row(TargetModel, target.pk)          # UPDATE t SET id = id WHERE id = ?
        recheck_caller(organization_id=..., user=actor, min_role=require_role)  # steps 1–2
        fresh = TargetModel.objects.select_for_update().filter(pk=target.pk).first()  # step 3
        ...own checks against `fresh` (step 4)...
        ...write only changed fields (update_fields=...)...
        record_event(...)
```

- An `UPDATE` that matches no row still opens SQLite's write transaction, because the VDBE `Transaction` opcode runs before row matching. Step 3 ("record no longer exists") is therefore reached while holding the lock.
- `select_for_update()` is called where `invoices-payments` requires it, to stay correct on databases with row locks. It is a no-op on SQLite and nothing relies on it.

**Alternatives considered:**

- `select_for_update` alone. Rejected: no effect on SQLite.
- `OPTIONS={"transaction_mode": "IMMEDIATE"}` (Django 5.1+). Rejected: R9 forbids changing `DATABASES`.
- Optimistic version columns with retry. Rejected: the spec dictates the response of a request that loses the race, which a retry loop would blur.

**Lock-conflict handling.** Services never catch `OperationalError`. API views wrap the service call:

```python
with locking.api_lock_conflict("The invoice is being changed by another request. Try again."):
    invoice = services.finalize_invoice(...)
```

That converts only locked-database errors to `tenancy.exceptions.Conflict` (409). Non-API callers (`run_billing`, `record_attempt` callers) receive the raw `OperationalError`, as `invoices-payments` and `webhooks-store` require.

### D3. The tenant base viewset resolves the organization in the permission step; 404s are normalized

`TenantRolePermission.has_permission` handles authentication, membership and role in one place:

1. If the request is unauthenticated, return `False`. DRF then raises 401 `Authentication credentials were not provided.` with `WWW-Authenticate: Token`, because `TokenAuthentication.authenticate_header` returns `Token`.
2. Call `view.resolve_tenant()`. It reads `Organization` by `org_slug` and the caller's `Membership`, and raises `NotFound()` if either is missing.
3. Compare the membership role with `view.required_role()`.

DRF runs `initial()`, and so the permission check, before dispatching to a handler. For a method the route does not offer, `self.action` is `None`, so `required_role()` returns the viewset's write minimum. The caller then gets 403, or 405 from `http_method_not_allowed`. This is the order the spec requires: 401 → 404 → 403 → 405.

DRF 3.18's exception handler turns `Http404` into `NotFound(*exc.args)`, which leaks `No Customer matches the given query.` The base viewset therefore overrides `get_object()` to catch `Http404` and raise `NotFound()`. Pagination's `NotFound("Invalid page.")` is raised by the paginator, not `get_object`, so it passes through unchanged.

- **Alternative — middleware or `dispatch` override.** Rejected: middleware runs before DRF authentication, so it would return 404 to anonymous users instead of 401.

### D4. Router: `SimpleRouter`; organization settings bound by hand

`config/urls.py` creates `tenant_router = SimpleRouter()`.

- `DefaultRouter` would add an API-root view at `api/orgs/<slug>/`, which collides with organization settings (R16).
- `GET`/`PATCH /api/orgs/<slug>/` is `OrganizationViewSet.as_view({"get": "retrieve", "patch": "partial_update"})`. It is placed before `include(tenant_router.urls)`.
- Nothing routes `api/orgs/` alone, so `POST /api/orgs/` gets Django's 404.
- `PUT` is never registered: viewsets get `PatchUpdateMixin`, which defines only `partial_update`. `SimpleRouter` maps only the methods a viewset defines. The exception is `WebhookEndpointViewSet`, whose spec offers `PUT`, so it defines `update` too.

### D5. Money: denormalized integer amounts, recomputed in the same transaction

- `LineItem` stores `subtotal`, `discount`, `tax` and `total`.
- `Invoice` stores `subtotal`, `discount`, `tax`, `total`, `amount_paid`, `amount_credited` and `amount_refunded`. `amount_due` is a model property.
- Only guarded services write these fields, under the write lock. `recalculate_totals(invoice)` runs after every draft change. Payment, refund and credit-note services raise the counters with `F()` expressions and then refresh.

Why stored values:

- Issued invoices are frozen, so stored values match the audit `data` snapshot exactly.
- The invoice list needs no aggregate joins. Joining payments and credit notes in one aggregate would multiply rows, and subquery annotations would cost a subquery per column. The list runs in a fixed number of queries: count, page and `prefetch_related("lines")`.

**Alternative — aggregate on read.** Rejected for the row-multiplication and query-cost reasons above. Reference doc §4 says to aggregate in the database, and the refund-limit check still does so (`Sum` over refunds on the fresh read).

**Drift risk.** It is covered by a test helper `assert_invoice_consistent(invoice)`, called at the end of every money test. It compares stored counters with database `Sum`s.

### D6. Errors: DRF exceptions raised from services

Services raise these exceptions:

- `rest_framework.exceptions.ValidationError({"<field>": ["msg"]})` for field-level 400s;
- `tenancy.exceptions.BadRequest(detail)` for 400 with `{"detail": ...}`;
- `tenancy.exceptions.Conflict(detail)` for 409, and its subclass `invoicing.exceptions.InvoiceStateConflict`;
- `NotFound()` and `PermissionDenied()` for 404 and 403.

`IntegrityError`s that encode a business rule, such as the customer email clash, are caught inside a nested `transaction.atomic()` and re-raised as `ValidationError`.

- **Departure from reference doc §3**, which says to raise Django `ValidationError` and translate it in a custom `EXCEPTION_HANDLER`. The spec fixes exact DRF body shapes and statuses (400 / 403 / 404 / 409) that must come out of the fresh-read ordering. A translation layer would be a second place where those shapes could drift. `run_billing` treats these exceptions as ordinary Python exceptions.
- **Alternative — a domain exception tree plus a handler.** Rejected for the same reason.

### D7. Audit and webhooks: `record_event` is an explicit call, never a signal

- Every audited change calls `audit.services.record_event(...)` inside its own transaction, after the change.
- `webhooks-store` edits `record_event` so that, after inserting the `AuditLog` row, it calls `webhooks.services.enqueue_deliveries(entry)`. The import sits inside the function, so `audit` does not import `webhooks` at module load.
- **Alternative — Django signals.** Rejected: reference doc §1 rules out signals for domain logic. Signals are also skipped by `QuerySet.update()`, which the services use.
- **Alternative — a listener registry filled in `AppConfig.ready()`.** Rejected: it is a signal under another name, and a missing `ready()` would silently drop deliveries.
- **Cost:** one deliberate upward import, documented in `tests/test_layering.py`.

### D8. Org-scoped related fields; filters by stored id

- Every writable related field on a tenant serializer is `tenancy.fields.TenantPrimaryKeyRelatedField`. Its `get_queryset()` filters by `context["organization"]`. A foreign id and an unknown id therefore both get DRF's standard `Invalid pk` message.
- Query-string filters that name a record (`customer`, `invoice`) use `django_filters.NumberFilter(field_name="customer_id")`, not `ModelChoiceFilter`. A foreign or unknown id then returns 200 with an empty page, instead of django-filter's invalid-choice 400. The tenancy spec requires this.

### D9. Hooks and patch seams for race tests

- `tenancy/hooks.py` defines `def before_transaction(point: str, **context) -> None: return None`.
- Every guarded service calls it immediately before `transaction.atomic()`. `run_billing` also calls it before each period transaction and before the conflict re-read transaction.
- Tests monkeypatch `tenancy.hooks.before_transaction` to inject a concurrent change. This covers every "a hook the test installs in the service …" scenario.
- Locked-database scenarios patch `tenancy.locking.lock_row`, or a named seam such as `invoicing.services.bump_sequence`, to raise `OperationalError("database is locked")`.

**Alternative — real threads for every race.** Rejected: it is slow and flaky. Real threads are used only where the spec says "file-based SQLite database" (D10).

### D10. Concurrency tests run in a subprocess on a file database

`tests/concurrency.py` provides:

```python
run_scenario(name: str, tmp_path: Path, **params) -> dict
```

It does the following:

1. Starts `sys.executable -m tests.concurrent_runner <name>` with `DJANGO_DB_PATH=<tmp_path>/db.sqlite3`.
2. In the subprocess: `django.setup()`, `call_command("migrate", verbosity=0)`, then the scenario function `tests.concurrent_scenarios.<app>.<name>(**params)`.
3. The scenario builds data, starts two threads that meet on a `threading.Barrier(2)`, and each thread calls the API with `APIClient` and a token. Django connections are thread-local, so there is one connection per thread. Each thread calls `connections.close_all()` before it exits.
4. The scenario prints a JSON result, which the test asserts on.

The runner files do not match `test_*.py`, so pytest does not collect them. Neither the pytest config nor `DATABASES` changes.

**Alternative — `pytest.mark.django_db(transaction=True)` with threads.** Rejected: pytest-django's in-memory SQLite test database does not make the second writer wait. The tenancy spec calls this out.

### D11. Admin

Every model is registered, unscoped. Rules apply per model:

- **Price:**
  - On change, `readonly_fields` covers every field except `active`.
  - The form's `clean()` refuses `active` false → true.
  - `has_delete_permission` returns `False`.
  - The add form reuses `catalog.validation`.
- **Customer, Product, Price, Membership, WebhookEndpoint:** `organization` is read-only on change.
- **Membership:**
  - On change, `user` is read-only.
  - In the `Organization` inline, a custom inline form disables `user` when `instance.pk` is set.
- **AuditLog, Subscription, WebhookDelivery and the six invoicing models:** view-only. `has_add_permission` and `has_change_permission` return `False`, so Django renders a read-only change page and a posted change gets 403. `has_delete_permission` returns `False`, except a draft `Invoice` on its own delete page.
- **Bulk delete:** `get_actions()` removes `delete_selected` on every view-only model.
- **Membership audit:** writes in admin are audited by overriding `save_model`, `delete_model` and `save_formset`. `changeform_view` already runs in `transaction.atomic`.
- **Draft invoice delete:** `InvoiceAdmin.delete_view` is overridden for `POST`, because Django's own `delete_view` opens its transaction and then `SELECT`s the object before any update we could insert. The override:
  1. checks permission on a read outside any transaction;
  2. calls `hooks.before_transaction("invoicing.admin_delete")`;
  3. opens `atomic()`, calls `lock_row(Invoice, pk)`, re-reads the invoice, and returns: a redirect to the admin index if the invoice is missing, 403 if it is not a draft, or deletes it and redirects to the changelist;
  4. on a locked database, renders a 409 template with "The invoice is being changed by another request. Try again."

  `GET` still uses Django's confirmation page.

### D12. Reference-doc departures (django-drf-best-practices.md)

- **§3 Pagination:** `PageNumberPagination`, not `CursorPagination`. The spec requires `count`, `next` and `previous`, plus page-past-end 404 `Invalid page.`.
- **§2 import-linter:** not added. That would be a new dependency, which the proposal forbids. A pytest `ast` scan (D1) enforces the same layer contract.
- **§3 Validation placement:** followed. DRF does not call `full_clean()`, so model rules are `CheckConstraint`s and `UniqueConstraint`s, and services check them on the fresh read. D6 states the one departure, on exception translation.
- **§4 ORM:** followed. Lists use `select_related` and `prefetch_related`, and query counts are asserted with `django_assert_num_queries`.
- **§5–§7, §8 (MySQL):** do not apply (no Celery, Channels, async or MySQL). Webhook "retry state" follows §5's advice to store due times on a model: `next_attempt_at` is a column, and nothing is scheduled.
- **§1 Return values:** services return ORM instances, with no DTOs.

---

## Component: tenancy-core

**What it builds.**

- **Settings and routing:** `config/settings.py` (R1, R2, R5, R6, R7) and `config/urls.py` (R11, R15, R16).
- **Apps:** `tenancy` (Organization, Membership, roles, base viewset, locking, guard, hooks, exceptions), `customers`, `catalog` and `audit`.
- **Admin:** registrations for all six models (R12).
- **Migrations:** the slug migrations.
- **Tests:** `tests/factories.py` and the test support modules.

### Settings and URLs (spec `api-platform-settings`, `token-auth`, `health-endpoint`)

- `INSTALLED_APPS` gains `"rest_framework.authtoken"`, `"tenancy"`, `"customers"`, `"catalog"` and `"audit"`, in that order after `"django_filters"`. Later components append their apps.
- `REST_FRAMEWORK` takes the exact literal from Global Constraints. `"TEST_REQUEST_DEFAULT_FORMAT": "json"` is added so `APIClient` posts JSON lists (event types, nested data) without `format=` noise. No spec asserts on that key.

`config/urls.py`:

```python
tenant_router = SimpleRouter()
tenant_router.register("memberships", MembershipViewSet, basename="memberships")
tenant_router.register("customers", CustomerViewSet, basename="customers")
tenant_router.register("products", ProductViewSet, basename="products")
tenant_router.register("prices", PriceViewSet, basename="prices")
tenant_router.register("audit-log", AuditLogViewSet, basename="audit-log")
# later components append register() lines here

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("api/auth/token/", obtain_auth_token, name="auth-token"),
    path("api/orgs/<slug:org_slug>/", organization_settings, name="org-settings"),
    path("api/orgs/<slug:org_slug>/", include(tenant_router.urls)),
]
```

`obtain_auth_token` is `rest_framework.authtoken.views.obtain_auth_token`. It covers every `token-auth` scenario:

- valid credentials → 200 with the same token on each call;
- `non_field_errors` "Unable to log in with provided credentials." for a wrong password, an unknown user or an inactive user (`ModelBackend` refuses inactive users);
- `{"password": ["This field is required."]}`;
- `GET` → 405.

A session cookie or Basic header alone gets 401 because neither authentication class is installed. `Accept: text/html` gets 406 with JSON `{"detail": "Could not satisfy the request Accept header."}`, because DRF renders exception responses with the first renderer.

### Contracts this component provides

| Name | Signature / form | Consumers |
|---|---|---|
| `tenancy.roles.Role` | `TextChoices`: `OWNER="owner"`, `ADMIN="admin"`, `MEMBER="member"`, `VIEWER="viewer"`; `ROLE_RANK: dict[str, int]`; `role_at_least(role: str, minimum: str) -> bool` | all |
| `tenancy.viewsets.TenantViewSetMixin` | Class attribute `min_roles: dict[str, str]`, mapping action name to minimum role. Set by `resolve_tenant()`: `self.organization`, `self.membership`. Methods: `required_role() -> str`, `write_min_role() -> str`. `get_object()` raises `NotFound()`. `get_serializer_context()` adds `"organization"`. | all tenant viewsets |
| `tenancy.viewsets.TenantGenericViewSet` | `TenantViewSetMixin + GenericViewSet`, with `permission_classes = [TenantRolePermission]` | all |
| `tenancy.viewsets.PatchUpdateMixin` | defines `partial_update` only | all PATCH viewsets |
| `tenancy.fields.TenantPrimaryKeyRelatedField` | `TenantPrimaryKeyRelatedField(queryset=Model.objects.all())`; `get_queryset()` returns `super().get_queryset().filter(organization=self.context["organization"])` | all tenant serializers |
| `tenancy.locking.lock_row` | `lock_row(model: type[Model], pk: int) -> int` runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})` | all guarded services |
| `tenancy.locking.is_database_locked` | `(exc: BaseException) -> bool` | views, `run_billing` |
| `tenancy.locking.api_lock_conflict` | context manager `api_lock_conflict(detail: str)`; re-raises a locked-database `OperationalError` as `Conflict(detail)` | API views only |
| `tenancy.guard.recheck_caller` | `recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`. Re-reads with `select_for_update`. Raises `NotFound()` (no membership) or `PermissionDenied()` (rank too low). | all guarded API writes |
| `tenancy.hooks.before_transaction` | `(point: str, **context) -> None`, a no-op | all guarded services, `run_billing` |
| `tenancy.exceptions.Conflict` | `APIException`, `status_code = 409`, `default_code = "conflict"` | all |
| `tenancy.exceptions.BadRequest` | `APIException`, `status_code = 400` | all |
| `catalog.validation.normalize_currency` | `(value: str) -> str`. Raises `ValidationError("Currency must be a 3-letter code.")` unless `re.fullmatch(r"[A-Za-z]{3}", value)`; returns `value.upper()` | invoicing, payments, admin |
| `catalog.fields.CurrencyField` | DRF `CharField` subclass calling `normalize_currency` in `to_internal_value` | invoicing, payments |
| `audit.services.record_event` | `record_event(organization, actor, action: str, obj, from_state: str \| None, to_state: str \| None, data: dict, *, object_id: int \| None = None) -> AuditLog`. Normalizes `data` with `json.loads(JSONRenderer().render(data))`. Sets `object_type = obj._meta.model_name` and `object_id = object_id or obj.pk`. The keyword `object_id` exists for delete events, whose pk Django has already cleared. Writes in the caller's transaction. | all |
| `tests.factories` | `make_user(username=None, password="pw", **kw)`, `make_org(name=None, slug=None, **kw)`, `make_membership(user=None, organization=None, role="member")`, `make_customer(organization=None, **kw)`, `make_product(organization=None, **kw)`, `make_price(product=None, **kw)` (default one-off USD 1000). Each saves and returns one row and builds missing parents. | all tests |
| `tests.api.client_for` | `(user) -> APIClient`, authenticated with `Authorization: Token <key>` | all tests |
| `tests.concurrency.run_scenario` | see D10 | all race tests |
| `tests.sql.block_statements` | `(ctx: CaptureQueriesContext) -> list[str]`; returns the SQL of the statements after the first `SAVEPOINT` or `BEGIN` in `ctx.captured_queries`, up to that savepoint's matching `RELEASE SAVEPOINT` or, after a `BEGIN`, to the end, with every `SAVEPOINT`, `RELEASE SAVEPOINT` and `BEGIN` line inside the slice removed (the pytest-django outer transaction turns service `atomic()` blocks into savepoints; request reads before the service's `atomic()` fall outside the slice) | lock-order tests |
| `tests.clock.freeze` | `(monkeypatch, at: datetime) -> None`; patches `django.utils.timezone.now` | all |

### Models

- **`tenancy.Organization`**
  - Fields: `name`, `slug` (`SlugField`, unique; added in three migrations), `payment_terms_days` (`PositiveIntegerField(default=30)` with `CheckConstraint(condition=Q(payment_terms_days__gte=0))`), `created_at`.
- **`tenancy.Membership`**
  - Fields: `user` (FK PROTECT), `organization` (FK PROTECT), `role` (`Role` choices).
  - Constraint: `UniqueConstraint(fields=["user", "organization"])`.
- **`customers.Customer`**
  - Fields: `organization` (FK PROTECT), `name` (`CharField`, not blank), `email` (`EmailField`, not blank), `archived_at` (nullable).
  - Constraint: `UniqueConstraint(Lower("email"), "organization", name="customer_email_ci_per_org")`.
- **`catalog.Product`**
  - Fields: `organization`, `name`, `active` (default `True`).
- **`catalog.Price`**
  - Fields: `organization` (FK PROTECT; always equal to `product.organization`), `product` (FK PROTECT), `currency` (`CharField(3)`), `unit_amount` (`PositiveIntegerField`), `type` (`one_off` / `recurring`), `interval` (`month` / `year`, nullable), `interval_count` (`PositiveSmallIntegerField`, nullable), `active`.
  - A `CheckConstraint` ties `interval` and `interval_count` to `type`.
- **`audit.AuditLog`**
  - Fields: `organization` (FK PROTECT), `actor` (FK `AUTH_USER_MODEL` PROTECT, null), `action`, `object_type`, `object_id` (`PositiveBigIntegerField`), `from_state` and `to_state` (nullable), `data` (`JSONField`), `created_at`.
  - Index on `(organization, object_type, object_id)`.
  - Default ordering `("-created_at", "-id")`.

### Role minimums (spec `tenant-access`)

| Viewset | read | write actions | write minimum |
|---|---|---|---|
| Organization settings | viewer | `partial_update`: owner | owner |
| Memberships | viewer | `create`: admin, `partial_update`: admin, `destroy`: viewer | viewer |
| Customers | viewer | `create`, `partial_update`, `archive`: member | member |
| Products | viewer | `create`, `partial_update`: admin | admin |
| Prices | viewer | `create`, `partial_update`: admin | admin |
| Audit log | admin (`list`, `retrieve`) | none | admin |

The "Undeclared unsafe action falls back to owner" scenario uses a test-only viewset registered on a test URLconf through `@pytest.mark.urls`.

### Services (spec `memberships`, `organization-settings`, `customers`, `catalog`, `audit-log`)

Each service follows D2. The row that takes the write lock, and the 409 body on a locked database, are:

| Service | Lock row | 409 body subject |
|---|---|---|
| `tenancy.services.update_settings(*, organization, actor, data)` | organization | organization |
| `tenancy.services.create_membership(*, organization, actor, username, role)` | organization | organization |
| `tenancy.services.update_membership(*, membership, actor, data)` | organization | organization |
| `tenancy.services.delete_membership(*, membership, actor)` | organization | organization |
| `customers.services.create_customer` / `update_customer` | organization | organization |
| `customers.services.archive_customer` | customer | customer |
| `catalog.services.create_product` | organization | organization |
| `catalog.services.update_product` | product | product |
| `catalog.services.create_price` | organization | organization |
| `catalog.services.update_price(*, price, actor, raw_data)` | price | price |

**Membership checks.** After `recheck_caller`, membership services run the spec's checks 3–7 in order:

3. The target exists. For create, the user exists, or 400 `No user with this username.`
4. Admin scope: the target's current role and the role requested must both be in `{member, viewer}` when the caller is an admin. A self-delete by any role is allowed.
5. The user is already a member.
6. A no-op PATCH returns 200 and writes no audit row.
7. Owner count: `Membership.objects.filter(organization_id=..., role="owner").count() == 1` and the change removes that owner → 400 with the last-owner body.

The three two-owner race scenarios follow from steps 1 → 4 → 7 on the fresh read: the first committed change decides whether the loser is a non-member (404), now an admin (403) or still an owner (400).

**Price PATCH.** `update_price` compares each raw field except `active`, `id` and `organization` with the fresh row, after parsing it with the field objects create uses (`PriceSerializer().fields`); a parse failure counts as a change. Never Python `int()`, which accepts `1999.5` and `true`:

- `currency` with `fields["currency"].to_internal_value`.
- `unit_amount` and `interval_count` with their DRF `IntegerField.to_internal_value` (`1999.5` and `true` fail, `"1999.0"` parses to 1999); `None` equals null for `interval_count`.
- `type` and `interval` with the serializer's `ChoiceField.to_internal_value`; `None` equals null.
- `product` with `serializers.IntegerField().to_internal_value`, compared with `price.product_id`, with no lookup.
- `active` is parsed with the serializer's `BooleanField`; a failure is a 400 on `active`. `active` true on an inactive price is a change.
- Any difference → `BadRequest("A price cannot be changed after creation; only active can be set to false.")`.

**Customer email clash.** `create_customer` and `update_customer` check `Customer.objects.filter(organization_id=..., email__iexact=email).exclude(pk=...)`. They then save inside a nested `atomic()` and map `IntegrityError` to the same 400.

**Audit.** The audit actions and the serializer that supplies `data` are given in the spec table. Membership delete captures `MembershipSerializer(m).data` and `m.pk` after the lock and before `m.delete()`, and passes `object_id=`.

### Lists and filters

- **Customers:** `CustomerFilter`
  - `email` → `CharFilter(lookup_expr="iexact")`;
  - `archived` → `BooleanFilter(method=...)`; when given, it alone decides the result;
  - `include_archived=true` is handled in `get_queryset`.
- **Audit log:** `object_type` → `CharFilter`, exact on the stored column. `object_id` → `CharFilter(method="filter_object_id")`, not `NumberFilter`: `NumberFilter` makes `DjangoFilterBackend` answer 400 for a non-numeric value, which the spec forbids. The method returns `queryset.none()` unless the value is all digits and at most `2**63 - 1`, else filters `object_id=int(value)`. `select_related("actor")`.

### Migrations (spec `migrations-and-checks`)

- **`tenancy`:**
  - `0001_initial`: Organization without `slug`, plus Membership.
  - `0002_organization_slug_nullable`.
  - `0003_fill_organization_slug`: `RunPython(forward, reverse)`. `forward` iterates `Organization.objects.order_by("id")` and computes `slugify(name) or "org"`, adding `-2`, `-3`… against the set already used. `reverse` sets `slug=None`.
  - `0004_organization_slug_unique`.
- **`customers`, `catalog`, `audit`:** one `0001_initial` each.
- **`tests/test_migrations.py`:**
  - Runs `manage.py migrate` in a subprocess with `DJANGO_DB_PATH=<tmp>/empty.sqlite3`.
  - Runs `makemigrations --check --dry-run` with the same `DJANGO_DB_PATH`. `makemigrations` checks history consistency against the default database, and without the variable it would create `db.sqlite3` in the repository.
  - The slug data-migration test uses `MigrationExecutor` under `django_db(transaction=True)` and migrates back to the latest leaves at teardown.

### Admin (spec `operator-admin`)

Admin follows D11. `OrganizationAdmin` has `MembershipInline`. `PriceAdmin` add form validation calls `catalog.validation.validate_price_fields(type, interval, interval_count)` and `normalize_currency`, which the API serializer also uses.

### Requirement map

| Spec capability | Delivered by |
|---|---|
| `api-platform-settings` | settings literal, `SimpleRouter`, concurrency harness (D10), `lock_row` and guard (D2) |
| `token-auth` | `obtain_auth_token` route, settings |
| `health-endpoint` | untouched `config/views.py`, route kept |
| `tenant-access` | `TenantViewSetMixin`, `TenantRolePermission`, `TenantPrimaryKeyRelatedField`, `PatchUpdateMixin` |
| `organization-settings` | `OrganizationViewSet`, `update_settings` |
| `memberships` | `MembershipViewSet`, membership services |
| `customers` | `CustomerViewSet`, `CustomerFilter`, customer services |
| `catalog` | `ProductViewSet`, `PriceViewSet`, catalog services and validation |
| `audit-log` | `AuditLog`, `record_event`, `AuditLogViewSet` |
| `operator-admin` | `*/admin.py` |
| `migrations-and-checks` | migrations, `tests/test_migrations.py`, `tests/test_layering.py` |

---

## Component: invoices-payments

**What it builds.**

- **Apps:** `invoicing` (Invoice, LineItem, InvoiceSequence, money, builders, services) and `payments` (Payment, Refund, CreditNote).
- **Wiring:** five router registrations; R1 append of `"invoicing"` and `"payments"`; admin.
- **Migrations:** `invoicing` `0001_initial` and `0002_seed_invoice_sequences`.
- **Tests:** factories `make_invoice`, `make_line`, `make_payment`, `make_refund`, `make_credit_note`.

### Models

- **`Invoice`**
  - Fields: `organization` (PROTECT), `customer` (PROTECT), `currency`, `discount_percent` (`Decimal(5,2)`, default 0), `number` (nullable), `status` (`draft` / `open` / `paid` / `void` / `uncollectible`), `subtotal`, `discount`, `tax`, `total`, `amount_paid`, `amount_credited`, `amount_refunded` (all `PositiveBigIntegerField`, default 0), `issued_at`, `due_at`, `period_start`, `period_end` (all nullable), `created_at`, `updated_at`.
  - Constraints: `UniqueConstraint(fields=["organization", "number"])`. Several NULLs are allowed, so drafts do not clash. A `CheckConstraint` keeps `discount_percent` between 0 and 100.
  - `amount_due` is a property.
- **`LineItem`**
  - Fields: `invoice` (CASCADE), `description`, `quantity` (`PositiveIntegerField`, check ≥ 1), `unit_amount`, `price` (PROTECT, null), `tax_rate` (`Decimal(5,2)`), and stored `subtotal` / `discount` / `tax` / `total`.
  - It has no `organization` column: lines are scoped through `invoice__organization`. Its related field `invoice` uses a `TenantPrimaryKeyRelatedField` subclass filtering `organization=`.
- **`InvoiceSequence`**
  - Fields: `organization` (`OneToOneField` PROTECT), `last_number` (`PositiveIntegerField`).
- **`Payment`**
  - Fields: `organization`, `invoice` (PROTECT), `amount` (check ≥ 1), `currency`, `method`, `received_at`, `created_at`.
- **`Refund`**
  - Fields: `organization`, `payment` (PROTECT), `amount`, `reason`, `created_at`.
- **`CreditNote`**
  - Fields: `organization`, `invoice` (PROTECT), `amount`, `reason`, `created_at`.

### Contracts this component provides

| Name | Signature / form | Consumers |
|---|---|---|
| `invoicing.money.round_half_up` | `(value: Decimal) -> int`, using `value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)` | — |
| `invoicing.money.compute_line` | `(*, quantity: int, unit_amount: int, discount_percent: Decimal, tax_rate: Decimal) -> LineAmounts`, where `LineAmounts` is a `NamedTuple(subtotal, discount, tax, total)` of `int`s | builders |
| `invoicing.builders.build_invoice` | `(*, organization, customer, currency: str, discount_percent: Decimal = Decimal("0"), **fields) -> Invoice`; inserts a draft with no checks. `**fields` carries `subscription`, `period_start` and `period_end` for `subscriptions-billing`. | subscriptions-billing |
| `invoicing.builders.build_line` | `(*, invoice, description: str, quantity: int, unit_amount: int, tax_rate: Decimal = Decimal("0"), price=None) -> LineItem`; no active-price check | subscriptions-billing |
| `invoicing.builders.recalculate_totals` | `(invoice: Invoice) -> None`; recomputes line and invoice amounts from `compute_line` and saves them | subscriptions-billing |
| `invoicing.services.finalize_invoice` | `(invoice: Invoice, *, actor, issued_at: datetime \| None = None, require_role: str \| None = None) -> Invoice`. Uses only `invoice.pk`. With `require_role=None` it runs only steps 3–4. It raises `InvoiceStateConflict` (409), `BadRequest` (no lines) or a raw `OperationalError`. | subscriptions-billing |
| `invoicing.services.bump_sequence` | `(organization_id: int) -> int`; patch seam for locked-database tests | tests, subscriptions tests |
| `invoicing.exceptions.InvoiceStateConflict` | subclass of `tenancy.exceptions.Conflict` | subscriptions-billing |
| `invoicing.serializers.InvoiceReadSerializer` | `Meta.fields` is a tuple in the spec's key order; `lines = LineItemReadSerializer(many=True, read_only=True)` | subscriptions-billing appends `"subscription"` |

### Money (spec `invoice-money`)

- `compute_line` uses only `Decimal` arithmetic:
  - `discount = round_half_up(Decimal(subtotal) * discount_percent / 100)`
  - `tax = round_half_up(Decimal(subtotal - discount) * tax_rate / 100)`
- Invoice totals are Python sums of the line amounts, never recomputed from invoice-level figures. This delivers the "3 + 3, not 5" scenario.
- The `float` grep scenario holds because no module in `invoicing/` or `payments/` contains the token.

### Services and lock rows (spec `invoicing-concurrency`)

| Operation | Service | Lock row | Minimum role |
|---|---|---|---|
| invoice create | `invoicing.services.create_invoice(*, organization, customer, currency, discount_percent, actor)` | customer | member |
| draft PATCH | `update_draft(*, invoice, data, actor)` | invoice | member |
| draft DELETE | `delete_draft(*, invoice, actor)` | invoice | member |
| line create | `add_line(*, invoice, data, actor)` | invoice in the request | member |
| line edit | `update_line(*, line, data, actor)` | the line's invoice | member |
| line delete | `delete_line(*, line, actor)` | the line's invoice | member |
| finalize | `finalize_invoice(...)` | invoice | admin |
| void | `void_invoice(*, invoice, actor)` | invoice | admin |
| mark uncollectible | `mark_uncollectible(*, invoice, actor)` | invoice | admin |
| payment | `payments.services.record_payment(*, invoice, amount, method, currency=None, received_at=None, actor, require_role="member")` | invoice | member |
| refund | `payments.services.record_refund(*, payment, amount, reason, actor)` | the payment's invoice | admin |
| credit note | `payments.services.issue_credit_note(*, invoice, amount, reason, actor)` | invoice | admin |

- **Draft-only rule:** a non-draft invoice gets `Conflict("Only draft invoices can be changed.")`.
- **Archived-customer rule:** applies only when `customer` differs from `fresh.customer_id`.
- **Line edit price and `unit_amount`:** follow the five rules in `invoice-drafts`, evaluated against `fresh_line.price_id`.

**Finalize, in order:**

1. `lock_row(Invoice)`.
2. Optional `recheck_caller`.
3. Re-read the invoice with `select_for_update`. If it is not a draft → `InvoiceStateConflict(f"Cannot finalize an invoice with status '{status}'.")`. If it has no lines → `BadRequest("Cannot finalize an invoice with no lines.")`.
4. Read the sequence with `InvoiceSequence.objects.select_for_update().filter(organization_id=...)`. If missing, create it with `last_number = max(int(n[4:]) for the organization's numbers, default 0)`.
5. `n = bump_sequence(org_id)`, which runs `update(last_number=F("last_number") + 1)` and then reads the value back.
6. Set `number`, `issued_at = issued_at or timezone.now()`, `due_at = issued_at + timedelta(days=org.payment_terms_days)` and `status="open"`.
7. Save, then `record_event("invoice.finalized", "draft", "open")`.
8. If `total == 0`: set `status="paid"`, save, and `record_event("invoice.paid", "open", "paid")`.

**Settlement:** the payment and credit-note services call `invoicing.services.settle_if_due(invoice, *, actor)`. When `amount_due == 0` it sets `paid` and records `invoice.paid` with `from_state` set to the prior status.

**API views:**

- Every write view wraps its call in `api_lock_conflict("The invoice is being changed by another request. Try again.")` and passes `require_role` equal to the view's minimum.
- The serializer's `TenantPrimaryKeyRelatedField` produces the `Invalid pk` 400 before the transaction. The service repeats the existence check on the fresh read (step 3) for records deleted in between.

### Read forms and lists

- Read serializers for invoices, lines, payments, refunds and credit notes list exactly the spec's keys, and the same serializers feed audit `data`.
- `InvoiceViewSet`:
  - `get_queryset()` is `Invoice.objects.filter(organization=self.organization).prefetch_related("lines").order_by("-id")`;
  - `InvoiceFilter` has `status` (`ChoiceFilter`), `customer` (`NumberFilter(field_name="customer_id")`) and `issued_at` (`DateFromToRangeFilter`, giving the `issued_at_after` and `issued_at_before` parameters, both inclusive).
- `PaymentFilter.invoice` is `NumberFilter(field_name="invoice_id")`.
- Payments, refunds and credit notes offer only `ListModelMixin`, `RetrieveModelMixin` and `CreateModelMixin`. Their write minimum gives 405 to a member or above for `PUT` / `PATCH` / `DELETE`.

### Data migration (spec `invoice-sequence-migration`)

`invoicing/migrations/0002_seed_invoice_sequences.py`:

- **forward:** for each organization without a sequence row, create one with `last_number` = the maximum `int(number[4:])` over the organization's non-null numbers, or 0 if it has none;
- **reverse:** `InvoiceSequence.objects.all().delete()`.

It uses `apps.get_model` only.

### Admin

Admin follows D11: all six models are view-only, and only draft invoices can be deleted, through the overridden `delete_view`. Delete permission on a `LineItem` is always `False`.

### Requirement map

| Spec capability | Delivered by |
|---|---|
| `invoicing-wiring` | settings append, router lines, admin, factories |
| `invoicing-access` | role minimums above, `TenantPrimaryKeyRelatedField`, `PatchUpdateMixin` |
| `invoice-drafts` | draft and line services, serializers |
| `invoice-money` | `invoicing.money`, `recalculate_totals` |
| `invoice-lifecycle` | finalize, void and mark-uncollectible services, `settle_if_due` |
| `invoice-numbering` | `InvoiceSequence`, `bump_sequence`, constraints, admin |
| `invoice-payments`, `payment-refunds`, `invoice-credit-notes` | `payments.services` |
| `invoicing-concurrency` | D2 pattern, hooks, `api_lock_conflict`, file-database scenarios in `tests/concurrent_scenarios/invoicing.py` |
| `invoicing-audit` | `record_event` calls listed above |
| `invoicing-lists` | filters, `prefetch_related`, `django_assert_num_queries` test |
| `invoice-sequence-migration` | `0002_seed_invoice_sequences` |

---

## Component: subscriptions-billing

**What it builds.**

- **App:** `subscriptions` (Subscription model, `periods.py`, `services.py`, `billing.py` and `management/commands/run_billing.py`).
- **Invoicing extension:** an `invoicing` migration adding `Invoice.subscription` and the `(subscription, period_start)` constraint, and the `subscription` key on the invoice read serializer.
- **Wiring:** one router registration, admin and a subscription factory.

### Models and migrations (spec `subscription-model`)

- **`Subscription`**
  - Fields: `organization`, `customer` and `price` (all PROTECT), `status` (`active` / `canceled`), `current_period_start`, `current_period_end`, `cancel_at_period_end` (default `False`), `billing_anchor_day` (`PositiveSmallIntegerField` with a `CheckConstraint` for 1–31), `created_at`, `updated_at`.
- `subscriptions/migrations/0001_initial.py` depends on `tenancy`, `customers` and `catalog` only.
- `invoicing/migrations/0003_invoice_subscription.py` depends on `("subscriptions", "0001_initial")`. It adds:
  - `subscription = ForeignKey("subscriptions.Subscription", null=True, on_delete=PROTECT, related_name="invoices")`;
  - `UniqueConstraint(fields=["subscription", "period_start"], name="invoice_one_per_subscription_period")`.
- `InvoiceReadSerializer.Meta.fields` gains `"subscription"`, read-only. The invoice write serializers do not list `subscription`, `period_start` or `period_end`, so client values are ignored.
- `SubscriptionAdmin` is view-only (D11).

### Contracts this component provides

| Name | Signature | Consumers |
|---|---|---|
| `subscriptions.periods.months_for` | `(interval: str, interval_count: int) -> int`; `month` → 1, `year` → 12, multiplied by the count | — |
| `subscriptions.periods.boundary` | `(start: datetime, months: int, anchor_day: int) -> datetime`. Moves `start` forward `months` months to day `min(anchor_day, calendar.monthrange(y, m)[1])`, keeping the time and UTC `tzinfo` | — |
| `subscriptions.periods.period_end` | `(start, *, interval, interval_count, anchor_day) -> datetime` | billing, create |
| `subscriptions.services.create_subscription` | `(*, organization, customer_id, price_id, actor) -> Subscription` | API |
| `subscriptions.services.change_price` | `(*, subscription, price_id: int \| None, actor) -> Subscription` | API |
| `subscriptions.services.cancel_subscription` | `(*, subscription, at_period_end: bool, actor, require_role: str \| None = "admin") -> Subscription`; uses only `subscription.pk` | API, tests with a stale instance |
| `subscriptions.billing.bill_next_period` | `(*, subscription_id: int, now: datetime, expected_start: datetime) -> PeriodOutcome`, where `OutcomeKind(enum.Enum)` has `BILLED`, `ADVANCED`, `CANCELED`, `SKIPPED_ALREADY_BILLED`, `NOT_ACTIVE`, `NOT_DUE`, `REFUSED`, and `PeriodOutcome` is a frozen dataclass `(kind: OutcomeKind, current_period_end: datetime \| None = None, reason: str \| None = None)`; `REFUSED` carries a reason; only `resolve_conflict` returns `ADVANCED` | command, tests |
| `subscriptions.billing.run` | `(*, now: datetime, stdout, stderr) -> Summary`, where `Summary` holds `billed_ids`, `invoices_created`, `canceled` and `skipped` | command |

### Create, PATCH and cancel (spec `subscription-api`, `subscription-invoicing`)

**Create:**

1. `lock_row(Organization)`.
2. `recheck_caller(min_role="admin")`.
3. Re-read the customer and price in the organization (`Invalid pk` 400 if missing), then the remaining create checks in the spec's table order.
4. Set `start = timezone.now()`, `anchor = start.day` and `end = period_end(...)`.
5. Insert the subscription.
6. `build_invoice(customer, currency=price.currency, subscription=s, period_start=start, period_end=end)`.
7. `build_line(description=f"{product.name} ({start.date():%Y-%m-%d} – {end.date():%Y-%m-%d})", quantity=1, unit_amount=price.unit_amount, tax_rate=Decimal("0"), price=price)`, with a spaced en dash U+2013 between the dates.
8. `recalculate_totals`, then `finalize_invoice(inv, actor=actor, issued_at=start)`.
9. `record_event("subscription.created", None, "active")`.

**PATCH:** `lock_row(Subscription)`, then:

1. caller re-check;
2. `price` re-read in the organization (`Invalid pk`);
3. equal to the current price → 200, nothing written;
4. canceled → 409 `Subscription is already canceled.`;
5. the price rules.

It writes `update_fields=["price", "updated_at"]` and records `subscription.price_changed` with the old and new price ids as strings.

**Cancel:** `lock_row(Subscription)`, caller re-check, then the 409 checks. It writes `status` or `cancel_at_period_end` only, never the period fields, and records `subscription.cancel_scheduled` or `subscription.canceled`.

The views wrap each call in `api_lock_conflict("The subscription is being changed by another request. Try again.")`. This also catches a locked database inside `finalize_invoice` during create. `SubscriptionViewSet` has `min_roles = {"create": "admin", "partial_update": "admin", "cancel": "admin"}` and no `destroy`.

### run_billing (spec `billing-run`, `billing-stop-and-resume`)

**Command entry.** `--now` is parsed with `django.utils.dateparse.parse_datetime`, which accepts a trailing `Z` on Python 3.12. A naive value is made aware with `make_aware(value, UTC)`. `None` or `ValueError` → `CommandError(f"Invalid --now value: {raw}")`.

**`run()` loop.** It lists `Subscription.objects.filter(status="active", current_period_end__lte=now).order_by("id").values_list("id", "current_period_end")`. Then, for each subscription:

```
expected = listed current_period_end
loop:
    hooks.before_transaction("subscriptions.billing_period", subscription_id=sid)
    try:
        outcome = bill_next_period(subscription_id=sid, now=now, expected_start=expected)
    except OperationalError as e (is_database_locked): skipped += 1; break
    except IntegrityError:
        if not Invoice.objects.filter(subscription_id=sid, period_start=expected).exists(): raise
        skipped += 1
        hooks.before_transaction("subscriptions.billing_conflict", subscription_id=sid)
        outcome = resolve_conflict(subscription_id=sid, period_start=expected, now=now)
    BILLED → invoices_created += 1, billed_ids.add(sid); expected = new current_period_end; continue
    ADVANCED → expected = outcome.current_period_end; continue   (counts nothing: the skip was counted at the IntegrityError)
    SKIPPED_ALREADY_BILLED → skipped += 1; expected = re-read current_period_end; continue
    CANCELED → canceled += 1; break
    REFUSED → stderr line; break
    NOT_ACTIVE / NOT_DUE → break
```

**`bill_next_period`** runs in one `atomic()`:

1. `lock_row(Subscription, sid)`, then re-read the subscription with no `select_for_update`.
2. Status not active → `NOT_ACTIVE`.
3. `current_period_start >= expected_start` → `SKIPPED_ALREADY_BILLED`.
4. `current_period_end > now` → `NOT_DUE`.
5. `cancel_at_period_end` → cancel and record `subscription.canceled` with actor `None`.
6. Integrity checks (recurring interval, organization match, anchor range, `current_period_end == period_end(current_period_start, …)`) → `REFUSED(reason)`.
7. Otherwise build and finalize the invoice for `[current_period_end, next_end)` with `actor=None` and `issued_at=period_start`, advance both period fields, and record `subscription.renewed` with from/to the ISO start values.

Any other exception propagates. That rolls back only the current period and ends the run, which delivers the S1 and S2 scenarios and the "transition refusal ends the run" scenario.

**`resolve_conflict`** runs in a new `atomic()` with `lock_row` first. It applies the spec's ordered cases. "Accepted" means: same organization and customer, currency equal to the current price's currency, and status in `{open, paid, uncollectible}`. Its outcomes: now canceled → `NOT_ACTIVE`; `current_period_start` already at or past the period's start → `ADVANCED` with the re-read end; `cancel_at_period_end` → `CANCELED`; a failed check → `REFUSED`. An accepted invoice advances the period without creating an invoice, records `subscription.renewed` and returns `ADVANCED` with the new end. An unusable invoice writes `run_billing: subscription <id> not billed: invoice <invoice id> for period <period_start> cannot be used`.

**Output.** The summary is printed once with `self.stdout.write`. The four counts come from `Summary`: `subscriptions_billed` is `len(billed_ids)`.

### Requirement map

| Spec capability | Delivered by |
|---|---|
| `subscription-periods` | `subscriptions.periods`; R10 unchanged; aware-UTC test |
| `subscription-model` | model, migrations, admin, factory `make_subscription(organization, customer, price)` |
| `subscription-api` | viewset and services |
| `subscription-invoicing` | create path using the invoicing builders and `finalize_invoice` |
| `billing-run` | `billing.py`, command |
| `billing-stop-and-resume` | `test_S1_…` to `test_S5_…`. Each compares with a reference database built in the same test by `call_command` on a fresh copy of the fixture data; S4 uses an ORM insert and an `OperationalError` patch |
| `subscription-audit` | `record_event` calls |
| `subscriptions-build-checks` | `tests/test_migrations.py` (unchanged harness) |

---

## Component: webhooks-store

**What it builds.**

- **App:** `webhooks` (models, `events.py`, `services.py`, viewsets, admin).
- **Fan-out:** an edit to `audit.services.record_event`.
- **Wiring:** two router registrations, factories, and the final verification report.

### Models (spec `webhook-endpoints`, `webhook-event-fanout`)

- **`WebhookEndpoint`**
  - Fields: `organization` (PROTECT), `url` (`URLField`), `event_types` (`JSONField(default=list)`), `active` (default `True`), `signing_secret` (`CharField`, set by the service or admin save to `secrets.token_urlsafe(32)`), `created_at`.
- **`WebhookDelivery`**
  - Fields: `endpoint` (PROTECT), `event_type`, `payload` (`JSONField`), `status` (`pending` / `succeeded` / `failed`), `attempts` (`PositiveIntegerField`), `next_attempt_at` (nullable), `last_error` (`TextField`, default `""`), `created_at`.

### Contracts this component provides

| Name | Signature | Consumers |
|---|---|---|
| `webhooks.events.EVENT_TYPES` | `tuple[str, ...]` of the 13 names, in Global Constraints order | serializers, admin form |
| `webhooks.events.normalize_event_types` | `(value: list) -> list[str]`. Raises `ValidationError` with `"Select at least one event type."`, `f"Unknown event type: {name}."` or `f"Duplicate event type: {name}."`; returns the names sorted by `EVENT_TYPES` index | API, admin |
| `webhooks.services.enqueue_deliveries` | `(entry: AuditLog) -> list[WebhookDelivery]`. A no-op unless `entry.action in EVENT_TYPES`. Selects `WebhookEndpoint.objects.filter(organization_id=entry.organization_id, active=True)` and filters `entry.action in ep.event_types` in Python, because SQLite does not support `JSONField` `contains`. Builds payload `{"type", "created_at", "organization": slug, "data": entry.data}`, with `created_at` rendered by DRF `DateTimeField().to_representation(entry.created_at)`. Inserts with `bulk_create`, setting `next_attempt_at=timezone.now()`. | `audit.services.record_event` |
| `webhooks.services.record_attempt` | `(delivery, ok: bool, error: str \| None = None) -> WebhookDelivery`; D2 pattern on the delivery row; raises `DeliveryNotPending` | operators, tests |
| `webhooks.services.DeliveryNotPending` | `Exception` with message `f"Delivery {id} is {status}; only pending deliveries accept attempts."` | tests |
| `webhooks.services.redeliver` | `(*, delivery, actor) -> WebhookDelivery` | API |

**Edit to `record_event`:** after `AuditLog.objects.create(...)`, it runs `from webhooks.services import enqueue_deliveries; enqueue_deliveries(entry)`. The deliveries share the caller's transaction, which delivers the "Failure after record_event rolls back both" scenario.

### API (spec `webhook-access`, `webhook-redelivery`)

- **Viewsets:**
  - `WebhookEndpointViewSet` has `min_roles` of admin for `list`, `retrieve`, `create`, `update` and `partial_update`, and no `destroy`.
  - `WebhookDeliveryViewSet` offers `list`, `retrieve` and `redeliver`, all admin.
  - Write minimum is admin, so members and viewers get 403 on every method.
- **Querysets:** endpoints filter `organization=self.organization`; deliveries filter `endpoint__organization=self.organization` with `select_related("endpoint")`.
- **Serializers:** `WebhookEndpointCreateSerializer` returns `signing_secret`. `WebhookEndpointSerializer`, used for read, list, PUT, PATCH and audit `data`, omits it.
- **Endpoint lock rows:** create locks the organization row; PUT and PATCH lock the endpoint row. A PUT or PATCH equal to the stored values, with `event_types` compared as sets, returns 200 with no audit row. Lock-conflict bodies follow Global Constraints.
- **Redeliver:** `lock_row(WebhookDelivery)`, re-check the caller, re-read the delivery, then `Conflict("Only failed deliveries can be redelivered.")` if it is not failed. Otherwise reset the delivery and record `webhook_delivery.redelivered`. The view wraps the call in `api_lock_conflict("The delivery is being changed by another request. Try again.")`.
- **`record_attempt`:** never converts a locked-database error. It writes `webhook_delivery.succeeded` or `webhook_delivery.failed` with `actor=None` and the organization `delivery.endpoint.organization`.

### Admin

`WebhookEndpointAdmin`:

- `fields = ("organization", "url", "event_types", "active")` on add;
- `organization` is read-only on change;
- `signing_secret` is never in `fields`, `list_display` or `readonly_fields`;
- `save_model` generates the secret on add;
- the form's `clean_event_types` calls `normalize_event_types`;
- no audit row is written.

`WebhookDeliveryAdmin` is view-only (D11).

### Final verification (spec `build-verification`)

1. Run `uv sync` on a fresh clone of the head of the webhooks-store branch, and record its SHA. The report makes no claim about `main` after the merge; the whole-repo review checks that before `base-v1`.
2. With `UV_OFFLINE=1`, run the five commands.
3. Run `cloc --include-lang=Python tenancy customers catalog audit invoicing payments subscriptions webhooks config --exclude-dir=migrations,tests`, but only if `cloc` is already installed. If not, mark the size `not measured` and quote the error.
4. Produce the six-row table.

The `socket.socket.connect` patch test covers "Nothing is sent".

### Requirement map

| Spec capability | Delivered by |
|---|---|
| `webhook-endpoints` | model, `normalize_event_types`, endpoint services and viewset, admin |
| `webhook-event-fanout` | `enqueue_deliveries`, `record_event` edit |
| `webhook-delivery-retry` | `record_attempt`, file-database scenarios `test_S6_concurrent_*` |
| `webhook-redelivery` | `redeliver`, delivery viewset |
| `webhook-access` | role minimums, scoped querysets |
| `build-verification` | verification report |

---

## Risks / Trade-offs

- **SQLite serializes all writers.** Every guarded change takes a database-wide write lock. Throughput is one writer at a time, and a long `run_billing` period can push API writes to the 409 "being changed" responses after the `sqlite3` default busy timeout of 5 seconds. Each billing period is one short transaction, which limits this. It is accepted because R9 fixes SQLite.
- **No-op UPDATEs have side effects.** `UPDATE t SET id = id` does not change `auto_now` fields, because `QuerySet.update` skips them. It does, however, count as a write for SQLite change counters. No triggers exist, so nothing observes it.
- **Savepoints in tests.** Lock-order tests run inside pytest-django's outer transaction, so the service's `atomic()` block starts with a `SAVEPOINT`, and the token lookup, membership read and `get_object()` run before it. `tests.sql.block_statements` slices from that first `SAVEPOINT` to its `RELEASE SAVEPOINT` and drops the savepoint lines, so its first statement is the lock `UPDATE`. A test that forgets the helper will fail misleadingly.
- **Stored money counters can drift** if a future code path writes `Invoice` outside the services. Admin is view-only, and `assert_invoice_consistent` runs in money tests. Code that writes through the shell is not protected.
- **Case-insensitive email is ASCII-only.** SQLite's `LOWER()` and `LIKE` (used by `iexact`) fold ASCII only. Two emails that differ only in non-ASCII case are treated as distinct by both the check and the constraint. They agree with each other, so there is never a 500.
- **`audit` → `webhooks` import** breaks the layering in one documented place (D7). The alternative, a registry or signal, hides the fan-out.
- **Overriding Django admin's `delete_view` for POST** depends on Django 5.2 internals: the redirect for a missing object, and the template for the 409 page. The pin `<5.3` bounds this risk.
- **Data-migration tests migrate `tenancy` back to `0002`.** That unapplies every dependent app's migrations, which is slow and grows with each component. These tests are marked `django_db(transaction=True)` and kept to one forward/backward cycle each.
- **Concurrency tests spawn subprocesses**, each running `migrate` on a temporary file. That adds seconds per scenario. CI's 10-minute `timeout-minutes` (`.github/workflows/ci.yml:14`) is the hard limit. Scenarios that share setup reuse one migrated file through a session-scoped fixture that copies it.
- **`TEST_REQUEST_DEFAULT_FORMAT: "json"`** is an extra `REST_FRAMEWORK` key that no spec asks for. Specs assert individual keys, not the whole dict, so it is safe. It changes the default for tests only.
- **The 3,000-line target** may not be met by an honest build. Webhooks-store reports the `cloc` figure and adds no padding, per the proposal.