# Tasks: tenancy-core (MLT-68, component A)

Baseline on this branch (each file re-read for this list):

- `config/settings.py`
  - `INSTALLED_APPS` is at lines 24–33: the six `django.contrib.*` apps, `rest_framework` and `django_filters`.
  - `MIDDLEWARE` is at lines 35–43.
  - `DATABASES` is at lines 64–69. It reads `DJANGO_DB_PATH` and defaults to `str(BASE_DIR / "db.sqlite3")`. No `OPTIONS` are set.
  - `TIME_ZONE = "UTC"` and `USE_TZ = True` are at lines 79 and 81.
  - `REST_FRAMEWORK` is at lines 87–90. It sets only `DEFAULT_PERMISSION_CLASSES` and `DEFAULT_FILTER_BACKENDS`.
- `config/urls.py` routes only `admin/` and `api/health/` (name `health`).
- `config/views.py` holds `health()`, which uses `@api_view(["GET"])` and `@permission_classes([AllowAny])`.
- `tests/__init__.py` exists. `tests/test_smoke.py` holds `test_system_check_passes` and `test_health_answers_without_login`.
- `pyproject.toml`
  - The runtime dependencies are `django>=5.2.20,<5.3`, `djangorestframework>=3.18.3,<3.19` and `django-filter>=26.2`.
  - `[tool.uv] package = false`.
  - pytest: `DJANGO_SETTINGS_MODULE = "config.settings"`, `python_files = ["test_*.py"]`, `testpaths = ["tests"]`.
  - ruff: `line-length = 100`, `target-version = "py312"`, `extend-exclude = ["**/migrations/*.py"]`, `select = ["E", "F", "W", "I", "B", "UP", "DJ"]`.
- `.github/workflows/ci.yml` runs `uv sync --locked`, `uv run ruff check .`, `uv run python manage.py check` and `uv run pytest -q` on pull requests only, with `timeout-minutes: 10`.
- `uv.lock` resolves django 5.2.20, djangorestframework 3.18.3, django-filter 26.2 and pytest-django 4.14.0.

Only two existing files may be edited: `config/settings.py` (in `INSTALLED_APPS` and `REST_FRAMEWORK` only) and `config/urls.py`. Leave `pyproject.toml`, `.github/workflows/ci.yml`, `tests/test_smoke.py`, `config/views.py` and `manage.py` exactly as they are.

Conventions for every block:

- **Commands.** Every check goes through `uv`:
  - `uv run pytest -q <path>`
  - `uv run ruff check .`
  - `uv run python manage.py check`
- **Test layout.**
  - New tests go in `tests/<app>/test_*.py`, and every new test directory gets an `__init__.py`. That way `tests.tenancy.test_auth` cannot clash with the top-level `tenancy` package.
  - Support modules that are not tests (`tests/factories.py`, `tests/api.py`, `tests/concurrency.py`, `tests/concurrent_runner.py`, `tests/concurrent_scenarios/`, `tests/sql.py`, `tests/clock.py`) must not match `test_*.py`.
- **Code style.**
  - Tests are plain functions with full type hints.
  - Application code reads the clock through `from django.utils import timezone` and `timezone.now()`.
  - Services reach the seams through `from tenancy import hooks, locking`. That is what makes `monkeypatch.setattr("tenancy.hooks.before_transaction", ...)` and `monkeypatch.setattr("tenancy.locking.lock_row", ...)` take effect.
  - Services and admin modules (`tenancy/services.py`, `customers/services.py`, `catalog/services.py`, `tenancy/admin.py`) reach the audit helper through the module: `from audit import services as audit_services`, then `audit_services.record_event(...)`. They never use `from audit.services import record_event`. This is what makes `monkeypatch.setattr("audit.services.record_event", ...)` take effect in every module, so every test patches that one target.
- **Guarded writes.** Every guarded write runs these steps in order:
  1. `hooks.before_transaction("<point>", ...)`
  2. `transaction.atomic()`
  3. `locking.lock_row(...)`
  4. `recheck_caller(...)`
  5. Re-read the target and make the checks in the shared order.
  6. Write only the fields that changed.
  7. `record_event(...)` when the change is audited.

  The view wraps the service call in `locking.api_lock_conflict("<409 detail>")`. Services never catch `OperationalError`.
- **Models and serializers.**
  - Every model defines `__str__` (ruff DJ008).
  - Serializers and admin forms list `fields` explicitly, never `"__all__"`.
  - Every list queryset has an explicit `order_by`, so the paginator never emits `UnorderedObjectListWarning`.
  - `# noqa: DJ001` is used only on `AuditLog.from_state`, `AuditLog.to_state` and `Price.interval`.

## 1. Token login and organization settings read (walking skeleton)

A user exchanges a username and password for a token, and any member reads their organization's settings at `GET /api/orgs/<slug>/`. A non-member and an unknown slug both get the same 404. The role mechanism every later viewset uses arrives here too: a per-action minimum role, a default of `viewer` for undeclared reads and `owner` for undeclared unsafe actions, and the write minimum for methods a route does not offer.

**Settings.**

- `INSTALLED_APPS` gains `"rest_framework.authtoken"` and then `"tenancy"`, after `"django_filters"`.
- `REST_FRAMEWORK` gains these three keys. The two existing keys stay as they are.
  - `"DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"]`
  - `"DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]`
  - `"TEST_REQUEST_DEFAULT_FORMAT": "json"`

**The `tenancy` app.**

- Contents: `Organization`, `Membership`, `Role`, `ROLE_RANK`, `role_at_least`, `TenantRolePermission`, `TenantViewSetMixin`, `TenantGenericViewSet` and `OrganizationSerializer`.
- `OrganizationViewSet(TenantGenericViewSet)`:
  - `min_roles = {"retrieve": "viewer"}`;
  - `get_object()` returns `self.organization`;
  - `retrieve` returns `OrganizationSerializer(self.organization).data`.
- `config/urls.py`:
  - `tenant_router = SimpleRouter()`, with no registrations yet;
  - `path("api/auth/token/", obtain_auth_token, name="auth-token")`;
  - `path("api/orgs/<slug:org_slug>/", OrganizationViewSet.as_view({"get": "retrieve"}), name="org-settings")`, placed before `path("api/orgs/<slug:org_slug>/", include(tenant_router.urls))`.
- Migrations:
  - `0001_initial`: Organization without `slug`, plus Membership.
  - `0002_organization_slug_nullable`.
  - `0003_fill_organization_slug`: `RunPython(forward, reverse)` using `apps.get_model` only.
    - `forward` iterates `Organization.objects.order_by("id")`. It computes `slugify(name) or "org"` and adds `-2`, `-3` and so on against the set of slugs already used.
    - `reverse` sets `slug=None` on every row.
  - `0004_organization_slug_unique`.

**`TenantRolePermission.has_permission(request, view)`:**

1. It returns `False` for an anonymous request. DRF then answers 401 `{"detail": "Authentication credentials were not provided."}` with `WWW-Authenticate: Token`.
2. It calls `view.resolve_tenant()`. That reads `Organization` by `org_slug` and the caller's `Membership`, sets `view.organization` and `view.membership`, and raises `NotFound()` if either is missing.
3. It returns `role_at_least(view.membership.role, view.required_role())`.

**`required_role()`:**

- When `self.action` is declared in `min_roles`, it returns `min_roles[self.action]`.
- An undeclared safe method returns `"viewer"`.
- An undeclared unsafe action the viewset offers returns `"owner"`.
- When `self.action is None`, which happens for a method the route does not offer, it returns `write_min_role()`.

`write_min_role()` returns the lowest minimum among the offered unsafe actions after those defaults. For a viewset that offers no unsafe action, it returns the read minimum. With the order permission → handler lookup, the spec's sequence follows: 401 → 404 → 403 → 405.

**Acceptance criteria.**

- **Token login** (`tests/tenancy/test_auth.py`):
  - Valid credentials posted as JSON get 200 `{"token": <key>}`. The key equals the user's `Token` row, and a second login returns the same key.
  - A wrong password, an unknown username and an `is_active=False` user each get 400 `{"non_field_errors": ["Unable to log in with provided credentials."]}`, with no `token` key.
  - A post with only a username gets 400 `{"password": ["This field is required."]}`.
  - `GET /api/auth/token/` gets 405 `{"detail": "Method \"GET\" not allowed."}`.
  - `Authorization: Token notarealkey` on `GET /api/orgs/<slug>/` gets 401 `{"detail": "Invalid token."}`.
  - A user created by `createsuperuser --noinput` with `DJANGO_SUPERUSER_PASSWORD` set gets 200 and a token.
  - Anonymous posts of `{"username": "new", "password": "pw"}` to `/api/auth/register/`, `/api/users/` and `/api/signup/` each get 404, and no User row is created.
  - `settings.AUTH_USER_MODEL == "auth.User"`.
- **Authentication and rendering** (same file):
  - A superuser who is a member of the organization logs in at `/admin/login/` and then sends `GET /api/orgs/<slug>/` with only the session cookie. The response is 401 `{"detail": "Authentication credentials were not provided."}` with `WWW-Authenticate: Token`.
  - A valid `Authorization: Basic <base64 username:password>` header alone gets the same 401 body.
  - A member sending `Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8` gets 200 with `Content-Type: application/json`.
  - `Accept: text/html` alone gets 406 `{"detail": "Could not satisfy the request Accept header."}` with `Content-Type: application/json`, and the body does not contain `<html`.
- **Settings pinned** (`tests/test_settings.py`):
  - `DEFAULT_AUTHENTICATION_CLASSES == ["rest_framework.authentication.TokenAuthentication"]`.
  - `DEFAULT_RENDERER_CLASSES == ["rest_framework.renderers.JSONRenderer"]`.
  - `DEFAULT_PERMISSION_CLASSES == ["rest_framework.permissions.IsAuthenticated"]`.
  - `DEFAULT_FILTER_BACKENDS == ["django_filters.rest_framework.DjangoFilterBackend"]`.
  - `settings.MIDDLEWARE` equals exactly `["django.middleware.security.SecurityMiddleware", "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware", "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware"]`.
  - `DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"`.
  - In a subprocess with `DJANGO_DB_PATH=<tmp file>`, `DATABASES["default"]["NAME"]` equals that path.
  - A superuser who posts valid credentials to `/admin/login/` then gets 200 from `GET /admin/`.
  - Anonymous `GET /api/health/` gets 200 `{"status": "ok"}` with `Content-Type: application/json`.
- **Organization settings read** (`tests/tenancy/test_organization_settings.py`):
  - A viewer of `acme` gets 200 from `GET /api/orgs/acme/`. The body has exactly the keys `name`, `slug` and `payment_terms_days`, holding the stored values.
  - An organization created without `payment_terms_days` reads 30.
  - A user who is a member of `beta` only gets 404 `{"detail": "Not found."}` from `/api/orgs/acme/`.
  - A member of `acme` gets a byte-identical 404 for `/api/orgs/no-such-org/`.
  - An organization with no membership gets 404 `{"detail": "Not found."}` for any authenticated user.
  - `POST /api/orgs/` with `{"name": "New"}` gets 404, and no Organization row is created.
  - Anonymous `GET /api/orgs/acme/` gets 401.
  - `django.urls.resolve("/api/orgs/acme/")` gives `kwargs["org_slug"] == "acme"`.
- **Role defaults** (`tests/tenancy/test_role_fallback.py`):
  - `tests/tenancy/role_fallback_urls.py` mounts a test-only `RoleFallbackViewSet(TenantGenericViewSet)` at `api/orgs/<slug:org_slug>/` through a `SimpleRouter` registration `"fallback"` (basename `fallback`). It declares no `min_roles`. It defines `list`, which returns 200 `{"ok": true}`, and `create`, which returns 201 `{"ok": true}`. The tests use it through `@pytest.mark.urls("tests.tenancy.role_fallback_urls")`.
  - An admin's POST gets 403 `{"detail": "You do not have permission to perform this action."}`, and an owner's POST gets 201.
  - A viewer's GET of the list gets 200.
  - On the list route, which does not offer DELETE, an admin's DELETE gets 403 and an owner's DELETE gets 405 `{"detail": "Method \"DELETE\" not allowed."}`.
- **Models** (`tests/tenancy/test_models.py`):
  - A second `Membership` for the same user and organization raises `IntegrityError`.
  - Two organizations with the same slug raise `IntegrityError`.
  - `user.delete()` on a user with a membership raises `django.db.models.ProtectedError`, and the user and the membership remain.
  - `Token.objects.create(user=...)` succeeds.
  - `make_user()`, `make_org()` and `make_membership()`, each called with no arguments, return a saved instance.
- **Migrations** (`tests/test_migrations.py`):
  - **Migrate on an empty file.** A subprocess runs `manage.py migrate` from the repository root with `DJANGO_DB_PATH=<tmp>/empty.sqlite3`. It exits 0. `sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type='table' AND name='authtoken_token'")` then returns one row.
  - **Makemigrations check.** A subprocess runs `manage.py makemigrations --check --dry-run` with the same `DJANGO_DB_PATH`. It exits 0, and stdout contains `No changes detected`.
  - **Slug data migration.** This runs under `@pytest.mark.django_db(transaction=True)` with `MigrationExecutor(connection)`, calling `executor.loader.build_graph()` after each `migrate`:
    1. Migrate to `[("tenancy", "0002_organization_slug_nullable")]`.
    2. Insert "Acme Co", "Acme Co", "Acme-Co" and "!!!" through `executor.loader.project_state(...).apps.get_model("tenancy", "Organization")`.
    3. Migrate to `0003_fill_organization_slug`. The slugs are `acme-co`, `acme-co-2`, `acme-co-3` and `org`, in insertion order.
    4. Migrate back to `0002`. Every slug is `None`.
    5. Migrate to `executor.loader.graph.leaf_nodes()`.

**Exercise.** Run `uv run pytest -q tests/test_settings.py tests/tenancy tests/test_migrations.py`. Then run `uv run python manage.py migrate`, create a user and an owner membership in `manage.py shell`, `POST /api/auth/token/`, and `GET /api/orgs/<slug>/` with the token.

Interfaces:
- Produces: `POST /api/auth/token/` → `rest_framework.authtoken.views.obtain_auth_token` (URL name `auth-token`); body `{"username": str, "password": str}` → 200 `{"token": str}`
- Produces: `GET /api/orgs/<slug:org_slug>/` → `tenancy.views.OrganizationViewSet` (URL name `org-settings`) → 200 `{"name": str, "slug": str, "payment_terms_days": int}`
- Produces: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Produces: `tenancy.models.Organization(name: CharField(max_length=200), slug: SlugField(max_length=220, unique=True), payment_terms_days: PositiveIntegerField(default=30), created_at: DateTimeField(auto_now_add=True))` with `CheckConstraint(condition=Q(payment_terms_days__gte=0), name="organization_payment_terms_days_gte_0")`
- Produces: `tenancy.models.Membership(user: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="memberships"), organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="memberships"), role: CharField(max_length=10, choices=Role.choices))` with `UniqueConstraint(fields=["user", "organization"], name="membership_unique_user_org")`
- Produces: `tenancy.roles.Role(models.TextChoices)` with `OWNER = "owner"`, `ADMIN = "admin"`, `MEMBER = "member"`, `VIEWER = "viewer"`
- Produces: `tenancy.roles.ROLE_RANK: dict[str, int] = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}`
- Produces: `tenancy.roles.role_at_least(role: str, minimum: str) -> bool`
- Produces: `tenancy.permissions.TenantRolePermission(rest_framework.permissions.BasePermission).has_permission(self, request, view) -> bool`
- Produces: `tenancy.viewsets.TenantViewSetMixin` with class attribute `min_roles: dict[str, str]` and methods `resolve_tenant(self) -> None` (sets `self.organization`, `self.membership`; raises `rest_framework.exceptions.NotFound()`), `required_role(self) -> str`, `write_min_role(self) -> str`, `get_serializer_context(self) -> dict` (adds `"organization"`)
- Produces: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Produces: `tenancy.serializers.OrganizationSerializer(serializers.ModelSerializer)` with `Meta.fields = ("name", "slug", "payment_terms_days")`, `Meta.read_only_fields = ("slug",)`
- Produces: `tests.factories.make_user(username: str | None = None, password: str = "pw", **kw) -> User`
- Produces: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Produces: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Produces: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: token-auth (every requirement and scenario); api-platform-settings ("Session authentication is off for the API", "HTTP Basic authentication is off for the API", "The API renders JSON only", "Default permission stays IsAuthenticated" › Setting value is unchanged, "Default filter backend stays DjangoFilterBackend", "Middleware stays unchanged for Django admin", "SQLite stays the database" › Engine is SQLite and Path follows DJANGO_DB_PATH, "Installed apps for the tenant foundation" › Token table exists after migrate); health-endpoint ("Health endpoint stays anonymous and unchanged"); organization-settings ("Any member reads organization settings"; "No API endpoint creates, replaces or deletes an organization" › No create route); tenant-access ("Organization resolved from the slug for every tenant request"; "Non-members and unknown slugs get the same 404" › Non-member is refused with 404 and Unknown slug; "Role ranks and per-action minimum role" › Undeclared unsafe action falls back to owner and Undeclared read falls back to viewer); memberships ("Membership model"; "The organization keeps at least one owner" › Organization without an owner); migrations-and-checks ("Organization slug arrives in three migrations", "Migrate and makemigrations checks run in pytest; CI file unchanged"); operator-admin ("Every model of this component is registered in Django admin, unscoped" › Referenced records cannot be deleted, the user-with-membership case)

## 2. Owner changes organization settings, audited and serialized under the write lock

The owner can `PATCH /api/orgs/<slug>/` to change `name` and `payment_terms_days`. Every other role gets 403, and a `slug` in the body is ignored. A PATCH that changes something writes one `organization.updated` audit row in the same transaction.

This block also builds the guarded-change machinery every later write uses:

- the lock, guard and hook seams;
- `Conflict` and `BadRequest`;
- `PatchUpdateMixin`;
- the `audit` app, with `AuditLog`, `record_event` and migration `audit/0001_initial` (no API yet);
- the subprocess concurrency harness;
- the `ast` layering test.

`INSTALLED_APPS` gains `"audit"` after `"tenancy"`. Blocks 5 and 6 insert `"customers"` and `"catalog"` before it, so the final order is `tenancy`, `customers`, `catalog`, `audit`. On `AuditLog`, `from_state` and `to_state` carry `# noqa: DJ001`.

**Viewset and route.**

- `OrganizationViewSet` becomes `OrganizationViewSet(PatchUpdateMixin, TenantGenericViewSet)` with:
  - `min_roles = {"retrieve": "viewer", "partial_update": "owner"}`;
  - `lock_conflict_detail = "The organization is being changed by another request. Try again."`;
  - `perform_patch` calling `update_settings`.
- The route becomes `as_view({"get": "retrieve", "patch": "partial_update"})`.
- `write_min_role()` is now `"owner"`, so for PUT and DELETE an owner gets 405 and an admin, member or viewer gets 403.
- `OrganizationSerializer` declares `payment_terms_days = serializers.IntegerField(min_value=0)`.

**`update_settings(*, organization, actor, data)`:**

1. `hooks.before_transaction("tenancy.update_settings", organization_id=organization.pk)`.
2. `transaction.atomic()`.
3. `locking.lock_row(Organization, organization.pk)`.
4. `recheck_caller(organization_id=organization.pk, user=actor, min_role="owner")`.
5. Re-read the organization.
6. Save only the `name` and `payment_terms_days` values that differ from the fresh read, using `update_fields`.
7. Only if something changed: `record_event(org, actor, "organization.updated", org, None, None, OrganizationSerializer(org).data)`.

**`recheck_caller(*, organization_id, user, min_role)`:**

- It reads `Membership.objects.select_for_update().filter(organization_id=organization_id, user=user).first()`.
- `None` raises `NotFound()`. A rank below `min_role` raises `PermissionDenied()`.

**Locking helpers.**

- `api_lock_conflict(detail)` converts only an `OperationalError` for which `is_database_locked(exc)` is true, meaning `isinstance(exc, django.db.OperationalError) and "database is locked" in str(exc)`. It re-raises that error as `Conflict(detail)`, and re-raises every other exception unchanged.

**Acceptance criteria.**

- **Owner, refusals and validation** (`tests/tenancy/test_settings_patch.py`):
  - The owner's `{"name": "Acme Ltd", "payment_terms_days": 14}` gets 200 with those values, and a following GET shows them.
  - An admin's `{"payment_terms_days": 14}` gets 403 `{"detail": "You do not have permission to perform this action."}`, and the value is unchanged.
  - `{"payment_terms_days": -1}` gets 400 `{"payment_terms_days": ["Ensure this value is greater than or equal to 0."]}`, and the value is unchanged.
  - `{"payment_terms_days": 0}` gets 200 with 0.
  - `{"slug": "other", "name": "Acme 2"}` gets 200 with `slug` `"acme"` and `name` `"Acme 2"`, and `GET /api/orgs/other/` then gets 404.
  - The owner's `DELETE` gets 405 `{"detail": "Method \"DELETE\" not allowed."}` and the owner's `PUT` with all fields gets 405 `{"detail": "Method \"PUT\" not allowed."}`. The organization still exists.
  - An admin's `DELETE` gets 403, and the organization still exists.
  - A viewer's PATCH gets 403, and nothing changes.
- **Audit row:**
  - A change from 30 to 14 writes exactly one row: `action="organization.updated"`, the owner as actor, `object_type="organization"`, `from_state=None`, `to_state=None` and `data["payment_terms_days"] == 14`.
  - A PATCH with values equal to the stored ones gets 200 and writes no row.
  - A refused PATCH writes no row.
- **Fresh-read recheck.** A test replacement for `tenancy.hooks.before_transaction` changes the owner's membership to `admin`. The PATCH gets 403, and the organization's `name` and `payment_terms_days`, and the AuditLog count, match what the test read before the request.
- **Lock conflict.**
  - With `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, the PATCH gets 409 `{"detail": "The organization is being changed by another request. Try again."}`, not 500. Nothing changes, and no audit row is written.
  - A unit test shows that `api_lock_conflict` re-raises `OperationalError("disk I/O error")` unchanged.
- **`record_event`** (`tests/audit/test_record_event.py`):
  - One call inside `atomic()` writes exactly one row. Its `object_type` is `obj._meta.model_name` (`"membership"` for a membership) and its `object_id` is `obj.pk`, or the `object_id=` keyword when that is given.
  - Raising an exception inside the same `atomic()` leaves no row.
  - `actor=None` saves a null actor.
  - `data` holding a `datetime` is stored as the string that `JSONRenderer` renders, because it is normalized with `json.loads(JSONRenderer().render(data))`.
  - `user.delete()` on a user who has no membership but is the actor of a row raises `ProtectedError`. The user and the row remain.
- **Concurrency** (`tests/tenancy/test_settings_concurrency.py`):
  - `run_scenario("tenancy.settings_patch_twice", tmp_path)` starts two owner threads, released together by `threading.Barrier(2)`. Each sends `{"payment_terms_days": 14}` to an organization at 30.
  - Both responses are 200 with 14, and neither is 500.
  - Exactly one new `organization.updated` row exists.
  - The result includes `DATABASES["default"]["NAME"]` as the subprocess saw it, and the test asserts that it equals `str(tmp_path / "db.sqlite3")`.
- **Harness.** `tests/concurrency.py` starts `[sys.executable, "-m", "tests.concurrent_runner", name, json.dumps(params)]` with `cwd` set to the repository root and an environment made of `os.environ` plus `DJANGO_SETTINGS_MODULE=config.settings` and `DJANGO_DB_PATH=<tmp_path>/db.sqlite3`.
  - The runner calls `django.setup()`, then `call_command("migrate", verbosity=0)`, then `tests.concurrent_scenarios.<app>.<func>(**params)`. It prints the result as JSON on the last stdout line.
  - Each thread builds its own `APIClient` through `tests.api.client_for`. An exception escaping the request is recorded as `{"status": 500, "error": repr(exc)}`. Each thread calls `django.db.connections.close_all()` in `finally`.
  - A non-zero exit fails the test, and the failure message includes the subprocess's stderr.
  - `tests/concurrent_scenarios/__init__.py` exists.
  - A session-scoped fixture in `tests/conftest.py` may copy one migrated template file into `tmp_path` first, so that the subprocess's `migrate` has nothing to do.
- **Layering** (`tests/test_layering.py`). An `ast` scan covers whichever of `tenancy/`, `customers/`, `catalog/` and `audit/` exist, skipping `migrations/`. It allows these imports between project apps:
  - `customers` and `catalog` → `tenancy`;
  - `audit` → `tenancy`, `customers` and `catalog`;
  - any app → `audit.services`. This is the sanctioned exception for the `record_event` calls of D7. `from audit import services as audit_services` counts as an import of `audit.services`.

  Every other import between project apps fails the test. The scan also fails any `ast.ImportFrom` that imports `record_event` by name, such as `from audit.services import record_event`, because a by-name import makes the `audit.services.record_event` patch target do nothing.

**Exercise.** Run `uv run pytest -q tests/tenancy/test_settings_patch.py tests/tenancy/test_settings_concurrency.py tests/audit tests/test_layering.py`. Then PATCH `/api/orgs/<slug>/` with an owner token and read the `AuditLog` row in `manage.py shell`.

Interfaces:
- Produces: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int` (runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})`)
- Produces: `tenancy.locking.is_database_locked(exc: BaseException) -> bool`
- Produces: `tenancy.locking.api_lock_conflict(detail: str)` (context manager; re-raises a locked-database `OperationalError` as `Conflict(detail)`)
- Produces: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership` (raises `NotFound()` or `PermissionDenied()`)
- Produces: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Produces: `tenancy.exceptions.Conflict(rest_framework.exceptions.APIException)` with `status_code = 409`, `default_code = "conflict"`
- Produces: `tenancy.exceptions.BadRequest(rest_framework.exceptions.APIException)` with `status_code = 400`
- Produces: `tenancy.viewsets.PatchUpdateMixin` with `partial_update(self, request, *args, **kwargs) -> Response` (calls `self.get_object()`, validates `self.get_serializer(instance, data=request.data, partial=True)`, then inside `api_lock_conflict(self.lock_conflict_detail)` calls `self.perform_patch(instance, serializer.validated_data)` and returns 200 with `self.get_read_serializer(result).data`), subclass hook `perform_patch(self, instance, data: dict) -> Model`, class attribute `lock_conflict_detail: str`, class attribute `read_serializer_class: type[Serializer] | None = None`, method `get_read_serializer(self, instance) -> Serializer` (returns `read_serializer_class(instance, context=self.get_serializer_context())`, or `self.get_serializer(instance)` when `read_serializer_class` is `None`)
- Produces: `tenancy.services.update_settings(*, organization, actor, data: dict) -> Organization`
- Produces: `PATCH /api/orgs/<slug:org_slug>/` (owner) → 200 `{"name": str, "slug": str, "payment_terms_days": int}`
- Produces: `audit.models.AuditLog(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="audit_rows"), actor: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, null=True, related_name="+"), action: CharField(max_length=64), object_type: CharField(max_length=64), object_id: PositiveBigIntegerField(), from_state: CharField(max_length=64, null=True), to_state: CharField(max_length=64, null=True), data: JSONField(), created_at: DateTimeField(auto_now_add=True))` with `Meta.ordering = ("-created_at", "-id")` and `Index(fields=["organization", "object_type", "object_id"], name="auditlog_org_object_idx")`
- Produces: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Produces: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 1: `tenancy.models.Organization(name: CharField(max_length=200), slug: SlugField(max_length=220, unique=True), payment_terms_days: PositiveIntegerField(default=30), created_at: DateTimeField(auto_now_add=True))` with `CheckConstraint(condition=Q(payment_terms_days__gte=0), name="organization_payment_terms_days_gte_0")`
- Consumes: Block 1: `tenancy.models.Membership(user: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="memberships"), organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="memberships"), role: CharField(max_length=10, choices=Role.choices))` with `UniqueConstraint(fields=["user", "organization"], name="membership_unique_user_org")`
- Consumes: Block 1: `tenancy.roles.role_at_least(role: str, minimum: str) -> bool`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `tenancy.serializers.OrganizationSerializer(serializers.ModelSerializer)` with `Meta.fields = ("name", "slug", "payment_terms_days")`, `Meta.read_only_fields = ("slug",)`
- Consumes: Block 1: `tests.factories.make_user(username: str | None = None, password: str = "pw", **kw) -> User`
- Consumes: Block 1: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: organization-settings ("Only the owner changes settings", every scenario; "Slug cannot be changed through the API"; "No API endpoint creates, replaces or deletes an organization" › Delete is not allowed, PUT is not allowed and Admin delete is refused with 403); tenant-access ("Viewer reads this component's tenant data" › Viewer writes are refused, the organization PATCH case; "Server-set fields are read-only", the slug case); api-platform-settings ("SQLite stays the database" › Caller's role is re-checked on the fresh read for every write of this component, the settings PATCH case, and Concurrency tests use a file-based database); audit-log ("AuditLog model"; "record_event helper" › One row written and Caller rollback removes the row; "Other audited changes of this component" › Settings change writes one row); operator-admin ("Every model of this component is registered in Django admin, unscoped" › Referenced records cannot be deleted, the audit-actor case)

## 3. Membership management with the last-owner rule

`/api/orgs/<slug>/memberships/` lets every member list and retrieve memberships, shown as `{"id", "username", "role"}`. Admins and owners add existing users by username, admins and owners PATCH roles, and anyone deletes their own membership. Admin scope, the last-owner rule and the audit rows are all enforced on a fresh read under the organization write lock.

This block also turns on pagination and normalizes every lookup 404 to `{"detail": "Not found."}`.

**Settings and viewset.**

- `REST_FRAMEWORK` gains `"DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination"` and `"PAGE_SIZE": 50`.
- `TenantViewSetMixin.get_object()` catches `django.http.Http404` and raises `NotFound()`. The paginator's `NotFound("Invalid page.")` is never raised from `get_object`, so it passes through unchanged.
- `MembershipViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, DestroyModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin", "partial_update": "admin", "destroy": "viewer"}`, so `write_min_role()` is `"viewer"`;
  - queryset `Membership.objects.filter(organization=self.organization).select_related("user").order_by("id")`;
  - `lock_conflict_detail = "The organization is being changed by another request. Try again."`, and `create` and `destroy` also wrap their service calls in `api_lock_conflict(...)` with that detail;
  - registered with `tenant_router.register("memberships", MembershipViewSet, basename="memberships")`.
- Serializers:
  - Create serializer: `username = CharField()`, `role = ChoiceField(Role.choices)`.
  - Update serializer: `role = ChoiceField(Role.choices, required=False)` only, so a `username` sent on PATCH is ignored.
  - `read_serializer_class = MembershipSerializer`.
  - `create` is overridden to return 201 with `self.get_read_serializer(membership).data`.

**Services.** Each service calls `hooks.before_transaction(...)` with point `"tenancy.create_membership"`, `"tenancy.update_membership"` or `"tenancy.delete_membership"`. It then opens `atomic()`, calls `locking.lock_row(Organization, org_id)`, and calls `recheck_caller` with `min_role` admin for create, admin for update and viewer for delete. The remaining checks run in this order:

1. **The target or user still exists.**
   - The target is re-read with `select_for_update`. If it is missing: `NotFound()`.
   - For create, the user is looked up by `username` on the fresh read. If it is missing: `ValidationError({"username": ["No user with this username."]})`.
2. **Admin scope (403 `PermissionDenied()`).**
   - When the caller is an admin, the target's current role must be `member` or `viewer`. On create, this is checked only when the named user already has a membership.
   - The role requested must also be `member` or `viewer`. For PATCH, that is the role sent, or the current role when none is sent.
   - A member or viewer may delete only their own membership.
   - A self-delete is allowed for every role.
3. **Already a member** (create only): `ValidationError({"username": ["This user is already a member of this organization."]})`.
4. **No-op PATCH.** A role equal to the current one returns the membership with 200 and writes no row.
5. **Last owner.** If `Membership.objects.filter(organization_id=..., role="owner").count() == 1` and the change deletes or demotes that owner: `BadRequest("The organization must keep at least one owner.")`.

On success the service writes one row through `record_event` with `MembershipSerializer(...).data`:

- `membership.created`: from_state `None`, to_state the role.
- `membership.updated`: from_state the old role, to_state the new role.
- `membership.deleted`: from_state the role, to_state `None`. Its `data` and `object_id=m.pk` are captured after the lock and before `m.delete()`.

**Acceptance criteria** (`tests/tenancy/test_memberships.py`):

- **List and lookup:**
  - A viewer in an organization with one owner, one admin and one viewer gets 200 with `count` 3. The body has `count`, `next`, `previous` and `results`, and each result has `id`, `username` and `role`.
  - `GET /memberships/<id>/` with an id no row has gets 404 `{"detail": "Not found."}`. The same body comes back for a `beta` membership id requested by a member of both organizations.
  - `django.urls.resolve("/api/orgs/acme/memberships/")` gives `kwargs["org_slug"] == "acme"`.
  - A non-member of `acme` listing `/api/orgs/acme/memberships/`, and a member of `acme` listing `/api/orgs/no-such-org/memberships/`, each get 404 `{"detail": "Not found."}`.
- **Create:**
  - An admin's `{"username": <existing user>, "role": "member"}` gets 201 with exactly the keys `id`, `username` and `role`. The added user's token then gets 200 from `GET /api/orgs/<slug>/`.
  - `"nobody"` gets 400 `{"username": ["No user with this username."]}` with role `member` and with role `admin`.
  - An existing member's username, posted by an admin with role `member` or `viewer`, gets 400 `{"username": ["This user is already a member of this organization."]}`.
  - Role `"boss"` gets 400 `{"role": ["\"boss\" is not a valid choice."]}`.
  - A member's create and a viewer's create each get 403 `{"detail": "You do not have permission to perform this action."}`.
  - An admin's create with role `admin` gets 403.
  - An admin posting an existing member's username with role `admin` gets 403.
  - An admin posting another existing admin's username with role `member`, or an existing owner's username with role `viewer`, gets 403.
  - An owner posting an existing admin's username with role `member` gets the already-a-member 400, and the role stays `admin`.
  - A hook that deletes the named user before the transaction leads to the unknown-username 400.
  - In every refused create, no membership is created, existing roles are unchanged and the AuditLog count is unchanged.
- **PATCH and DELETE scope:**
  - An admin changes a viewer to member (200) and removes a viewer (204, and the viewer no longer appears in the list).
  - An admin's `{"role": "admin"}` for a member gets 403, and the role is unchanged.
  - An admin's PATCH `{"role": "member"}`, or DELETE, on another admin gets 403, and the list is unchanged.
  - An admin's `{"role": "owner"}` or `{"role": "admin"}` on their own membership gets 403. The role stays `admin`, and the AuditLog count is unchanged.
  - A member deleting a viewer's membership gets 403, and the viewer is still listed.
  - A viewer's `{"role": "owner"}` on their own membership gets 403. The role stays `viewer`, and the AuditLog count is unchanged.
  - A viewer deleting their own membership gets 204, and their next `GET /api/orgs/<slug>/` gets 404 `{"detail": "Not found."}`.
  - An owner adds an admin (201 with role `admin`) and promotes an admin to owner (200, and the list shows two owners).
  - With two owners, one owner demotes themselves to admin (200).
  - An owner's `{"username": "someone-else", "role": "viewer"}` gets 200 with body exactly `{"id": <membership id>, "username": <original username>, "role": "viewer"}`.
- **Methods not offered.** `PUT` with `{"username": <username>, "role": "viewer"}` gets 405 `{"detail": "Method \"PUT\" not allowed."}` from an owner on a member's membership, and from a viewer on their own membership. The roles are unchanged.
- **Last owner:**
  - The only owner's self-DELETE gets 400 `{"detail": "The organization must keep at least one owner."}`, and they are still listed as `owner`.
  - The only owner's self-demotion to `admin` gets the same 400, and the role stays `owner`.
  - With two owners, deleting the other owner gets 204, and the list shows one owner.
  - In an organization created through the ORM with only an `admin` membership for user A and no owner, A adds a viewer (201), removes that viewer (204) and deletes their own membership (204). The organization is then left with no membership.
  - A refused last-owner change writes no audit row.
- **Audit:**
  - Add, role change and removal each write exactly one row with the action, `object_type` `"membership"`, `object_id` and states listed above. The add's actor is the admin.
  - `{"role": "viewer"}` for a viewer, and `{"username": "someone-else"}` alone for that viewer, each get 200 with role `viewer` and the original username, and write no row.
  - With `audit.services.record_event` patched to raise, an admin's add leaves no new Membership row and no new AuditLog row.
- **Fresh-read rechecks.** A test replacement for `tenancy.hooks.before_transaction` does one of the following, and in each case the AuditLog count matches what the test read before the request:
  - It changes the calling owner to `viewer` during a PATCH of a member to `admin`. The PATCH gets 403, and the member stays `member`.
  - It deletes the target viewer during an admin's PATCH. The PATCH gets 404 `{"detail": "Not found."}`, and no Membership row exists for that viewer.
  - It changes the target member to `admin` during an admin's DELETE. The DELETE gets 403, and the membership remains with role `admin`.
- **Lock order.**
  - Under `CaptureQueriesContext`, an owner's membership PATCH runs, and the test computes `stmts = tests.sql.block_statements(ctx)`.
  - `stmts[0].startswith('UPDATE "tenancy_organization"')`.
  - `stmts` contains at least one `SELECT` from `tenancy_membership`, and every such statement has an index greater than 0.
  - A unit test feeds the helper a stub whose `captured_queries` hold a `SELECT`, `SAVEPOINT "s1"`, an `UPDATE`, a `SELECT`, `RELEASE SAVEPOINT "s1"` and a trailing `SELECT`. It gets back only the inner `UPDATE` and `SELECT`.
- **Lock conflict.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`, an owner's POST for an existing non-member, PATCH `{"role": "viewer"}` for a member and DELETE for that member each get 409 `{"detail": "The organization is being changed by another request. Try again."}`, not 500. The membership list and the AuditLog count are unchanged.
- **Concurrency** (`tests/tenancy/test_memberships_concurrency.py`, each through `run_scenario`):
  - `tenancy.owners_demote_themselves`: responses 200 and 400 with the last-owner body.
  - `tenancy.owners_remove_each_other`: responses 204 and 404 `{"detail": "Not found."}`, and neither is 400.
  - `tenancy.owners_demote_each_other`: responses 200 and 403 `{"detail": "You do not have permission to perform this action."}`.
  - `tenancy.identical_role_change_twice`: two owner threads PATCH a viewer to `member`. Both get 200 with role `member`, and exactly one `membership.updated` row is written, from `viewer` to `member`.
  - In every scenario neither response is 500. In the three owner scenarios exactly one owner remains, and exactly one new row of the action involved exists.

**Exercise.** Run `uv run pytest -q tests/tenancy/test_memberships.py tests/tenancy/test_memberships_concurrency.py`. Then, with an owner token, send `POST /api/orgs/<slug>/memberships/` with `{"username": "<existing>", "role": "member"}` and list the memberships.

Interfaces:
- Produces: `tenancy.services.create_membership(*, organization, actor, username: str, role: str) -> Membership`
- Produces: `tenancy.services.update_membership(*, membership, actor, data: dict) -> Membership`
- Produces: `tenancy.services.delete_membership(*, membership, actor) -> None`
- Produces: `tenancy.serializers.MembershipSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "username", "role")`, where `username = serializers.CharField(source="user.username", read_only=True)`
- Produces: `GET|POST /api/orgs/<slug:org_slug>/memberships/` and `GET|PATCH|DELETE /api/orgs/<slug:org_slug>/memberships/<pk>/` → `tenancy.views.MembershipViewSet` (router basename `memberships`)
- Produces: `tenancy.viewsets.TenantViewSetMixin.get_object(self) -> Model` (any `Http404` becomes `NotFound()`, body `{"detail": "Not found."}`)
- Produces: `tests.sql.block_statements(ctx: CaptureQueriesContext) -> list[str]` (returns the SQL of the statements after the first `SAVEPOINT` or `BEGIN` in `ctx.captured_queries`, up to that savepoint's matching `RELEASE SAVEPOINT` or, after a `BEGIN`, to the end, with every `SAVEPOINT`, `RELEASE SAVEPOINT` and `BEGIN` line inside the slice removed)
- Consumes: Block 1: `tenancy.models.Membership(user: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="memberships"), organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="memberships"), role: CharField(max_length=10, choices=Role.choices))` with `UniqueConstraint(fields=["user", "organization"], name="membership_unique_user_org")`
- Consumes: Block 1: `tenancy.roles.Role(models.TextChoices)` with `OWNER = "owner"`, `ADMIN = "admin"`, `MEMBER = "member"`, `VIEWER = "viewer"`
- Consumes: Block 1: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int` (runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})`)
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager; re-raises a locked-database `OperationalError` as `Conflict(detail)`)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership` (raises `NotFound()` or `PermissionDenied()`)
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.exceptions.BadRequest(rest_framework.exceptions.APIException)` with `status_code = 400`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` with `partial_update(self, request, *args, **kwargs) -> Response` (calls `self.get_object()`, validates `self.get_serializer(instance, data=request.data, partial=True)`, then inside `api_lock_conflict(self.lock_conflict_detail)` calls `self.perform_patch(instance, serializer.validated_data)` and returns 200 with `self.get_read_serializer(result).data`), subclass hook `perform_patch(self, instance, data: dict) -> Model`, class attribute `lock_conflict_detail: str`, class attribute `read_serializer_class: type[Serializer] | None = None`, method `get_read_serializer(self, instance) -> Serializer` (returns `read_serializer_class(instance, context=self.get_serializer_context())`, or `self.get_serializer(instance)` when `read_serializer_class` is `None`)
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 1: `tests.factories.make_user(username: str | None = None, password: str = "pw", **kw) -> User`
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: memberships (every requirement and scenario except "The organization keeps at least one owner" › Organization without an owner, which is Block 1, and the admin-made changes of "Membership changes write audit rows", which are Block 8); api-platform-settings ("Page-number pagination at 50 per page", the setting; "SQLite stays the database" › Write lock is taken before the re-read); tenant-access ("Tenant querysets are filtered by the organization" › Unknown id in the caller's own organization, the memberships case; "Role ranks and per-action minimum role" › PUT is not offered on this component's viewsets, the membership case); audit-log ("record_event helper", the delete-event rule)

## 4. Audit log read endpoint for admins and owners

`GET /api/orgs/<slug>/audit-log/` and `/audit-log/<id>/` show the organization's audit rows newest first, to admins and owners only. The rows written by Blocks 2 and 3 become readable, filterable by `object_type` and `object_id` on the stored values.

- `AuditLogViewSet(ListModelMixin, RetrieveModelMixin, TenantGenericViewSet)` has `min_roles = {"list": "admin", "retrieve": "admin"}`. It offers no unsafe action, so `write_min_role()` is `"admin"`.
- Its queryset is `AuditLog.objects.filter(organization=self.organization).select_related("actor").order_by("-created_at", "-id")`.
- `AuditLogFilter` has `object_type = CharFilter()` and `object_id = CharFilter(method="filter_object_id")`. Both are exact matches on the stored columns and never look up the record named. `filter_object_id` returns `queryset.none()` when the value is not a non-negative integer (`re.fullmatch(r"[0-9]+", value)` fails) or is above `2**63 - 1`, the largest value SQLite stores. Otherwise it filters `object_id=int(value)`. A value that matches nothing therefore gets 200 with an empty page, never 400 and never 500.
- It is registered with `tenant_router.register("audit-log", AuditLogViewSet, basename="audit-log")`.

**Acceptance criteria** (`tests/audit/test_audit_log_api.py`):

- **Order and access:**
  - After three membership changes made in order, an admin's list returns 200 with the third change first and the first change last.
  - Each result has `id`, `actor` (a username or `null`), `action`, `object_type`, `object_id`, `from_state`, `to_state`, `data` and `created_at`.
  - A member and a viewer each get 403 `{"detail": "You do not have permission to perform this action."}`.
  - When `beta` has rows, an `acme` owner's list contains none of them.
  - A non-member of `acme`, and a member of `acme` asking for `no-such-org`, each get 404 `{"detail": "Not found."}`.
  - `django.urls.resolve("/api/orgs/acme/audit-log/")` gives `kwargs["org_slug"] == "acme"`.
  - The list body has `count`, `next`, `previous` and `results`.
- **Filters:**
  - With two memberships that each have rows, `?object_type=membership&object_id=<first id>` returns only the first one's rows, and `count` equals its row count.
  - After an admin adds a viewer and deletes that membership, `?object_type=membership&object_id=<deleted id>` gets 200 with `count` 2: `membership.deleted` first and `membership.created` second.
  - An `acme`-only owner gets 200 with `count` 0, null `next` and `previous`, and empty `results` for each of these:
    - `?object_type=membership&object_id=<id of a beta membership that has rows>`;
    - `?object_type=membership&object_id=<an id no acme row names>`;
    - `?object_type=customer&object_id=<an id no acme row names>`;
    - `?object_id=abc` and `?object_type=membership&object_id=abc`;
    - `?object_id=-1` and `?object_id=99999999999999999999`.
- **Delete snapshot.** The test captures the `GET /memberships/<id>/` output for a viewer. An admin then deletes that membership, and the test filters the audit log by the deleted id. The `membership.deleted` row has `object_id` equal to the deleted id, and its `data` equals the captured output, including `id`.
- **Read-only:**
  - An owner's `POST /audit-log/`, `PATCH /audit-log/<id>/` and `DELETE /audit-log/<id>/` each get 405 `{"detail": "Method \"<METHOD>\" not allowed."}` with the method filled in.
  - An admin's DELETE gets 405 `{"detail": "Method \"DELETE\" not allowed."}`.
  - A member's DELETE and a member's POST each get 403 `{"detail": "You do not have permission to perform this action."}`.
  - The AuditLog rows are unchanged afterwards.

**Exercise.** Run `uv run pytest -q tests/audit/test_audit_log_api.py`. Then, with an admin token, send `GET /api/orgs/<slug>/audit-log/?object_type=membership`.

Interfaces:
- Produces: `GET /api/orgs/<slug:org_slug>/audit-log/` and `GET /api/orgs/<slug:org_slug>/audit-log/<pk>/` → `audit.views.AuditLogViewSet` (router basename `audit-log`)
- Produces: `audit.serializers.AuditLogSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "actor", "action", "object_type", "object_id", "from_state", "to_state", "data", "created_at")`, where `actor = serializers.SlugRelatedField(slug_field="username", read_only=True)`
- Produces: `audit.filters.AuditLogFilter(django_filters.FilterSet)` with `object_type = CharFilter()`, `object_id = CharFilter(method="filter_object_id")` (a non-numeric, negative or out-of-range value gives `queryset.none()`)
- Consumes: Block 2: `audit.models.AuditLog(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="audit_rows"), actor: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, null=True, related_name="+"), action: CharField(max_length=64), object_type: CharField(max_length=64), object_id: PositiveBigIntegerField(), from_state: CharField(max_length=64, null=True), to_state: CharField(max_length=64, null=True), data: JSONField(), created_at: DateTimeField(auto_now_add=True))` with `Meta.ordering = ("-created_at", "-id")` and `Index(fields=["organization", "object_type", "object_id"], name="auditlog_org_object_idx")`
- Consumes: Block 1: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 3: `GET|POST /api/orgs/<slug:org_slug>/memberships/` and `GET|PATCH|DELETE /api/orgs/<slug:org_slug>/memberships/<pk>/` → `tenancy.views.MembershipViewSet` (router basename `memberships`)
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: audit-log ("Admins and owners read the audit log"; "Audit log filters by object type and id"; "Audit log is read-only through the API"; "record_event helper" › Delete row keeps the deleted id and the state before the delete); tenant-access ("Tenant querysets are filtered by the organization" › Audit log filter value naming another organization's record or no audit row; "Role ranks and per-action minimum role" › Method not offered, caller below the write minimum, the audit-log POST case)

## 5. Customers: create, edit, archive and filtered lists

This block adds the `customers` app, inserted in `INSTALLED_APPS` between `"tenancy"` and `"audit"`, with migration `customers/0001_initial`. At `/api/orgs/<slug>/customers/`:

- members and above create, PATCH and archive customers;
- emails are unique per organization, ignoring case, enforced by a check on the fresh read and by a database constraint;
- archived customers are hidden from lists by default;
- each archive writes one `customer.archived` row.

**Model.** `Customer(organization FK PROTECT related_name="customers", name CharField(max_length=200), email EmailField(max_length=254), archived_at DateTimeField(null=True, blank=True))`, with `UniqueConstraint(Lower("email"), "organization", name="customer_email_ci_per_org")`. DRF builds no validator for this expression constraint, so the service owns the check and the `IntegrityError` mapping.

**Viewset.** `CustomerViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)`:

- `min_roles = {"create": "member", "partial_update": "member", "archive": "member"}`;
- `archive` is `@action(detail=True, methods=["post"], url_path="archive")`;
- registered with basename `customers`.

`get_queryset()` returns `Customer.objects.filter(organization=self.organization).order_by("id")`. For `list` only, it also filters `archived_at__isnull=True`, unless `include_archived=true` is given or an `archived` parameter is present.

`CustomerFilter` has:

- `email = CharFilter(lookup_expr="iexact")`;
- `archived = BooleanFilter(method="filter_archived")`, which filters `archived_at__isnull=not value`.

**Services.**

- **Create and update.** `create_customer` and `update_customer` call the hook with point `"customers.create_customer"` or `"customers.update_customer"`. They then run `lock_row(Organization, ...)` and `recheck_caller(min_role="member")`, and `update_customer` re-reads the customer.
- **Email clash.** Both call `email_taken(organization_id=..., email=..., exclude_pk=...)`, which runs `filter(organization_id=..., email__iexact=email).exclude(pk=exclude_pk).exists()`. They save inside a nested `atomic()` and map an `IntegrityError` to the same 400, `ValidationError({"email": ["A customer with this email already exists in this organization."]})`.
- **Archive.** `archive_customer` calls the hook with point `"customers.archive_customer"`, then `lock_row(Customer, pk)`, `recheck_caller(min_role="member")` and a re-read of the customer.
  - An archived customer raises `BadRequest("Customer is already archived.")`.
  - Otherwise it sets `archived_at = timezone.now()`, saves with `update_fields=["archived_at"]`, and calls `record_event(org, actor, "customer.archived", customer, "active", "archived", CustomerSerializer(customer).data)`.
- **409 details.** Create and PATCH use `"The organization is being changed by another request. Try again."`. Archive uses `"The customer is being changed by another request. Try again."`.

The serializer has `fields = ("id", "name", "email", "archived_at")` and `read_only_fields = ("id", "archived_at")`. `organization` is set by the service from `self.organization`.

**Acceptance criteria** (`tests/customers/test_customers.py`, `tests/customers/test_customers_concurrency.py`):

- **Create and edit:**
  - A member's `{"name": "Acme Buyer", "email": "buyer@example.com"}` gets 201 with `archived_at` null.
  - `PATCH {"name": "New Name"}` gets 200 with that name.
  - `"not-an-email"` gets 400 `{"email": ["Enter a valid email address."]}`.
  - `{}` gets 400 `{"name": ["This field is required."], "email": ["This field is required."]}`.
  - `{"name": "X", "email": ""}` gets 400 `{"email": ["This field may not be blank."]}`, and `{"name": "", "email": "x@example.com"}` gets 400 `{"name": ["This field may not be blank."]}`.
  - `PATCH {"email": ""}` gets 400 `{"email": ["This field may not be blank."]}`, and the email is unchanged.
  - `{"name": "C", "email": "c@example.com", "organization": <beta id>}` gets 201, and the customer belongs to `acme`.
- **Methods not offered:**
  - DELETE from an owner or a member, and PUT with all fields from a member, get 405 `{"detail": "Method \"<METHOD>\" not allowed."}`.
  - A viewer's DELETE or PUT gets 403.
  - The customer still exists and is unchanged.
- **Uniqueness:**
  - `Buyer@Example.COM` posted beside an existing `buyer@example.com` gets 400 `{"email": ["A customer with this email already exists in this organization."]}`, and one customer with that email remains.
  - A PATCH of a second customer to `BUYER@example.com` gets the same 400, and its email is unchanged.
  - The same email posted in `beta` gets 201.
  - An ORM save of `BUYER@EXAMPLE.COM` in `acme` raises `IntegrityError`.
  - With `customers.services.email_taken` patched to return `False`, a POST of `Buyer@Example.com` still gets the clash 400, not 500, and one customer remains.
- **Archive:**
  - A member's archive gets 200 with a non-null `archived_at`.
  - A second archive gets 400 `{"detail": "Customer is already archived."}`, and `archived_at` is unchanged.
  - A viewer's archive gets 403, and `archived_at` stays null.
  - `PATCH {"archived_at": "2026-01-01T00:00:00Z"}` on an active customer gets 200 with `archived_at` null.
  - The archive writes exactly one row: `customer.archived`, the member as actor, `object_type` `"customer"`, `object_id` the customer's id, from `active` to `archived`.
  - After an archive the test captures `GET /customers/<id>/`. A later rename leaves the row's `data` equal to the capture, still holding the old `name`.
  - Creating and renaming a customer write no audit row.
- **Lists** (`tests.clock.freeze` gives stable timestamps):
  - With one active and one archived customer, a viewer's default list has `count` 1 and returns the active customer.
  - `?include_archived=true` gives `count` 2.
  - `?archived=true` gives `count` 1, the archived customer.
  - `?email=BUYER@EXAMPLE.COM` gives `count` 1, matching `buyer@example.com`.
  - `GET /customers/<archived id>/` gets 200 with a non-null `archived_at`.
- **Pagination:**
  - With 51 customers, the list has `count` 51, 50 results, a non-null `next` and a null `previous`.
  - `?page=2` gives 1 result, a null `next` and a non-null `previous`.
  - `?page=3` gets 404 `{"detail": "Invalid page."}`.
  - With 1 customer, `?page=99` gets 404 `{"detail": "Invalid page."}`.
- **Tenant access:**
  - A member of both `acme` and `beta`, when each has one customer, lists `acme` and gets `count` 1 with only the `acme` customer.
  - `/api/orgs/acme/customers/<id>/` with a `beta` customer's id gets 404 `{"detail": "Not found."}`, and an unknown id gets the byte-identical body.
  - Anonymous `GET /api/orgs/<slug>/customers/` gets 401 `{"detail": "Authentication credentials were not provided."}`.
  - A non-member's GET of `/api/orgs/acme/customers/`, and a non-member's valid POST, each get 404 `{"detail": "Not found."}`, and no customer is created.
  - A member of `acme` listing `/api/orgs/no-such-org/customers/` gets a byte-identical 404.
  - A viewer's valid POST gets 403 `{"detail": "You do not have permission to perform this action."}`, and nothing is created.
  - A viewer's `GET /customers/` gets 200.
  - `django.urls.resolve("/api/orgs/acme/customers/")` gives `kwargs["org_slug"] == "acme"`.
  - `make_customer()`, called with no arguments, returns a saved instance.
- **Fresh-read rechecks:**
  - A hook lowers the member to `viewer` before a create, a PATCH or an archive. Each gets 403 `{"detail": "You do not have permission to perform this action."}`.
  - A hook deletes the member's membership before a create. The create gets 404 `{"detail": "Not found."}`.
  - The customer count, the customer's fields and the AuditLog count are unchanged.
- **Lock conflicts.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`:
  - a create and `PATCH {"name": "New Name"}` each get 409 `{"detail": "The organization is being changed by another request. Try again."}`;
  - an archive gets 409 `{"detail": "The customer is being changed by another request. Try again."}`;
  - none of them is 500, and nothing changes.
- **Concurrency.** `run_scenario("customers.archive_twice", tmp_path)` gives responses 200 and 400 `{"detail": "Customer is already archived."}`, no 500, and exactly one `customer.archived` row for the customer.
- **Model protection.** `organization.delete()` on an organization with a customer raises `ProtectedError`. The organization and the customer remain.

**Exercise.** Run `uv run pytest -q tests/customers`. Then, with a member token, POST a customer, POST to `/customers/<id>/archive/`, and list customers with and without `?include_archived=true`.

Interfaces:
- Produces: `customers.models.Customer(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="customers"), name: CharField(max_length=200), email: EmailField(max_length=254), archived_at: DateTimeField(null=True, blank=True))` with `UniqueConstraint(Lower("email"), "organization", name="customer_email_ci_per_org")`
- Produces: `customers.services.create_customer(*, organization, actor, data: dict) -> Customer`
- Produces: `customers.services.update_customer(*, customer, actor, data: dict) -> Customer`
- Produces: `customers.services.archive_customer(*, customer, actor) -> Customer`
- Produces: `customers.services.email_taken(*, organization_id: int, email: str, exclude_pk: int | None) -> bool`
- Produces: `customers.serializers.CustomerSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "name", "email", "archived_at")`, `Meta.read_only_fields = ("id", "archived_at")`
- Produces: `GET|POST /api/orgs/<slug:org_slug>/customers/`, `GET|PATCH /api/orgs/<slug:org_slug>/customers/<pk>/`, `POST /api/orgs/<slug:org_slug>/customers/<pk>/archive/` → `customers.views.CustomerViewSet` (router basename `customers`)
- Produces: `customers.filters.CustomerFilter(django_filters.FilterSet)` with `email = CharFilter(lookup_expr="iexact")`, `archived = BooleanFilter(method="filter_archived")`
- Produces: `tests.factories.make_customer(organization: Organization | None = None, **kw) -> Customer`
- Produces: `tests.clock.freeze(monkeypatch, at: datetime) -> None` (patches `django.utils.timezone.now`)
- Consumes: Block 1: `tenancy.models.Organization(name: CharField(max_length=200), slug: SlugField(max_length=220, unique=True), payment_terms_days: PositiveIntegerField(default=30), created_at: DateTimeField(auto_now_add=True))` with `CheckConstraint(condition=Q(payment_terms_days__gte=0), name="organization_payment_terms_days_gte_0")`
- Consumes: Block 1: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int` (runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})`)
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager; re-raises a locked-database `OperationalError` as `Conflict(detail)`)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership` (raises `NotFound()` or `PermissionDenied()`)
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.exceptions.BadRequest(rest_framework.exceptions.APIException)` with `status_code = 400`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` with `partial_update(self, request, *args, **kwargs) -> Response` (calls `self.get_object()`, validates `self.get_serializer(instance, data=request.data, partial=True)`, then inside `api_lock_conflict(self.lock_conflict_detail)` calls `self.perform_patch(instance, serializer.validated_data)` and returns 200 with `self.get_read_serializer(result).data`), subclass hook `perform_patch(self, instance, data: dict) -> Model`, class attribute `lock_conflict_detail: str`, class attribute `read_serializer_class: type[Serializer] | None = None`, method `get_read_serializer(self, instance) -> Serializer` (returns `read_serializer_class(instance, context=self.get_serializer_context())`, or `self.get_serializer(instance)` when `read_serializer_class` is `None`)
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 3: `tenancy.viewsets.TenantViewSetMixin.get_object(self) -> Model` (any `Http404` becomes `NotFound()`, body `{"detail": "Not found."}`)
- Consumes: Block 1: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: customers (every requirement and scenario); api-platform-settings ("Page-number pagination at 50 per page" › First page holds 50 items, Second page holds the rest and Page past the end; "Default permission stays IsAuthenticated" › Anonymous call to a tenant endpoint; "SQLite stays the database" › Caller's role is re-checked on the fresh read for every write of this component, the customer cases, and Caller removed before a write of this component); tenant-access ("Organization resolved from the slug for every tenant request" › Member's request is resolved; "Non-members and unknown slugs get the same 404" › Non-member write is also 404; "Tenant querysets are filtered by the organization" › Object of another organization through a member's own slug, Unknown id in the caller's own organization (customers), Page past the end is not rewritten and List never mixes organizations; "Role ranks and per-action minimum role" › Role below the minimum, Method not offered (customer cases) and PUT is not offered (customer cases); "Server-set fields are read-only" › Organization in a customer body is ignored); audit-log ("record_event helper" › Row keeps its snapshot; "Other audited changes of this component" › Archive writes one row); operator-admin ("Every model of this component is registered in Django admin, unscoped" › Referenced records cannot be deleted, the organization-with-customer case)

## 6. Products: admin-managed catalogue entries with activation audit

This block adds the `catalog` app, inserted in `INSTALLED_APPS` between `"customers"` and `"audit"`, with migration `catalog/0001_initial` for `Product`. At `/api/orgs/<slug>/products/`, admins and owners create and PATCH products (`name`, `active`) and every member reads them. A PATCH that flips `active` writes `product.deactivated` or `product.activated`.

**Model.** `Product(organization FK PROTECT related_name="products", name CharField(max_length=200), active BooleanField(default=True))`.

**Viewset.** `ProductViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)`:

- `min_roles = {"create": "admin", "partial_update": "admin"}`;
- queryset `Product.objects.filter(organization=self.organization).order_by("id")`;
- `lock_conflict_detail = "The product is being changed by another request. Try again."`;
- basename `products`.

**Services.**

- **Create.** `create_product` calls the hook with point `"catalog.create_product"`, then `lock_row(Organization, ...)` and `recheck_caller(min_role="admin")`. It writes no audit row. The view's create wraps the call in `api_lock_conflict("The organization is being changed by another request. Try again.")`.
- **PATCH.** `update_product` calls the hook with point `"catalog.update_product"`, then `lock_row(Product, pk)`, `recheck_caller(min_role="admin")` and a re-read of the product.
  - When `active` differs from the fresh read, it records one row with `ProductSerializer(product).data`: `product.deactivated` (from `active` to `inactive`) or `product.activated` (from `inactive` to `active`).
  - A change to `name` alone writes no row.
  - Deactivating a product does not touch its prices.

**Acceptance criteria** (`tests/catalog/test_products.py`, `tests/catalog/test_products_concurrency.py`, `tests/test_settings.py`):

- **Create and deactivate:**
  - An admin's `{"name": "Hosting"}` gets 201 with `active` true.
  - `PATCH {"active": false}` gets 200 with `active` false.
  - A member's POST gets 403 `{"detail": "You do not have permission to perform this action."}`, and no product is created.
- **Methods not offered:**
  - DELETE: an admin gets 405 `{"detail": "Method \"DELETE\" not allowed."}`, and a member gets 403 `{"detail": "You do not have permission to perform this action."}`.
  - PUT with all fields: an admin gets 405 `{"detail": "Method \"PUT\" not allowed."}`, and a member gets 403.
  - The product still exists and is unchanged.
- **Audit:**
  - Deactivating an active product writes exactly one `product.deactivated` row from `active` to `inactive`.
  - Reactivating it writes exactly one `product.activated` row from `inactive` to `active`.
  - Creating a product and renaming it write no row.
- **Tenant access:**
  - `GET /products/<id>/` with an unknown id gets 404 `{"detail": "Not found."}`.
  - A non-member of `acme` listing `/api/orgs/acme/products/`, and a member listing `/api/orgs/no-such-org/products/`, each get 404 `{"detail": "Not found."}`.
  - `django.urls.resolve("/api/orgs/acme/products/")` gives `kwargs["org_slug"] == "acme"`.
  - A viewer's `GET /products/` gets 200 with the keys `count`, `next`, `previous` and `results`.
  - A viewer's valid POST gets 403, and no product is created.
  - `make_product()`, called with no arguments, returns a saved instance.
- **Fresh-read recheck.** A hook lowers the admin to `member` before a create, or before `PATCH {"active": false}`. Each gets 403, and the product rows and the AuditLog count are unchanged.
- **Lock conflicts.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`:
  - a create gets 409 `{"detail": "The organization is being changed by another request. Try again."}`;
  - `PATCH {"active": false}` gets 409 `{"detail": "The product is being changed by another request. Try again."}`;
  - neither is 500, and the product count, `active` and the AuditLog count are unchanged.
- **Concurrency.** `run_scenario("catalog.product_deactivate_twice", tmp_path)` gives two 200s with `active` false, no 500, and exactly one `product.deactivated` row for the product.
- **Installed apps.** `settings.INSTALLED_APPS` holds `rest_framework.authtoken`, `tenancy`, `customers`, `catalog` and `audit`, in that order, after `django_filters`. It still holds `django.contrib.admin`, `django.contrib.auth`, `django.contrib.contenttypes`, `django.contrib.sessions`, `django.contrib.messages`, `django.contrib.staticfiles`, `rest_framework` and `django_filters`.

**Exercise.** Run `uv run pytest -q tests/catalog/test_products.py tests/catalog/test_products_concurrency.py tests/test_settings.py`. Then, with an admin token, POST a product and PATCH it with `{"active": false}`.

Interfaces:
- Produces: `catalog.models.Product(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="products"), name: CharField(max_length=200), active: BooleanField(default=True))`
- Produces: `catalog.services.create_product(*, organization, actor, data: dict) -> Product`
- Produces: `catalog.services.update_product(*, product, actor, data: dict) -> Product`
- Produces: `catalog.serializers.ProductSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "name", "active")`, `Meta.read_only_fields = ("id",)`
- Produces: `GET|POST /api/orgs/<slug:org_slug>/products/`, `GET|PATCH /api/orgs/<slug:org_slug>/products/<pk>/` → `catalog.views.ProductViewSet` (router basename `products`)
- Produces: `tests.factories.make_product(organization: Organization | None = None, **kw) -> Product`
- Consumes: Block 1: `tenancy.models.Organization(name: CharField(max_length=200), slug: SlugField(max_length=220, unique=True), payment_terms_days: PositiveIntegerField(default=30), created_at: DateTimeField(auto_now_add=True))` with `CheckConstraint(condition=Q(payment_terms_days__gte=0), name="organization_payment_terms_days_gte_0")`
- Consumes: Block 1: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int` (runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})`)
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager; re-raises a locked-database `OperationalError` as `Conflict(detail)`)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership` (raises `NotFound()` or `PermissionDenied()`)
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` with `partial_update(self, request, *args, **kwargs) -> Response` (calls `self.get_object()`, validates `self.get_serializer(instance, data=request.data, partial=True)`, then inside `api_lock_conflict(self.lock_conflict_detail)` calls `self.perform_patch(instance, serializer.validated_data)` and returns 200 with `self.get_read_serializer(result).data`), subclass hook `perform_patch(self, instance, data: dict) -> Model`, class attribute `lock_conflict_detail: str`, class attribute `read_serializer_class: type[Serializer] | None = None`, method `get_read_serializer(self, instance) -> Serializer` (returns `read_serializer_class(instance, context=self.get_serializer_context())`, or `self.get_serializer(instance)` when `read_serializer_class` is `None`)
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 3: `tenancy.viewsets.TenantViewSetMixin.get_object(self) -> Model` (any `Http404` becomes `NotFound()`, body `{"detail": "Not found."}`)
- Consumes: Block 1: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: catalog ("Products are managed by admins and owners", every scenario); api-platform-settings ("Installed apps for the tenant foundation" › New apps are installed; "SQLite stays the database" › Caller's role is re-checked on the fresh read for every write of this component, the product create and PATCH cases); tenant-access ("Tenant querysets are filtered by the organization" › Unknown id in the caller's own organization, the products case; "Role ranks and per-action minimum role" › Method not offered, caller meets the write minimum (product case), and PUT is not offered on this component's viewsets (product cases)); audit-log ("Other audited changes of this component", the product rows)

## 7. Prices: validated creation, immutability after creation, and the price rows of the tenant-access sweep

At `/api/orgs/<slug>/prices/`, admins and owners create prices and every member reads them. The fields are `product`, `currency`, `unit_amount`, `type`, `interval`, `interval_count` and `active`. After creation a price accepts only `PATCH {"active": false}`; any other change gets one fixed 400.

This block adds three shared pieces every later tenant serializer uses: `TenantPrimaryKeyRelatedField`, `catalog.validation` and `CurrencyField`. It also adds migration `catalog/0002_price`.

**Model.** `Price` has these fields, and `Price.interval` carries `# noqa: DJ001`:

| Field | Definition |
|---|---|
| `organization` | FK PROTECT, `related_name="prices"`, set from `product.organization` |
| `product` | FK PROTECT, `related_name="prices"` |
| `currency` | `CharField(max_length=3)` |
| `unit_amount` | `PositiveIntegerField()` |
| `type` | `CharField(max_length=10, choices=[("one_off", "One-off"), ("recurring", "Recurring")])` |
| `interval` | `CharField(max_length=5, choices=[("month", "Month"), ("year", "Year")], null=True, blank=True)` |
| `interval_count` | `PositiveSmallIntegerField(null=True, blank=True)` |
| `active` | `BooleanField(default=True)` |

It also has `CheckConstraint(condition=(Q(type="one_off", interval__isnull=True, interval_count__isnull=True) | Q(type="recurring", interval__isnull=False, interval_count__gte=1)), name="price_interval_matches_type")`.

**Create serializer.**

- `product = TenantPrimaryKeyRelatedField(queryset=Product.objects.all())`
- `currency = CurrencyField()`
- `unit_amount = IntegerField(min_value=0)`
- `type = ChoiceField(choices=[("one_off", "One-off"), ("recurring", "Recurring")])`
- `interval = ChoiceField(choices=[("month", "Month"), ("year", "Year")], allow_null=True, required=False)`
- `interval_count = IntegerField(min_value=1, allow_null=True, required=False)`
- `validate()` calls `validate_price_fields` and re-raises a Django `ValidationError` as `serializers.ValidationError(exc.message_dict)`.

**Services.**

- **Create.** `create_price` calls the hook with point `"catalog.create_price"`, then `lock_row(Organization, ...)` and `recheck_caller(min_role="admin")`.
  - It re-reads the product within the organization. A product deleted in between gets `ValidationError({"product": [f'Invalid pk "{id}" - object does not exist.']})`.
  - It writes no audit row.
  - The view wraps it in `api_lock_conflict("The organization is being changed by another request. Try again.")`.
- **PATCH.** `PriceViewSet.partial_update` is overridden. It calls `get_object()`, then calls `update_price(price=..., actor=..., raw_data=request.data)` inside `api_lock_conflict("The price is being changed by another request. Try again.")`. `update_price`:
  1. Calls the hook with point `"catalog.update_price"`, then `lock_row(Price, pk)` and `recheck_caller(min_role="admin")`, and re-reads the price.
  2. Parses `active` with DRF `BooleanField`.
  3. Compares every other field sent, among `product`, `currency`, `unit_amount`, `type`, `interval` and `interval_count`, with the fresh read:
     - `currency` after `normalize_currency`;
     - `unit_amount` after `int()`;
     - `product` as `int` against `price.product_id`, with no lookup.

     A value that fails to parse counts as a change. Keys outside these, such as `id`, are ignored.
  4. Raises `BadRequest("A price cannot be changed after creation; only active can be set to false.")` if any compared field differs, or if `active` is `true`.
  5. Otherwise, when `active` goes from `true` to `false`, saves with `update_fields=["active"]` and records `price.deactivated`, from `active` to `inactive`, with `PriceSerializer(price).data`.

**Acceptance criteria** (`tests/catalog/test_prices.py`, `tests/catalog/test_prices_concurrency.py`, `tests/test_tenant_access.py`):

- **Create:**
  - `{"product": <id>, "currency": "usd", "unit_amount": 1999, "type": "one_off"}` gets 201 with `currency` `"USD"`, `unit_amount` 1999, `interval` null, `interval_count` null and `active` true.
  - `{"product": <id>, "currency": "EUR", "unit_amount": 500, "type": "recurring", "interval": "month", "interval_count": 1}` gets 201 with those values.
  - Currency `"US1"` or `"USDX"` gets 400 `{"currency": ["Currency must be a 3-letter code."]}`.
  - `unit_amount` `"10.5"` gets 400 `{"unit_amount": ["A valid integer is required."]}`.
  - `unit_amount` -1 gets 400 `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`.
  - A recurring price with `interval_count` 1 and no `interval` gets 400 `{"interval": ["Required for recurring prices."]}`.
  - A recurring price with `interval` `"month"` and `interval_count` 0 gets 400 `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`.
  - A one-off price with `interval` `"month"` gets 400 `{"interval": ["Must be empty for one-off prices."]}`.
  - A user who is an admin of both `acme` and `beta` posting a `beta` product id to `acme` gets 400 `{"product": ["Invalid pk \"<id>\" - object does not exist."]}`, and no price is created.
  - A member's valid POST gets 403 `{"detail": "You do not have permission to perform this action."}`.
- **PATCH:**
  - `{"active": false}` gets 200 with `active` false.
  - Each of the following gets 400 `{"detail": "A price cannot be changed after creation; only active can be set to false."}`, and every field of the price matches what the test read before:
    - `{"unit_amount": 2500}`, `{"unit_amount": -1}`, `{"currency": "US1"}` and `{"interval_count": 0}` on an active USD price;
    - `{"active": true}` on an inactive price;
    - `{"product": X}`, where X is another `acme` product, a `beta` product or an id no product has.
  - `{"currency": "usd", "unit_amount": 1999, "active": false}` on an active price stored as USD 1999 gets 200 with `currency` `"USD"`, `unit_amount` 1999 and `active` false.
  - An owner's `DELETE` gets 405 `{"detail": "Method \"DELETE\" not allowed."}`. An admin's `PUT` with all fields gets 405 `{"detail": "Method \"PUT\" not allowed."}`. A member's `DELETE` gets 403. The price still exists.
- **Audit:**
  - Deactivating writes exactly one `price.deactivated` row, from `active` to `inactive`.
  - An admin deactivating an active product and then an active price writes exactly one `product.deactivated` row and one `price.deactivated` row.
  - The following, together, leave the AuditLog count unchanged: a member creating and renaming a customer, an admin creating a product and a price, and an admin's refused `{"unit_amount": 2500}`.
  - Deactivating a product leaves its prices `active`.
- **Fresh-read recheck.** A hook lowers the admin to `member` before a price create, or before `PATCH {"active": false}`. Each gets 403, and the price count, the price's fields and the AuditLog count are unchanged.
- **Lock conflicts.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`:
  - a create gets 409 `{"detail": "The organization is being changed by another request. Try again."}`;
  - `PATCH {"active": false}` gets 409 `{"detail": "The price is being changed by another request. Try again."}`;
  - neither is 500, and the price count, `active` and the AuditLog count are unchanged.
- **Concurrency.** `run_scenario("catalog.price_deactivate_twice", tmp_path)` gives two 200s with `active` false, no 500, and exactly one `price.deactivated` row for the price.
- **Model protection.** `product.delete()` on a product with a price raises `ProtectedError`. The product and the price remain.
- **Tenant-access sweep, price rows** (`tests/test_tenant_access.py`):
  - `django.urls.resolve("/api/orgs/acme/prices/")` gives `kwargs["org_slug"] == "acme"`.
  - A non-member of `acme` gets 404 `{"detail": "Not found."}` on `/api/orgs/acme/prices/` and on `/api/orgs/acme/prices/<id of an acme price>/`. A member of `acme` gets the same body for `/api/orgs/no-such-org/prices/`.
  - `GET /prices/<id>/` with an unknown id gets 404 `{"detail": "Not found."}`.
  - A viewer gets 200 on `GET /prices/`, with the keys `count`, `next`, `previous` and `results`.
  - A viewer's valid POST to prices gets 403, and no price is created.
  - `make_price()`, called with no arguments, returns a saved one-off USD 1000 price.

**Exercise.** Run `uv run pytest -q tests/catalog tests/test_tenant_access.py`. Then, with an admin token:

1. POST a price with `"currency": "usd"`.
2. Try `PATCH {"unit_amount": 2500}`, which gets 400.
3. Send `PATCH {"active": false}`, which gets 200.

Interfaces:
- Produces: `catalog.models.Price(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="prices"), product: ForeignKey("catalog.Product", on_delete=PROTECT, related_name="prices"), currency: CharField(max_length=3), unit_amount: PositiveIntegerField(), type: CharField(max_length=10, choices=[("one_off", "One-off"), ("recurring", "Recurring")]), interval: CharField(max_length=5, choices=[("month", "Month"), ("year", "Year")], null=True, blank=True), interval_count: PositiveSmallIntegerField(null=True, blank=True), active: BooleanField(default=True))` with `CheckConstraint(name="price_interval_matches_type")`
- Produces: `tenancy.fields.TenantPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField)` used as `TenantPrimaryKeyRelatedField(queryset=Model.objects.all())`; `get_queryset()` returns `super().get_queryset().filter(organization=self.context["organization"])`
- Produces: `catalog.validation.normalize_currency(value: str) -> str` (raises `django.core.exceptions.ValidationError("Currency must be a 3-letter code.")` unless `re.fullmatch(r"[A-Za-z]{3}", value)`; returns `value.upper()`)
- Produces: `catalog.validation.validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None` (collects errors into one `django.core.exceptions.ValidationError(dict)`: for `recurring`, `interval` None → `{"interval": ["Required for recurring prices."]}` and `interval_count` None or < 1 → `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`; for `one_off`, a non-null `interval` → `{"interval": ["Must be empty for one-off prices."]}` and a non-null `interval_count` → `{"interval_count": ["Must be empty for one-off prices."]}`)
- Produces: `catalog.fields.CurrencyField(serializers.CharField)` whose `to_internal_value(data) -> str` calls `normalize_currency` and re-raises its error as `serializers.ValidationError(["Currency must be a 3-letter code."])`
- Produces: `catalog.services.create_price(*, organization, actor, data: dict) -> Price`
- Produces: `catalog.services.update_price(*, price, actor, raw_data: dict) -> Price`
- Produces: `catalog.serializers.PriceSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "product", "currency", "unit_amount", "type", "interval", "interval_count", "active")`
- Produces: `GET|POST /api/orgs/<slug:org_slug>/prices/`, `GET|PATCH /api/orgs/<slug:org_slug>/prices/<pk>/` → `catalog.views.PriceViewSet` (router basename `prices`)
- Produces: `tests.factories.make_price(product: Product | None = None, **kw) -> Price` (defaults: `currency="USD"`, `unit_amount=1000`, `type="one_off"`)
- Consumes: Block 6: `catalog.models.Product(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="products"), name: CharField(max_length=200), active: BooleanField(default=True))`
- Consumes: Block 6: `tests.factories.make_product(organization: Organization | None = None, **kw) -> Product`
- Consumes: Block 1: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int` (runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})`)
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager; re-raises a locked-database `OperationalError` as `Conflict(detail)`)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership` (raises `NotFound()` or `PermissionDenied()`)
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.exceptions.BadRequest(rest_framework.exceptions.APIException)` with `status_code = 400`
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 3: `tenancy.viewsets.TenantViewSetMixin.get_object(self) -> Model` (any `Http404` becomes `NotFound()`, body `{"detail": "Not found."}`)
- Consumes: Block 5: `tests.factories.make_customer(organization: Organization | None = None, **kw) -> Customer`
- Consumes: Block 1: `tests.factories.make_user(username: str | None = None, password: str = "pw", **kw) -> User`
- Consumes: Block 1: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: catalog ("Price creation and validation"; "A price can only be deactivated after creation"); tenant-access ("Tenant router under /api/orgs/<org_slug>/" › This component's routes resolve; "Non-members and unknown slugs get the same 404" › Cross-organization 404 on every viewset of this component, the prices case, with the other viewsets covered in Blocks 1–6; "Tenant querysets are filtered by the organization" › Related id of another organization in a body, plus the write-once `product` rule; "Viewer reads this component's tenant data" › Viewer reads and Viewer writes are refused, the price cases); api-platform-settings ("Page-number pagination at 50 per page" › Every list endpoint of this component is paginated, the prices list, with the other lists covered in Blocks 3–6; "SQLite stays the database" › Caller's role is re-checked on the fresh read for every write of this component, the price create and PATCH cases); audit-log ("Other audited changes of this component" › Deactivations write one row each, Unaudited and refused changes write nothing); migrations-and-checks ("Pytest configuration unchanged" › Factories are plain functions); operator-admin ("Every model of this component is registered in Django admin, unscoped" › Referenced records cannot be deleted, the product-with-price case)

## 8. Operator admin: unscoped registrations with price immutability and audited membership edits

Django admin registers all six models with no tenant scoping, for staff and superusers only. Prices stay immutable and cannot be deleted. The audit log is view-only. `organization` is fixed once a row is saved, and so is `user` on memberships. Membership adds, role changes and deletes made in admin, including through the Organization inline, each write one audit row with the staff user as actor.

**`tenancy/admin.py`:**

- `OrganizationAdmin`:
  - `get_fields(request, obj)` returns `("name", "slug")` on add and `("name", "slug", "payment_terms_days")` on change, so an add posting only name and slug stores 30.
  - `inlines = [MembershipInline]`.
  - `MembershipInline` is a `TabularInline` with formset prefix `memberships`. Its form disables `user` when `instance.pk` is set.
- `MembershipAdmin.get_readonly_fields` returns `("organization", "user")` on change.
- **Audit hooks** use `MembershipSerializer(...).data` with `actor=request.user`, and the record is made through `audit_services.record_event`. `save_model`, `delete_model` and `save_formset` run inside the `transaction.atomic` that Django's `changeform_view` and `delete_view` open for a POST. `delete_queryset` is called from the `delete_selected` changelist action, and `changelist_view` opens no transaction, so `delete_queryset` opens its own.
  - `MembershipAdmin.save_model` records `membership.created`, or `membership.updated` only when the role differs from the stored value.
  - `MembershipAdmin.delete_model` records `membership.deleted`, with `data` and `object_id` captured before the delete.
  - `MembershipAdmin.delete_queryset` opens `transaction.atomic()`. Inside it, for each membership in `queryset.select_related("user", "organization").order_by("id")`, it captures `MembershipSerializer(m).data`, `m.pk` and `m.role`. It then deletes the rows and calls `record_event(m.organization, request.user, "membership.deleted", m, <role>, None, <captured data>, object_id=<captured pk>)` once per row. If any `record_event` raises, every delete in the action rolls back.
  - `OrganizationAdmin.save_formset` handles new rows, changed rows and `formset.deleted_objects` the same way. Deleted rows have their data and pk captured before the delete.

**`customers/admin.py`:** `CustomerAdmin.get_readonly_fields` returns `("organization",)` on change.

**`catalog/admin.py`:**

- `ProductAdmin.get_readonly_fields` returns `("organization",)` on change.
- `PriceAdmin`:
  - On change, every field except `active` is read-only.
  - The change form's `clean()` refuses `active` going from `False` to `True` with the form error `"A price cannot be changed after creation; only active can be set to false."`.
  - `has_delete_permission` returns `False`, and `get_actions` drops `delete_selected`.
  - The add form's `clean()` calls `validate_price_fields` and `normalize_currency`, and adds their messages as form errors. A product whose `organization_id` differs from the chosen organization gets the form error `Invalid pk "<id>" - object does not exist.` on `product`.

**`audit/admin.py`:** `AuditLogAdmin` returns `False` from `has_add_permission`, `has_change_permission` and `has_delete_permission`, and drops `delete_selected`.

**Acceptance criteria** (`tests/test_admin.py`, with a superuser logged in through `client.force_login` unless the step says `/admin/login/`):

- **Registration and access:**
  - The changelists of Organization, Membership, Customer, Product, Price and AuditLog each get 200.
  - The Customer changelist lists customers of both `acme` and `beta`.
  - A user with `is_staff=False` posting valid credentials to `/admin/login/` is not logged in: the response is 200 with the form error. `GET /admin/` then gets 302 to a URL starting with `/admin/login/`.
- **Organizations:**
  - Posting the Organization add form with name "Acme", slug "acme" and an empty `memberships` management form creates `acme` with `payment_terms_days` 30.
  - An add that has one inline row for user U with role `owner` lets U, using U's token, get 200 from `GET /api/orgs/acme/` and from `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}`. The membership list shows U as `owner`.
  - Posting the delete confirmation for `acme`, which has customers and memberships, leaves the organization, its customers and its memberships in place.
- **Membership audit.** The test runs this sequence:
  1. Add `acme` with an inline `owner` row for U.
  2. Add V as `viewer` on the Membership add page.
  3. Change V to `member` on its change page.
  4. Save V's change page again with `member`.
  5. Delete V's membership in admin.

  Afterwards exactly these rows exist:
  - one `membership.created` row each for U and V, with the superuser as actor, from_state null and to_state the role;
  - one `membership.updated` row for V, from `viewer` to `member` (the second save wrote none);
  - one `membership.deleted` row with `object_id` V's former membership id, from `member` to null.
- **Membership audit through the inline and bulk delete:**
  - **Inline role change.** Posting the `acme` Organization change form with an existing inline row's role changed from `viewer` to `member` writes exactly one `membership.updated` row, from `viewer` to `member`, with the superuser as actor. Posting the same form again unchanged writes no row.
  - **Inline delete.** The test captures `MembershipSerializer(m).data` for an inline membership. Posting the Organization change form with that row's `DELETE` checked removes the membership and writes exactly one `membership.deleted` row. Its `object_id` is the former id, it goes from the role to null, and its `data` equals the captured output, including `id`.
  - **Bulk delete.** Posting `action=delete_selected`, `post=yes` and the two ids in `_selected_action` to the Membership changelist removes both memberships. It writes exactly two `membership.deleted` rows, one per former id, with the superuser as actor.
  - **Bulk delete rolls back.** With `audit.services.record_event` patched to raise, the same bulk-delete post, made through a `Client(raise_request_exception=False)` or under `pytest.raises`, leaves both memberships in place and the AuditLog count unchanged.
  - **Inline user is fixed.** Posting the Organization change form with a different `user` on an existing inline row leaves that membership with its original user.
- **Prices:**
  - Posting the change form of an active `acme` price with a different `unit_amount`, `currency`, `type`, `interval`, `interval_count`, `product` and `organization` leaves every field as the test read it before.
  - Posting it next with `active` off makes the price inactive, with its other fields unchanged.
  - Posting it next with `active` on shows the form error, and the price stays inactive.
  - Posting the delete confirmation for a price that nothing references gets 403. The price still exists, unchanged.
  - The Price add form shows a form error for a recurring `acme` price with no `interval`, and for an `acme` price whose `product` belongs to `beta`. The price count is unchanged.
- **Fixed organization.** Posting the change forms of an `acme` customer, an `acme` product and an `acme` membership with `organization` set to `beta`, and the membership's form also with a different `user`, leaves all three in `acme`. The membership keeps its original user.
- **Audit log in admin.** `GET` on the AuditLog add page gets 403, and posting the delete confirmation for one row gets 403. The AuditLog rows are unchanged, and that row's change page gets 200.
- **Gate.** `uv run pytest -q tests/test_smoke.py::test_system_check_passes` still passes with every registration in place.

**Exercise.** Run `uv run pytest -q tests/test_admin.py`, then the full gate on a fresh clone of the branch:

1. `uv run ruff check .`
2. `uv run python manage.py check`
3. `uv run pytest -q`
4. `DJANGO_DB_PATH=<tmpdir>/e.sqlite3 uv run python manage.py migrate`
5. `DJANGO_DB_PATH=<tmpdir>/e.sqlite3 uv run python manage.py makemigrations --check --dry-run`, which prints `No changes detected`

Each command must exit 0. In addition, `git diff main -- .github/workflows/ci.yml tests/test_smoke.py pyproject.toml config/views.py manage.py` must be empty, and `git diff main -- config/settings.py` must show changes only inside `INSTALLED_APPS` and `REST_FRAMEWORK`.

Interfaces:
- Produces: (none)
- Consumes: Block 1: `tenancy.models.Organization(name: CharField(max_length=200), slug: SlugField(max_length=220, unique=True), payment_terms_days: PositiveIntegerField(default=30), created_at: DateTimeField(auto_now_add=True))` with `CheckConstraint(condition=Q(payment_terms_days__gte=0), name="organization_payment_terms_days_gte_0")`
- Consumes: Block 1: `tenancy.models.Membership(user: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="memberships"), organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="memberships"), role: CharField(max_length=10, choices=Role.choices))` with `UniqueConstraint(fields=["user", "organization"], name="membership_unique_user_org")`
- Consumes: Block 2: `audit.models.AuditLog(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="audit_rows"), actor: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, null=True, related_name="+"), action: CharField(max_length=64), object_type: CharField(max_length=64), object_id: PositiveBigIntegerField(), from_state: CharField(max_length=64, null=True), to_state: CharField(max_length=64, null=True), data: JSONField(), created_at: DateTimeField(auto_now_add=True))` with `Meta.ordering = ("-created_at", "-id")` and `Index(fields=["organization", "object_type", "object_id"], name="auditlog_org_object_idx")`
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 3: `tenancy.serializers.MembershipSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "username", "role")`, where `username = serializers.CharField(source="user.username", read_only=True)`
- Consumes: Block 5: `customers.models.Customer(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="customers"), name: CharField(max_length=200), email: EmailField(max_length=254), archived_at: DateTimeField(null=True, blank=True))` with `UniqueConstraint(Lower("email"), "organization", name="customer_email_ci_per_org")`
- Consumes: Block 6: `catalog.models.Product(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="products"), name: CharField(max_length=200), active: BooleanField(default=True))`
- Consumes: Block 7: `catalog.models.Price(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="prices"), product: ForeignKey("catalog.Product", on_delete=PROTECT, related_name="prices"), currency: CharField(max_length=3), unit_amount: PositiveIntegerField(), type: CharField(max_length=10, choices=[("one_off", "One-off"), ("recurring", "Recurring")]), interval: CharField(max_length=5, choices=[("month", "Month"), ("year", "Year")], null=True, blank=True), interval_count: PositiveSmallIntegerField(null=True, blank=True), active: BooleanField(default=True))` with `CheckConstraint(name="price_interval_matches_type")`
- Consumes: Block 7: `catalog.validation.normalize_currency(value: str) -> str` (raises `django.core.exceptions.ValidationError("Currency must be a 3-letter code.")` unless `re.fullmatch(r"[A-Za-z]{3}", value)`; returns `value.upper()`)
- Consumes: Block 7: `catalog.validation.validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None` (collects errors into one `django.core.exceptions.ValidationError(dict)`: for `recurring`, `interval` None → `{"interval": ["Required for recurring prices."]}` and `interval_count` None or < 1 → `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`; for `one_off`, a non-null `interval` → `{"interval": ["Must be empty for one-off prices."]}` and a non-null `interval_count` → `{"interval_count": ["Must be empty for one-off prices."]}`)
- Consumes: Block 1: `tests.factories.make_user(username: str | None = None, password: str = "pw", **kw) -> User`
- Consumes: Block 1: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 5: `tests.factories.make_customer(organization: Organization | None = None, **kw) -> Customer`
- Consumes: Block 6: `tests.factories.make_product(organization: Organization | None = None, **kw) -> Product`
- Consumes: Block 7: `tests.factories.make_price(product: Product | None = None, **kw) -> Price` (defaults: `currency="USD"`, `unit_amount=1000`, `type="one_off"`)
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: operator-admin ("Every model of this component is registered in Django admin, unscoped" › Superuser sees every changelist, Admin is not tenant-scoped, Non-staff user is kept out, Organization created in admin, First owner added in admin, Membership changes in admin are audited, Price is immutable in admin, Price cannot be deleted in admin, Price added in admin follows the creation rules, Organization is fixed on admin change pages, Admin delete of a referenced organization is refused and Audit log is read-only in admin); memberships ("Membership changes write audit rows", the admin-made changes); migrations-and-checks ("System check stays clean at WARNING", "No new runtime dependency", "Pytest configuration unchanged" › Pytest config unchanged, "Migrations stay excluded from ruff", "Fresh clone passes every check" › All commands pass)