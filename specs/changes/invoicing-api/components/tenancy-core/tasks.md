# Tasks: tenancy-core (MLT-68, component A)

Baseline on this branch:

- `config/settings.py`
  - `INSTALLED_APPS` is at lines 24–33.
  - `MIDDLEWARE` is at lines 35–43.
  - `DATABASES` is at lines 64–69. It uses `DJANGO_DB_PATH` and defaults to `BASE_DIR / "db.sqlite3"`.
  - `REST_FRAMEWORK` is at lines 87–90. It sets only `DEFAULT_PERMISSION_CLASSES` and `DEFAULT_FILTER_BACKENDS`.
- `config/urls.py` routes only `admin/` and `api/health/`.
- `config/views.py` holds the `health()` view.
- `tests/test_smoke.py` holds `test_system_check_passes` and `test_health_answers_without_login`.
- `pyproject.toml`
  - pytest settings: `DJANGO_SETTINGS_MODULE = "config.settings"`, `python_files = ["test_*.py"]`, `testpaths = ["tests"]`.
  - ruff settings: `extend-exclude = ["**/migrations/*.py"]`, `select = ["E", "F", "W", "I", "B", "UP", "DJ"]`.
  - `[tool.uv] package = false`.

None of these may be edited except `config/settings.py` (`INSTALLED_APPS` and `REST_FRAMEWORK` only) and `config/urls.py`.

Conventions for every block:

- **Commands.** Every check runs through `uv`:
  - `uv run pytest -q <path>`
  - `uv run ruff check .`
  - `uv run python manage.py check`
- **Test layout.** New tests go in `tests/<app>/test_*.py`. Each new test directory gets an `__init__.py`, so `tests.tenancy.test_auth` does not clash with the top-level `tenancy` package.
- **Code style.**
  - Tests are plain functions with full type hints.
  - Services call `timezone.now()` through `from django.utils import timezone`.
  - Services reach the hook and lock seams through `from tenancy import hooks, locking`, so `monkeypatch.setattr("tenancy.hooks.before_transaction", ...)` and `monkeypatch.setattr("tenancy.locking.lock_row", ...)` take effect.
- **Guarded writes.** Every guarded write follows the same sequence:
  1. Call `hooks.before_transaction("<point>", ...)`.
  2. Open `transaction.atomic()`.
  3. Call `locking.lock_row(...)`.
  4. Call `recheck_caller(...)`.
  5. Re-read the target and make the checks in the shared order.
  6. Write only the fields that changed.
  7. Call `record_event(...)`.

  The view wraps the service call in `locking.api_lock_conflict("<409 detail>")`.
- **Models.**
  - Every model defines `__str__` (ruff DJ008).
  - Serializers and admin forms list `fields` explicitly.
  - Every list queryset has an explicit `order_by`, so paginating does not raise `UnorderedObjectListWarning` under `test_system_check_passes`.

## 1. Token login and organization settings read (walking skeleton)

This block gives a user a token and lets any member read their organization's settings at `GET /api/orgs/<slug>/`. A non-member, or a request for a slug that does not exist, gets the same 404.

It adds the following:

- **Settings.**
  - `INSTALLED_APPS` gains `"rest_framework.authtoken"` and then `"tenancy"`, after `"django_filters"`.
  - `REST_FRAMEWORK` gains:
    - `"DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"]`
    - `"DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]`
    - `"TEST_REQUEST_DEFAULT_FORMAT": "json"`

    The two existing keys stay as they are.
- **The `tenancy` app.**
  - `Organization` and `Membership` models, the `Role` choices, `TenantRolePermission`, `TenantViewSetMixin`, `OrganizationViewSet` (retrieve only) and the empty `tenant_router`.
  - Four migrations:
    - `0001_initial`: Organization without `slug`, plus Membership.
    - `0002_organization_slug_nullable`.
    - `0003_fill_organization_slug`: `RunPython(forward, reverse)` using `apps.get_model`. The forward function iterates `order_by("id")` and uses `slugify(name) or "org"`, adding `-2`, `-3` and so on against the slugs already used. The reverse function sets `slug=None`.
    - `0004_organization_slug_unique`.
- **Test support.** The first three factories and `tests/api.py`.

`TenantRolePermission.has_permission` works in three steps:

1. It returns `False` for an anonymous request, which gives 401 with `WWW-Authenticate: Token`.
2. It calls `view.resolve_tenant()`, which raises `NotFound()` for an unknown slug or a non-member.
3. It compares `ROLE_RANK[membership.role]` with `view.required_role()`.

`required_role()` works like this:

- It returns `min_roles[self.action]` when that action is declared.
- Otherwise a safe method returns `"viewer"`, and an offered unsafe action returns `"owner"`.
- When `self.action is None`, as for a method the route does not offer, it returns `write_min_role()`.

`write_min_role()` returns the lowest minimum among the offered unsafe actions. When the viewset offers none, it returns the read minimum. In this block, `OrganizationViewSet.min_roles = {"retrieve": "viewer"}`, and the route is `OrganizationViewSet.as_view({"get": "retrieve"})`, placed before `include(tenant_router.urls)`.

Acceptance criteria:

- **Token login** (`tests/tenancy/test_auth.py`):
  - Valid credentials posted as JSON get 200 `{"token": <key>}`. The key equals the user's `Token` row. A second login returns the same key.
  - A wrong password, an unknown username and an `is_active=False` user each get 400 `{"non_field_errors": ["Unable to log in with provided credentials."]}` with no `token` key.
  - Posting only a username gets 400 `{"password": ["This field is required."]}`.
  - `GET /api/auth/token/` gets 405 `{"detail": "Method \"GET\" not allowed."}`.
  - `Authorization: Token notarealkey` on `GET /api/orgs/<slug>/` gets 401 `{"detail": "Invalid token."}`.
  - A user created by `createsuperuser --noinput` with `DJANGO_SUPERUSER_PASSWORD` set gets 200 and a token from `/api/auth/token/`.
  - Anonymous POSTs of `{"username": "new", "password": "pw"}` to `/api/auth/register/`, `/api/users/` and `/api/signup/` each get 404, and no User row is created.
  - `settings.AUTH_USER_MODEL == "auth.User"`.
- **Authentication and rendering:**
  - A superuser who is a member logs in at `/admin/login/` and then calls `GET /api/orgs/<slug>/` with only the session cookie. The response is 401 `{"detail": "Authentication credentials were not provided."}` with `WWW-Authenticate: Token`.
  - A valid `Authorization: Basic <base64>` header alone gets the same 401 body.
  - A member with the browser Accept string (`text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8`) gets 200 with `Content-Type: application/json`.
  - `Accept: text/html` alone gets 406 `{"detail": "Could not satisfy the request Accept header."}`. The `Content-Type` is `application/json` and the body does not contain `<html`.
- **Settings pinned** (`tests/test_settings.py`):
  - `DEFAULT_AUTHENTICATION_CLASSES == ["rest_framework.authentication.TokenAuthentication"]`
  - `DEFAULT_RENDERER_CLASSES == ["rest_framework.renderers.JSONRenderer"]`
  - `DEFAULT_PERMISSION_CLASSES == ["rest_framework.permissions.IsAuthenticated"]`
  - `DEFAULT_FILTER_BACKENDS == ["django_filters.rest_framework.DjangoFilterBackend"]`
  - `settings.MIDDLEWARE` equals exactly `["django.middleware.security.SecurityMiddleware", "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware", "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware"]`.
  - `DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"`.
  - In a subprocess with `DJANGO_DB_PATH=<tmp file>`, `DATABASES["default"]["NAME"]` equals that path.
  - A superuser who posts valid credentials to `/admin/login/` then gets 200 from `GET /admin/`.
  - Anonymous `GET /api/health/` gets 200 `{"status": "ok"}` with `Content-Type: application/json`. `tests/test_smoke.py` is not edited.
- **Organization settings read** (`tests/tenancy/test_organization_settings.py`):
  - A viewer of `acme` gets 200 from `GET /api/orgs/acme/`. The body has exactly the keys `name`, `slug` and `payment_terms_days`, with the stored values.
  - An organization created without `payment_terms_days` reads `30`.
  - A user who is a member of `beta` only gets 404 `{"detail": "Not found."}` from `/api/orgs/acme/`.
  - A member of `acme` gets the same 404 body for `/api/orgs/no-such-org/`, byte-identical to the non-member response.
  - An organization with no membership gets 404 for any authenticated user.
  - `POST /api/orgs/` with `{"name": "New"}` gets 404, and no Organization row is created.
  - Anonymous `GET /api/orgs/acme/` gets 401.
  - `django.urls.resolve("/api/orgs/acme/")` returns a view with `kwargs["org_slug"] == "acme"`.
- **Models** (`tests/tenancy/test_models.py`):
  - A second `Membership` for the same user and organization raises `IntegrityError`.
  - Two organizations with the same slug raise `IntegrityError`.
  - `user.delete()` on a user with a membership raises `django.db.models.ProtectedError`, and the user and the membership remain.
  - After `migrate`, `Token.objects.create(user=...)` succeeds.
  - `make_user()`, `make_org()` and `make_membership()`, called with no arguments, each return a saved instance.
- **Migrations** (`tests/test_migrations.py`):
  - **Migrate on an empty file.** A subprocess runs `manage.py migrate` with `DJANGO_DB_PATH=<tmp>/empty.sqlite3`. It exits 0, and `sqlite3` then lists the `authtoken_token` table in that file.
  - **Makemigrations check.** A subprocess runs `makemigrations --check --dry-run` with the same `DJANGO_DB_PATH`. It exits 0 and prints `No changes detected`.
  - **Slug data migration.** Under `@pytest.mark.django_db(transaction=True)` with `MigrationExecutor`, calling `executor.loader.build_graph()` after each `migrate`:
    1. Migrate to `("tenancy", "0002_organization_slug_nullable")`.
    2. Insert "Acme Co", "Acme Co", "Acme-Co" and "!!!" through the historical model.
    3. Migrate to `0003_fill_organization_slug`. The slugs are `acme-co`, `acme-co-2`, `acme-co-3` and `org`, in insertion order.
    4. Migrate back to `0002`. Every slug is `None`.
    5. Migrate to `executor.loader.graph.leaf_nodes()`.

Exercise: `uv run pytest -q tests/test_settings.py tests/tenancy tests/test_migrations.py`. Then `uv run python manage.py migrate`, create a user and an owner membership in the shell, `POST /api/auth/token/`, and `GET /api/orgs/<slug>/` with the token.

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

Satisfies: token-auth (all requirements); api-platform-settings ("Session authentication is off for the API", "HTTP Basic authentication is off for the API", "The API renders JSON only", "Default permission stays IsAuthenticated", "Default filter backend stays DjangoFilterBackend", "Middleware stays unchanged for Django admin", "SQLite stays the database" › Engine is SQLite, Path follows DJANGO_DB_PATH; "Installed apps for the tenant foundation" › Token table exists after migrate); health-endpoint (all); organization-settings ("Any member reads organization settings"; "No API endpoint creates, replaces or deletes an organization" › No create route); tenant-access ("Organization resolved from the slug for every tenant request"; "Non-members and unknown slugs get the same 404" › Non-member is refused with 404, Unknown slug); memberships ("Membership model"; "The organization keeps at least one owner" › Organization without an owner); migrations-and-checks ("Organization slug arrives in three migrations", "Migrate and makemigrations checks run in pytest; CI file unchanged"); operator-admin ("Referenced records cannot be deleted", the user-with-membership case)

## 2. Owner changes organization settings, audited and serialized under the write lock

The owner can `PATCH /api/orgs/<slug>/` to change `name` and `payment_terms_days`. Every other role gets 403, and `slug` in the body is ignored. A change writes one `organization.updated` audit row in the same transaction.

This block builds the guarded-change machinery that every later write uses:

- the lock, guard and hook seams, the `Conflict` and `BadRequest` exceptions and `PatchUpdateMixin`;
- the `audit` app, with the `AuditLog` model, `record_event` and migration `audit/0001_initial` (no API endpoint yet);
- the subprocess concurrency harness;
- the `ast` layering test.

`INSTALLED_APPS` gains `"audit"` after `"tenancy"`. Blocks 5 and 6 insert `"customers"` and `"catalog"` before it, which gives the final order `tenancy`, `customers`, `catalog`, `audit`.

`OrganizationViewSet` becomes `OrganizationViewSet(PatchUpdateMixin, TenantGenericViewSet)` with:

- `min_roles = {"retrieve": "viewer", "partial_update": "owner"}`;
- the route `as_view({"get": "retrieve", "patch": "partial_update"})`;
- `lock_conflict_detail = "The organization is being changed by another request. Try again."`.

With this, `write_min_role()` is `"owner"`. PUT and DELETE are not mapped, so an owner gets 405 and an admin, member or viewer gets 403.

`update_settings` runs the guarded sequence:

1. `hooks.before_transaction("tenancy.update_settings", organization_id=...)`.
2. `atomic()`.
3. `locking.lock_row(Organization, organization.pk)`.
4. `recheck_caller(organization_id=..., user=actor, min_role="owner")`.
5. Re-read the organization.
6. Save only `name` and `payment_terms_days` values that differ from the fresh read.
7. If anything changed: `record_event(organization, actor, "organization.updated", org, None, None, OrganizationSerializer(org).data)`.

The serializer declares `payment_terms_days = IntegerField(min_value=0)`.

Acceptance criteria:

- **Owner, refusals and validation** (`tests/tenancy/test_settings_patch.py`):
  - `{"name": "Acme Ltd", "payment_terms_days": 14}` from the owner gets 200 with those values, and a following GET shows them.
  - An admin's `{"payment_terms_days": 14}` gets 403 `{"detail": "You do not have permission to perform this action."}`, and the value is unchanged.
  - `{"payment_terms_days": -1}` gets 400 `{"payment_terms_days": ["Ensure this value is greater than or equal to 0."]}`.
  - `{"payment_terms_days": 0}` gets 200.
  - `{"slug": "other", "name": "Acme 2"}` gets 200 with `slug` `acme`, and `GET /api/orgs/other/` gets 404.
  - An owner's `DELETE` and `PUT` (all fields) get 405 with the `Method "DELETE"` and `Method "PUT"` bodies, and the organization still exists. An admin's `DELETE` gets 403.
  - A viewer's PATCH gets 403, and nothing changes.
- **Audit row:**
  - A change from 30 to 14 writes exactly one row: `action="organization.updated"`, the owner as actor, `object_type="organization"`, `from_state=None`, `to_state=None`, and `data["payment_terms_days"] == 14`.
  - A PATCH with values equal to the stored ones gets 200 and writes no row.
  - A refused PATCH writes no row.
- **Fresh-read recheck.** A test hook on `tenancy.hooks.before_transaction` changes the owner's membership to `admin` after the first role check. The PATCH gets 403, and the organization and the AuditLog count match the values read before the request.
- **Lock conflict.** With `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, the PATCH gets 409 `{"detail": "The organization is being changed by another request. Try again."}`. Nothing changes and no audit row is written. `api_lock_conflict` re-raises any `OperationalError` whose message does not contain `database is locked`.
- **Role defaults** (`tests/tenancy/test_role_fallback.py`). A test-only `TenantGenericViewSet` declares no `min_roles` and is mounted through `@pytest.mark.urls("tests.tenancy.role_fallback_urls")`.
  - An admin's POST gets 403, and an owner's gets 201.
  - A viewer's GET of the list gets 200.
- **`record_event`** (`tests/audit/test_record_event.py`):
  - One call inside `atomic()` writes exactly one row, with `object_type` equal to `obj._meta.model_name` and `object_id` equal to `obj.pk`, or to the `object_id=` keyword when given.
  - Raising an exception inside the same `atomic()` leaves no row.
  - `actor=None` saves a null actor.
  - `data` is normalized with `json.loads(JSONRenderer().render(data))`.
  - `user.delete()` on a user with no membership who is the actor of a row raises `ProtectedError`. The user and the row remain.
- **Concurrency** (`tests/tenancy/test_settings_concurrency.py`). `run_scenario("tenancy.settings_patch_twice", tmp_path)` runs two owner threads, released by `threading.Barrier(2)`, that each send `{"payment_terms_days": 14}` to an organization at 30.
  - Both get 200 with 14, and neither gets 500.
  - Exactly one new `organization.updated` row exists.
  - The scenario result includes `DATABASES["default"]["NAME"]`, and the test asserts that it equals `str(tmp_path / "db.sqlite3")`.
- **Harness.** `tests/concurrency.py` launches `sys.executable -m tests.concurrent_runner <name> <json params>` from the repository root with `DJANGO_DB_PATH=<tmp_path>/db.sqlite3`.
  - The runner calls `django.setup()`, then `call_command("migrate", verbosity=0)`, then `tests.concurrent_scenarios.<app>.<func>(**params)`.
  - It prints the result as JSON on the last stdout line.
  - Each thread uses its own connection and calls `connections.close_all()` in `finally`.
  - A non-zero exit fails the test, and the message includes the subprocess's stderr.
  - A session-scoped fixture in `tests/conftest.py` may copy one migrated template file into `tmp_path` before the subprocess runs `migrate`, which then has nothing to do.
- **Layering** (`tests/test_layering.py`). An `ast` scan of `tenancy/`, `customers/`, `catalog/` and `audit/`, skipping `migrations/`, allows these imports between project apps:
  - `customers` and `catalog` → `tenancy`;
  - `audit` → `tenancy`, `customers` and `catalog`;
  - any app → `audit.services`. This is a second sanctioned exception, besides D1's `audit.services` → `webhooks.services`. It is needed because D7 makes tenancy, customer and catalog services call `record_event`.

  Every other import between project apps fails the test.

Exercise: `uv run pytest -q tests/tenancy/test_settings_patch.py tests/tenancy/test_settings_concurrency.py tests/audit tests/test_layering.py`. Then PATCH `/api/orgs/<slug>/` with an owner token and read the `AuditLog` row in the shell.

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

Satisfies: organization-settings ("Only the owner changes settings", all scenarios; "Slug cannot be changed through the API"; "No API endpoint creates, replaces or deletes an organization" › Delete is not allowed, PUT is not allowed, Admin delete is refused with 403); tenant-access ("Role ranks and per-action minimum role" › Undeclared unsafe action falls back to owner, Undeclared read falls back to viewer; "Viewer reads this component's tenant data" › organization PATCH refusal); api-platform-settings ("SQLite stays the database" › Caller's role is re-checked on the fresh read (settings PATCH), Concurrency tests use a file-based database); audit-log ("AuditLog model"; "record_event helper" › One row written, Caller rollback removes the row; "Other audited changes of this component" › Settings change writes one row); operator-admin ("Referenced records cannot be deleted", the audit-actor case); migrations-and-checks ("System check stays clean at WARNING")

## 3. Membership management with the last-owner rule

`/api/orgs/<slug>/memberships/` behaves as follows:

- Every member can list and retrieve memberships, shown as `{"id", "username", "role"}`.
- An admin or owner can add an existing user by username.
- An admin can PATCH roles.
- Anyone can delete their own membership.

Admin scope, the last-owner rule and audit rows are enforced on a fresh read under the organization write lock. This block also turns on pagination and normalizes every lookup 404 to `{"detail": "Not found."}`.

Settings and viewset:

- `REST_FRAMEWORK` gains `"DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination"` and `"PAGE_SIZE": 50`.
- `TenantViewSetMixin.get_object()` catches `django.http.Http404` and raises `NotFound()`. The paginator's `NotFound("Invalid page.")` is not touched.
- `MembershipViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, DestroyModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin", "partial_update": "admin", "destroy": "viewer"}`, so `write_min_role()` is `"viewer"`;
  - the queryset is `Membership.objects.filter(organization=self.organization).select_related("user").order_by("id")`;
  - it is registered with `tenant_router.register("memberships", MembershipViewSet, basename="memberships")`;
  - the create serializer has `username = CharField()` and `role = ChoiceField(Role.choices)`;
  - the update serializer has `role = ChoiceField(Role.choices, required=False)` only, so `username` is ignored;
  - `read_serializer_class = MembershipSerializer`, so `PatchUpdateMixin` renders the PATCH 200 body as `{"id", "username", "role"}`. `create` is overridden: it validates with the create serializer, calls `create_membership` inside `api_lock_conflict(...)`, and returns 201 with `self.get_read_serializer(membership).data`, also `{"id", "username", "role"}`.
- The views wrap every service call in `api_lock_conflict("The organization is being changed by another request. Try again.")`.

Each service calls `hooks.before_transaction("tenancy.create_membership" | "tenancy.update_membership" | "tenancy.delete_membership", ...)`, then:

1. Opens `atomic()`.
2. Calls `lock_row(Organization, org_id)`.
3. Calls `recheck_caller(min_role=...)` (create: admin, update: admin, delete: viewer).

It then checks, in this order:

1. **Target or user still exists.**
   - The target is re-read with `select_for_update`. A missing target gets `NotFound()`.
   - For create, the user is looked up by `username` on the fresh read. A missing user gets `ValidationError({"username": ["No user with this username."]})`.
2. **Admin scope.** Breaking either rule below gets 403:
   - When the caller is an admin, the target's current role (on create, only if the user already has a membership) and the role requested must both be `member` or `viewer`.
   - A member or viewer may only delete their own membership. A self-delete is allowed for any role.
3. **Already a member.** For create only: `ValidationError({"username": ["This user is already a member of this organization."]})`.
4. **No-op PATCH.** A PATCH whose role equals the current role returns the membership with 200 and writes no row.
5. **Last owner.** A change that removes or demotes the only owner gets `BadRequest("The organization must keep at least one owner.")`. This is checked with `Membership.objects.filter(organization_id=..., role="owner").count() == 1`.

On success the service writes `membership.created`, `membership.updated` or `membership.deleted` through `record_event`, with `MembershipSerializer(...).data`:

- `membership.created`: from_state `None`, to_state the role.
- `membership.updated`: from_state the old role, to_state the new role.
- `membership.deleted`: from_state the role, to_state `None`. The data and `object_id=m.pk` are captured after the lock and before `m.delete()`.

Acceptance criteria (`tests/tenancy/test_memberships.py`):

- **List and pagination:**
  - A viewer in an organization with one owner, one admin and one viewer gets 200 with `count` 3. Every result has `id`, `username` and `role`, and the body has `count`, `next`, `previous` and `results`.
  - `GET /memberships/<id>/` with an id that no row has gets 404 `{"detail": "Not found."}`. The same body comes back for a `beta` membership id requested by a member of both organizations.
  - `django.urls.resolve("/api/orgs/acme/memberships/")` has `kwargs["org_slug"] == "acme"`.
  - A non-member of `acme` listing `/api/orgs/acme/memberships/`, and a member of `acme` listing `/api/orgs/no-such-org/memberships/`, each get 404 `{"detail": "Not found."}`.
- **Create:**
  - An admin adding a member gets 201 with a body of exactly the keys `id`, `username` and `role`, where `id` is the new membership's id. The added user's token then gets 200 from `GET /api/orgs/<slug>/`.
  - `"nobody"` gets 400 `{"username": ["No user with this username."]}`, whether the role is `member` or `admin`.
  - An existing member's username gets 400 `{"username": ["This user is already a member of this organization."]}`.
  - `"boss"` as the role gets 400 `{"role": ["\"boss\" is not a valid choice."]}`.
  - A member's create gets 403, and a viewer's create gets 403 `{"detail": "You do not have permission to perform this action."}` with no membership created.
  - An admin's create with role `admin` gets 403.
  - An admin posting an existing member's username with role `admin` gets 403.
  - An admin posting an existing admin's or owner's username with role `member` or `viewer` gets 403.
  - An owner posting an existing admin's username gets the already-a-member 400.
  - A hook that deletes the named user before the transaction leads to the unknown-username 400.
  - In every refused create, roles and the AuditLog count are unchanged.
- **PATCH and DELETE scope:**
  - An admin can change a viewer to member (200) and remove a viewer (204).
  - An admin's `{"role": "admin"}` for a member gets 403.
  - An admin's PATCH `{"role": "member"}` or DELETE on another admin gets 403.
  - An admin's `{"role": "owner"}` or `{"role": "admin"}` on their own membership gets 403.
  - A member deleting a viewer's membership gets 403.
  - A viewer's `{"role": "owner"}` on their own membership gets 403, and the AuditLog count is unchanged.
  - A viewer can delete their own membership (204). Their next `GET /api/orgs/<slug>/` gets 404.
  - An owner can add an admin (201) and promote an admin to owner (200, and the list shows two owners).
  - An owner who shares ownership can demote themselves to admin (200).
  - `{"username": "someone-else", "role": "viewer"}` from an owner gets 200 with body exactly `{"id": <membership id>, "username": <original username>, "role": "viewer"}`.
- **Methods not offered.**
  - `PUT` on a membership gets 405 `{"detail": "Method \"PUT\" not allowed."}` for an owner and for a viewer on their own membership.
  - The role stays `member`.
- **Last owner:**
  - The only owner's self-DELETE gets 400 `{"detail": "The organization must keep at least one owner."}`, and they are still listed as owner.
  - The only owner's self-demotion gets the same 400.
  - With two owners, deleting the other owner gets 204, and the list shows one owner.
  - In an organization made through the ORM with only an `admin` membership for A, A adding a viewer, removing it and deleting their own membership get 201, 204 and 204, and no membership is left.
  - A refused last-owner change writes no audit row.
- **Audit:**
  - Each of add, role change and removal writes exactly one row with the action, object_type `membership`, object_id and states given above.
  - `{"role": "viewer"}` for a viewer, and `{"username": "someone-else"}` alone, each get 200 and write no row.
  - With `audit.services.record_event` patched to raise, an add leaves no Membership row and no AuditLog row.
- **Fresh-read rechecks.** A test hook on `tenancy.hooks.before_transaction` makes these changes before the transaction:
  - It changes the calling owner to `viewer` during a PATCH. The PATCH gets 403, and the member keeps the `member` role.
  - It deletes the target viewer during a PATCH. The PATCH gets 404.
  - It changes the target member to `admin` during an admin's DELETE. The DELETE gets 403, and the membership remains as admin.

  In each case the AuditLog count matches the value read before the request.
- **Lock order.** Under `CaptureQueriesContext`, an owner's membership PATCH is run and `stmts = tests.sql.block_statements(ctx)` is taken. The request-level membership reads made by `resolve_tenant()` and `get_object()` run before the service's `atomic()`, so they fall outside `stmts`.
  - `stmts[0].startswith('UPDATE "tenancy_organization"')`.
  - `stmts` contains at least one `SELECT` on `tenancy_membership` (the `recheck_caller` read), and every statement in `stmts` that selects from `tenancy_membership` has an index greater than 0.
  - A unit test of the helper gives it a stub whose `captured_queries` hold a `SELECT`, `SAVEPOINT "s1"`, an `UPDATE`, a `SELECT`, `RELEASE SAVEPOINT "s1"` and a trailing `SELECT`, and gets back only the inner `UPDATE` and `SELECT`.
- **Lock conflict.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`, POST, PATCH `{"role": "viewer"}` and DELETE each get 409 `{"detail": "The organization is being changed by another request. Try again."}`, not 500. The list and the AuditLog count are unchanged.
- **Concurrency** (`tests/tenancy/test_memberships_concurrency.py`, through `run_scenario`):
  - `tenancy.owners_demote_themselves`: the responses are 200 and 400 with the last-owner body.
  - `tenancy.owners_remove_each_other`: the responses are 204 and 404 `{"detail": "Not found."}`.
  - `tenancy.owners_demote_each_other`: the responses are 200 and 403 with the permission body.
  - `tenancy.identical_role_change_twice`: both get 200 with role `member`. Exactly one `membership.updated` row is written, from `viewer` to `member`.

  In every scenario neither response is 500, exactly one owner remains in the three owner scenarios, and exactly one new audit row of the action involved exists.

Exercise: `uv run pytest -q tests/tenancy/test_memberships.py tests/tenancy/test_memberships_concurrency.py`. Then, with an owner token, `POST /api/orgs/<slug>/memberships/` `{"username": "<existing>", "role": "member"}` and list the memberships.

Interfaces:
- Produces: `tenancy.services.create_membership(*, organization, actor, username: str, role: str) -> Membership`
- Produces: `tenancy.services.update_membership(*, membership, actor, data: dict) -> Membership`
- Produces: `tenancy.services.delete_membership(*, membership, actor) -> None`
- Produces: `tenancy.serializers.MembershipSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "username", "role")`, where `username = serializers.CharField(source="user.username", read_only=True)`
- Produces: `GET|POST /api/orgs/<slug:org_slug>/memberships/` and `GET|PATCH|DELETE /api/orgs/<slug:org_slug>/memberships/<pk>/` → `tenancy.views.MembershipViewSet` (router basename `memberships`)
- Produces: `tenancy.viewsets.TenantViewSetMixin.get_object(self) -> Model` (any `Http404` becomes `NotFound()`, body `{"detail": "Not found."}`)
- Produces: `tests.sql.block_statements(ctx: CaptureQueriesContext) -> list[str]` (returns the SQL of the statements after the first `SAVEPOINT` or `BEGIN` in `ctx.captured_queries`. Under pytest-django's outer transaction, that is the service's `atomic()`. The slice runs up to that savepoint's matching `RELEASE SAVEPOINT`, or to the end after a `BEGIN`, and every `SAVEPOINT`, `RELEASE SAVEPOINT` and `BEGIN` line inside it is removed)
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
- Consumes: Block 1: `tests.factories.make_membership(user: User | None = None, organization: Organization | None = None, role: str = "member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: memberships (all requirements and scenarios, except "Organization without an owner", which Block 1 covers); api-platform-settings ("Page-number pagination at 50 per page" setting; "SQLite stays the database" › Write lock is taken before the re-read); tenant-access ("Tenant querysets are filtered by the organization" › Unknown id in the caller's own organization (memberships); "Role ranks and per-action minimum role" › PUT is not offered (membership case)); audit-log ("record_event helper" › delete-event rule)

## 4. Audit log read endpoint for admins and owners

`GET /api/orgs/<slug>/audit-log/` and `/audit-log/<id>/` show the organization's audit rows newest first, to admins and owners only. Members and viewers get 403. The rows written by Blocks 2 and 3 become visible, filterable by `object_type` and `object_id` on the stored values.

- `AuditLogViewSet(ListModelMixin, RetrieveModelMixin, TenantGenericViewSet)` with `min_roles = {"list": "admin", "retrieve": "admin"}`. It offers no unsafe action, so `write_min_role()` is `"admin"`.
- The queryset is `AuditLog.objects.filter(organization=self.organization).select_related("actor").order_by("-created_at", "-id")`.
- `AuditLogFilter` has `object_type = CharFilter()` and `object_id = NumberFilter()`, both exact matches on the stored columns, with no record lookup.
- It is registered with `tenant_router.register("audit-log", AuditLogViewSet, basename="audit-log")`.

Acceptance criteria (`tests/audit/test_audit_log_api.py`):

- **Order and access:**
  - After three membership changes, an admin's list has the third change first and the first change last.
  - Each result has `id`, `actor` (a username or `null`), `action`, `object_type`, `object_id`, `from_state`, `to_state`, `data` and `created_at`.
  - A member and a viewer each get 403 `{"detail": "You do not have permission to perform this action."}`.
  - When `beta` has rows, an `acme` owner's list contains none of them.
  - A non-member of `acme`, and a member of `acme` asking for `no-such-org`, each get 404 `{"detail": "Not found."}`.
  - `django.urls.resolve("/api/orgs/acme/audit-log/")` has `kwargs["org_slug"] == "acme"`.
- **Filters:**
  - `?object_type=membership&object_id=<first id>` returns only that membership's rows, and `count` equals its row count.
  - After an admin adds a viewer and deletes them, `?object_type=membership&object_id=<deleted id>` gets `count` 2, with `membership.deleted` first and `membership.created` second.
  - An `acme`-only owner gets 200 with `count` 0, null `next` and `previous` and empty `results` for each of these:
    - `?object_type=membership&object_id=<beta membership id with rows>`;
    - `?object_type=membership&object_id=<id no acme row names>`;
    - `?object_type=customer&object_id=<unused id>`.
- **Delete snapshot.**
  - The test captures `GET /memberships/<id>/` output for a viewer, an admin then deletes that membership, and the test filters the audit log by the deleted id.
  - The `membership.deleted` row has `object_id` equal to the deleted id, and its `data` equals the captured output, including `id`.
- **Read-only:**
  - An owner's `POST /audit-log/`, and `PATCH` and `DELETE` on `/audit-log/<id>/`, each get 405 with the matching `Method "<METHOD>" not allowed.` body.
  - An admin's DELETE gets 405.
  - A member's DELETE and a member's POST each get 403.
  - The AuditLog rows are unchanged.
- **Pagination.** The list body has `count`, `next`, `previous` and `results`.

Exercise: `uv run pytest -q tests/audit/test_audit_log_api.py`. Then, with an admin token, `GET /api/orgs/<slug>/audit-log/?object_type=membership`.

Interfaces:
- Produces: `GET /api/orgs/<slug:org_slug>/audit-log/` and `GET /api/orgs/<slug:org_slug>/audit-log/<pk>/` → `audit.views.AuditLogViewSet` (router basename `audit-log`)
- Produces: `audit.serializers.AuditLogSerializer(serializers.ModelSerializer)` with `Meta.fields = ("id", "actor", "action", "object_type", "object_id", "from_state", "to_state", "data", "created_at")`, where `actor = serializers.SlugRelatedField(slug_field="username", read_only=True)`
- Produces: `audit.filters.AuditLogFilter(django_filters.FilterSet)` with `object_type = CharFilter()`, `object_id = NumberFilter()`
- Consumes: Block 2: `audit.models.AuditLog(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="audit_rows"), actor: ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, null=True, related_name="+"), action: CharField(max_length=64), object_type: CharField(max_length=64), object_id: PositiveBigIntegerField(), from_state: CharField(max_length=64, null=True), to_state: CharField(max_length=64, null=True), data: JSONField(), created_at: DateTimeField(auto_now_add=True))` with `Meta.ordering = ("-created_at", "-id")` and `Index(fields=["organization", "object_type", "object_id"], name="auditlog_org_object_idx")`
- Consumes: Block 1: `config.urls.tenant_router: rest_framework.routers.SimpleRouter`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, rest_framework.viewsets.GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 3: `GET|POST /api/orgs/<slug:org_slug>/memberships/` and `GET|PATCH|DELETE /api/orgs/<slug:org_slug>/memberships/<pk>/` → `tenancy.views.MembershipViewSet` (router basename `memberships`)
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: audit-log ("Admins and owners read the audit log"; "Audit log filters by object type and id"; "Audit log is read-only through the API"; "record_event helper" › Delete row keeps the deleted id and the state before the delete); tenant-access ("Tenant querysets are filtered by the organization" › Audit log filter value naming another organization's record or no audit row; "Role ranks and per-action minimum role" › Method not offered, caller below the write minimum (audit-log POST))

## 5. Customers: create, edit, archive and filtered lists

This block adds the `customers` app, inserted in `INSTALLED_APPS` between `"tenancy"` and `"audit"`, with migration `customers/0001_initial`. At `/api/orgs/<slug>/customers/`:

- members and above create, PATCH and archive customers;
- emails are unique per organization, ignoring case, enforced both by a check on the fresh read and by a database constraint;
- archived customers are left out of lists by default;
- each archive writes one `customer.archived` audit row.

The model is `Customer(organization FK PROTECT related_name="customers", name CharField(max_length=200), email EmailField(max_length=254), archived_at DateTimeField(null=True, blank=True))` with `UniqueConstraint(Lower("email"), "organization", name="customer_email_ci_per_org")`.

`CustomerViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)`:

- `min_roles = {"create": "member", "partial_update": "member", "archive": "member"}`;
- `archive` is `@action(detail=True, methods=["post"], url_path="archive")`;
- it is registered with basename `customers`.

`get_queryset()` is `Customer.objects.filter(organization=self.organization).order_by("id")`. For `list` only, it also adds `archived_at__isnull=True`, unless `include_archived=true` is given or an `archived` parameter is present.

`CustomerFilter` has:

- `email = CharFilter(lookup_expr="iexact")`;
- `archived = BooleanFilter(method="filter_archived")`, which filters on `archived_at__isnull=not value`.

The services work as follows:

- **Create and update.** `create_customer` and `update_customer` lock the organization row: hook points `"customers.create_customer"` and `"customers.update_customer"`, then `lock_row(Organization, ...)` and `recheck_caller(min_role="member")`. `update_customer` also re-reads the customer.
- **Email clash.** Both services call `email_taken(...)`, then save inside a nested `atomic()`. They map an `IntegrityError` to the same 400 `{"email": ["A customer with this email already exists in this organization."]}`.
- **Archive.** `archive_customer` (hook point `"customers.archive_customer"`) locks the customer row with `lock_row(Customer, pk)`, then re-checks the caller and re-reads the customer. An archived customer gets `BadRequest("Customer is already archived.")`. Otherwise it sets `archived_at = timezone.now()`, saves with `update_fields=["archived_at"]`, and calls `record_event(..., "customer.archived", customer, "active", "archived", CustomerSerializer(c).data)`.
- **409 bodies.** Create and PATCH use `"The organization is being changed by another request. Try again."`. Archive uses `"The customer is being changed by another request. Try again."`.

The serializer has `fields = ("id", "name", "email", "archived_at")` and `read_only_fields = ("id", "archived_at")`. `organization` is set by the service from `self.organization`.

Acceptance criteria (`tests/customers/test_customers.py`, `tests/customers/test_customers_concurrency.py`):

- **Create and edit:**
  - A member's `{"name": "Acme Buyer", "email": "buyer@example.com"}` gets 201 with `archived_at` null.
  - `PATCH {"name": "New Name"}` gets 200.
  - `"not-an-email"` gets 400 `{"email": ["Enter a valid email address."]}`.
  - `{}` gets 400 `{"name": ["This field is required."], "email": ["This field is required."]}`.
  - A blank email gets 400 `{"email": ["This field may not be blank."]}`, and a blank name gets 400 `{"name": ["This field may not be blank."]}`. This holds on create and on PATCH, and the stored values are unchanged.
  - `{"name": "C", "email": "c@example.com", "organization": <beta id>}` gets 201, and the customer belongs to `acme`.
- **Methods not offered.** DELETE from a member or owner, and PUT from a member, get 405 with the matching `Method "<METHOD>" not allowed.` body. A viewer's DELETE or PUT gets 403. The customer still exists and is unchanged.
- **Uniqueness:**
  - `Buyer@Example.COM` beside `buyer@example.com` gets the clash 400, and one customer remains.
  - A PATCH to `BUYER@example.com` gets the same 400.
  - The same email in `beta` gets 201.
  - An ORM save of `BUYER@EXAMPLE.COM` in `acme` raises `IntegrityError`.
  - With `customers.services.email_taken` patched to return `False`, a duplicate POST still gets the clash 400, not 500.
- **Archive:**
  - A member's archive gets 200 with a non-null `archived_at`.
  - A second archive gets 400 `{"detail": "Customer is already archived."}`, and `archived_at` is unchanged.
  - A viewer's archive gets 403.
  - `PATCH {"archived_at": "2026-01-01T00:00:00Z"}` gets 200 with `archived_at` null.
  - The archive writes exactly one row: `customer.archived`, the member as actor, object_type `customer`, from `active` to `archived`.
  - Snapshot: after an archive, the test captures `GET /customers/<id>/`. A later rename leaves the row's `data` equal to the capture, with the old `name`.
  - Creating and renaming a customer write no audit row.
- **Lists** (`tests.clock.freeze` is used for stable timestamps):
  - With one active and one archived customer, a viewer's default list has `count` 1.
  - `?include_archived=true` gives `count` 2.
  - `?archived=true` returns only the archived customer.
  - `?email=BUYER@EXAMPLE.COM` matches `buyer@example.com`.
  - `GET /customers/<archived id>/` gets 200.
  - With 51 customers, the list has `count` 51, 50 results, a non-null `next` and a null `previous`. `?page=2` has 1 result. `?page=3` gets 404 `{"detail": "Invalid page."}`.
  - With 1 customer, `?page=99` gets 404 `{"detail": "Invalid page."}`.
  - A member of both `acme` and `beta` listing `acme` gets `count` 1.
  - Requesting a `beta` customer's id through `/api/orgs/acme/customers/<id>/` gets 404 `{"detail": "Not found."}`. An unknown id gets the same body.
- **Tenant access:**
  - Anonymous `GET /api/orgs/<slug>/customers/` gets 401 `{"detail": "Authentication credentials were not provided."}`.
  - A non-member's GET or POST gets 404, and nothing is created.
  - A member of `acme` listing `/api/orgs/no-such-org/customers/` gets 404 `{"detail": "Not found."}`, byte-identical to the non-member response.
  - A viewer's POST gets 403, and nothing is created.
  - `django.urls.resolve("/api/orgs/acme/customers/")` has `kwargs["org_slug"] == "acme"`.
  - `make_customer()`, called with no arguments, returns a saved instance.
- **Fresh-read rechecks.** A hook lowers the member to `viewer` before create, PATCH or archive, and each gets 403. A hook deletes the member's membership before create, which gets 404 `{"detail": "Not found."}`. The customer count, the customer fields and the AuditLog count are unchanged.
- **Lock conflicts.** With `tenancy.locking.lock_row` raising `OperationalError("database is locked")`:
  - create and PATCH get 409 with the organization body;
  - archive gets 409 with the customer body;
  - nothing changes.
- **Concurrency.** `run_scenario("customers.archive_twice", tmp_path)` gives responses 200 and 400 `{"detail": "Customer is already archived."}`, with no 500 and exactly one `customer.archived` row.
- **Model protection.** `organization.delete()` on an organization with a customer raises `ProtectedError`.

Exercise: `uv run pytest -q tests/customers`. Then, with a member token, POST a customer, POST to `/customers/<id>/archive/`, and list with and without `?include_archived=true`.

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

Satisfies: customers (all requirements and scenarios); api-platform-settings ("Page-number pagination at 50 per page" › First page holds 50 items, Second page holds the rest, Page past the end; "Default permission stays IsAuthenticated" › Anonymous call to a tenant endpoint; "SQLite stays the database" › Caller's role is re-checked on the fresh read (customer writes), Caller removed before a write of this component); tenant-access ("Organization resolved from the slug for every tenant request" › Member's request is resolved; "Non-members and unknown slugs get the same 404" › Non-member write is also 404; "Tenant querysets are filtered by the organization" › Object of another organization through a member's own slug, Unknown id in the caller's own organization (customers), Page past the end is not rewritten, List never mixes organizations; "Role ranks and per-action minimum role" › Role below the minimum, Method not offered (customer cases), PUT is not offered (customer cases); "Server-set fields are read-only"); audit-log ("record_event helper" › Row keeps its snapshot; "Other audited changes of this component" › Archive writes one row); operator-admin ("Referenced records cannot be deleted", the organization-with-customer case)

## 6. Products: admin-managed catalogue entries with activation audit

This block adds the `catalog` app, inserted in `INSTALLED_APPS` between `"customers"` and `"audit"`, with migration `catalog/0001_initial` for `Product`. At `/api/orgs/<slug>/products/`:

- admins and owners create and PATCH products (`name`, `active`), and every member reads them;
- a PATCH that flips `active` writes `product.deactivated` or `product.activated`.

The model is `Product(organization FK PROTECT related_name="products", name CharField(max_length=200), active BooleanField(default=True))`.

`ProductViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)` has `min_roles = {"create": "admin", "partial_update": "admin"}`, the queryset `Product.objects.filter(organization=self.organization).order_by("id")`, and basename `products`.

The services work as follows:

- **Create.** `create_product` (hook point `"catalog.create_product"`) locks the organization row, re-checks the caller with `min_role="admin"`, and writes no audit row.
- **PATCH.** `update_product` (hook point `"catalog.update_product"`) locks the product row with `lock_row(Product, pk)`, then re-checks the caller and re-reads the product. When `active` differs from the fresh read, it records one row:
  - `product.deactivated`, from `active` to `inactive`; or
  - `product.activated`, from `inactive` to `active`.

  The row's data is `ProductSerializer(p).data`. A name-only change writes no row.
- **409 bodies.** Create uses `"The organization is being changed by another request. Try again."`. PATCH uses `"The product is being changed by another request. Try again."`.

Acceptance criteria (`tests/catalog/test_products.py`, `tests/catalog/test_products_concurrency.py`):

- **Create and deactivate:**
  - An admin's `{"name": "Hosting"}` gets 201 with `active` true.
  - `PATCH {"active": false}` gets 200 with `active` false. Its prices are untouched; this is checked in Block 7.
  - A member's POST gets 403 `{"detail": "You do not have permission to perform this action."}`, and no product is created.
- **Methods not offered.**
  - DELETE: an admin gets 405 `{"detail": "Method \"DELETE\" not allowed."}`, and a member gets 403.
  - PUT: an admin gets 405 `{"detail": "Method \"PUT\" not allowed."}`, and a member gets 403.
  - The product is unchanged.
- **Audit and tenant access:**
  - Deactivating an active product writes exactly one `product.deactivated` row from `active` to `inactive`. Reactivating writes one `product.activated` row.
  - Creating a product and renaming it write no row.
  - `GET /products/<id>/` with an unknown id gets 404 `{"detail": "Not found."}`.
  - A non-member and an unknown slug each get 404.
  - `django.urls.resolve("/api/orgs/acme/products/")` has `kwargs["org_slug"] == "acme"`.
  - A viewer's `GET /products/` gets 200 with the keys `count`, `next`, `previous` and `results`. A viewer's valid POST gets 403, and no product is created.
  - `make_product()`, called with no arguments, returns a saved instance.
- **Fresh-read recheck.** A hook lowers the admin to `member` before create, or before `PATCH {"active": false}`. Each gets 403, and the product rows and the AuditLog count are unchanged.
- **Lock conflicts.** With `lock_row` raising `OperationalError("database is locked")`, create gets 409 with the organization body and PATCH gets 409 with the product body. Neither is 500, and the count, `active` and the AuditLog count are unchanged.
- **Concurrency.** `run_scenario("catalog.product_deactivate_twice", tmp_path)` gives two 200s with `active` false, no 500, and exactly one `product.deactivated` row.
- **Installed apps** (`tests/test_settings.py`). `settings.INSTALLED_APPS` contains `rest_framework.authtoken`, `tenancy`, `customers`, `catalog` and `audit`, in that order after `django_filters`. It still contains the six `django.contrib.*` apps, `rest_framework` and `django_filters`.

Exercise: `uv run pytest -q tests/catalog/test_products.py tests/catalog/test_products_concurrency.py tests/test_settings.py`. Then, with an admin token, POST a product and PATCH `{"active": false}`.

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

Satisfies: catalog ("Products are managed by admins and owners", all scenarios); api-platform-settings ("Installed apps for the tenant foundation" › New apps are installed; "SQLite stays the database" › Caller's role is re-checked on the fresh read (product create and PATCH)); tenant-access ("Tenant querysets are filtered by the organization" › Unknown id in the caller's own organization (products); "Role ranks and per-action minimum role" › Method not offered (product cases), PUT is not offered (product cases)); audit-log ("Other audited changes of this component" › product rows)

## 7. Prices: validated creation, immutability after creation, and the tenant-access sweep

At `/api/orgs/<slug>/prices/`, admins and owners create prices, and every member reads them. The fields are `product`, `currency`, `unit_amount`, `type`, `interval`, `interval_count` and `active`. After creation, a price only accepts `PATCH {"active": false}`; any other change gets one fixed 400.

This block adds three shared pieces used by every later tenant serializer:

- `TenantPrimaryKeyRelatedField`, which scopes related ids to the organization;
- `catalog.validation`;
- `CurrencyField`.

It also adds `catalog/0002_price` and the price rows of the tenant-access sweep. Blocks 1–6 test the same rows for the viewsets they deliver.

**Model.** `Price` has:

- `organization`: FK PROTECT, `related_name="prices"`, set from `product.organization`;
- `product`: FK PROTECT, `related_name="prices"`;
- `currency`: `CharField(max_length=3)`;
- `unit_amount`: `PositiveIntegerField()`;
- `type`: `CharField(max_length=10, choices=[("one_off", "One-off"), ("recurring", "Recurring")])`;
- `interval`: `CharField(max_length=5, choices=[("month", "Month"), ("year", "Year")], null=True, blank=True)` with `# noqa: DJ001`;
- `interval_count`: `PositiveSmallIntegerField(null=True, blank=True)`;
- `active`: `BooleanField(default=True)`.

It also has `CheckConstraint(condition=(Q(type="one_off", interval__isnull=True, interval_count__isnull=True) | Q(type="recurring", interval__isnull=False, interval_count__gte=1)), name="price_interval_matches_type")`.

**Create serializer:**

- `product = TenantPrimaryKeyRelatedField(queryset=Product.objects.all())`;
- `currency = CurrencyField()`;
- `unit_amount = IntegerField(min_value=0)`;
- `type = ChoiceField`;
- `interval = ChoiceField(allow_null=True, required=False)`;
- `interval_count = IntegerField(min_value=1, allow_null=True, required=False)`;
- its `validate()` calls `validate_price_fields` and converts the Django `ValidationError` with `serializers.ValidationError(exc.message_dict)`.

**Services:**

- **Create.** `create_price` (hook point `"catalog.create_price"`) locks the organization row and re-checks the caller as admin. It re-reads the product in the organization; a product deleted in between gets `{"product": ["Invalid pk \"<id>\" - object does not exist."]}`. It writes no audit row. Its 409 body is `"The organization is being changed by another request. Try again."`.
- **PATCH.** `PriceViewSet.partial_update` is overridden. It calls `get_object()` and passes the raw `request.data` to `update_price` (hook point `"catalog.update_price"`). The service:
  1. locks the price row with `lock_row(Price, pk)`, re-checks the caller and re-reads the price;
  2. parses `active` with DRF `BooleanField`;
  3. compares every other sent field among `product`, `currency`, `unit_amount`, `type`, `interval` and `interval_count` with the fresh read: `currency` after `normalize_currency`, `unit_amount` after `int()`, and `product` as an `int` against `price.product_id`, with no lookup. A value that fails to parse counts as a change.
  4. raises `BadRequest("A price cannot be changed after creation; only active can be set to false.")` if any of those fields differs, or if `active` is `true`;
  5. otherwise, when `active` goes from `true` to `false`, saves `update_fields=["active"]` and records `price.deactivated` from `active` to `inactive` with `PriceSerializer(p).data`.

  Its 409 body is `"The price is being changed by another request. Try again."`. Keys not listed above, such as `id`, are ignored.

Acceptance criteria (`tests/catalog/test_prices.py`, `tests/catalog/test_prices_concurrency.py`, `tests/test_tenant_access.py`):

- **Create:**
  - `{"product": <id>, "currency": "usd", "unit_amount": 1999, "type": "one_off"}` gets 201 with `currency` `"USD"`, `interval` null, `interval_count` null and `active` true.
  - A recurring EUR 500 monthly price with `interval_count` 1 gets 201 with those values.
  - Currency `"US1"` or `"USDX"` gets 400 `{"currency": ["Currency must be a 3-letter code."]}`.
  - `unit_amount` `"10.5"` gets 400 `{"unit_amount": ["A valid integer is required."]}`, and `-1` gets 400 `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`.
  - A recurring price with no interval gets 400 `{"interval": ["Required for recurring prices."]}`.
  - `interval_count` 0 gets 400 `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`.
  - A one-off price with `"month"` gets 400 `{"interval": ["Must be empty for one-off prices."]}`.
  - A `beta` product id from a user who is an admin of both organizations gets 400 `{"product": ["Invalid pk \"<id>\" - object does not exist."]}`, and no price is created.
  - A member's POST gets 403.
- **PATCH:**
  - `{"active": false}` gets 200.
  - `{"unit_amount": 2500}`, `{"unit_amount": -1}`, `{"currency": "US1"}`, `{"interval_count": 0}`, `{"active": true}` on an inactive price, and `{"product": X}` each get 400 `{"detail": "A price cannot be changed after creation; only active can be set to false."}`. X covers another `acme` product, a `beta` product and an unknown id. In every case the price is unchanged.
  - `{"currency": "usd", "unit_amount": 1999, "active": false}` on a stored USD 1999 price gets 200 with `active` false.
  - `DELETE` from an owner and `PUT` from an admin each get 405. A member's `DELETE` gets 403. The price still exists.
- **Audit:**
  - Deactivating writes exactly one `price.deactivated` row from `active` to `inactive`.
  - Deactivating an active product and then an active price writes exactly one `product.deactivated` row and one `price.deactivated` row.
  - A member creating and renaming a customer, an admin creating a product and a price, and an admin's refused `{"unit_amount": 2500}` together leave the AuditLog count unchanged.
  - Deactivating a product leaves its prices `active`.
- **Fresh-read recheck.** A hook lowers the admin to `member` before price create or before `PATCH {"active": false}`. Each gets 403, and nothing changes.
- **Lock conflicts.** With `lock_row` raising `OperationalError("database is locked")`, create gets 409 with the organization body and PATCH gets 409 with the price body. The count, `active` and the AuditLog count are unchanged.
- **Concurrency.** `run_scenario("catalog.price_deactivate_twice", tmp_path)` gives two 200s, no 500, and exactly one `price.deactivated` row.
- **Model protection.** `product.delete()` on a product with a price raises `ProtectedError`. The product and the price remain.
- **Tenant-access sweep, price rows** (`tests/test_tenant_access.py`):
  - `/api/orgs/acme/prices/` resolves through `django.urls.resolve` with `kwargs["org_slug"] == "acme"`.
  - A non-member of `acme` gets 404 `{"detail": "Not found."}` on `/api/orgs/acme/prices/` and on `/api/orgs/acme/prices/<id>/` of an `acme` price. A member of `acme` gets the same for `/api/orgs/no-such-org/prices/`.
  - A viewer gets 200 on `GET /prices/`, and 403 on a valid POST to prices, with no price created.
  - The prices list, called by a viewer, has the keys `count`, `next`, `previous` and `results`.
  - `make_price()`, called with no arguments, returns a saved instance that is one-off, USD, 1000.

Exercise: `uv run pytest -q tests/catalog tests/test_tenant_access.py`. Then, with an admin token, POST a price with `"currency": "usd"`, try `PATCH {"unit_amount": 2500}` (400), and then `PATCH {"active": false}` (200).

Interfaces:
- Produces: `catalog.models.Price(organization: ForeignKey("tenancy.Organization", on_delete=PROTECT, related_name="prices"), product: ForeignKey("catalog.Product", on_delete=PROTECT, related_name="prices"), currency: CharField(max_length=3), unit_amount: PositiveIntegerField(), type: CharField(max_length=10, choices=[("one_off", "One-off"), ("recurring", "Recurring")]), interval: CharField(max_length=5, choices=[("month", "Month"), ("year", "Year")], null=True, blank=True), interval_count: PositiveSmallIntegerField(null=True, blank=True), active: BooleanField(default=True))` with `CheckConstraint(name="price_interval_matches_type")`
- Produces: `tenancy.fields.TenantPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField)` used as `TenantPrimaryKeyRelatedField(queryset=Model.objects.all())`; `get_queryset()` returns `super().get_queryset().filter(organization=self.context["organization"])`
- Produces: `catalog.validation.normalize_currency(value: str) -> str` (raises `django.core.exceptions.ValidationError("Currency must be a 3-letter code.")` unless `re.fullmatch(r"[A-Za-z]{3}", value)`; returns `value.upper()`)
- Produces: `catalog.validation.validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None` (raises `django.core.exceptions.ValidationError({"interval": ["Required for recurring prices."]})`, `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`, `{"interval": ["Must be empty for one-off prices."]}` or `{"interval_count": ["Must be empty for one-off prices."]}`)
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

Satisfies: catalog ("Price creation and validation"; "A price can only be deactivated after creation"); tenant-access ("Tenant router under /api/orgs/<org_slug>/"; "Non-members and unknown slugs get the same 404" › Cross-organization 404 on every viewset of this component; "Tenant querysets are filtered by the organization" › Related id of another organization in a body, write-once `product` rule; "Viewer reads this component's tenant data"); api-platform-settings ("Page-number pagination at 50 per page" › Every list endpoint of this component is paginated; "SQLite stays the database" › Caller's role is re-checked on the fresh read (price create and PATCH)); audit-log ("Other audited changes of this component" › Deactivations write one row each, Unaudited and refused changes write nothing); migrations-and-checks ("Pytest configuration unchanged" › Factories are plain functions); operator-admin ("Referenced records cannot be deleted", the product-with-price case)

## 8. Operator admin: unscoped registrations with price immutability and audited membership edits

Django admin registers all six models with no tenant scoping, for staff and superusers only. The rules are:

- prices stay immutable and cannot be deleted;
- the audit log is view-only;
- `organization`, and `user` on memberships, are fixed once a row is saved;
- membership adds, role changes and deletes made in admin, including through the Organization inline, each write one audit row with the staff user as actor.

The registrations, by file:

- **`tenancy/admin.py`**
  - `OrganizationAdmin` uses `get_fields(request, obj)`, returning `("name", "slug")` on add and `("name", "slug", "payment_terms_days")` on change, so an add with only name and slug stores 30. Its inlines are `[MembershipInline]`. `MembershipInline` is a `TabularInline` whose form disables `user` when `instance.pk` is set.
  - `MembershipAdmin` has `get_readonly_fields` returning `("organization", "user")` on change.
  - Admin audit hooks:
    - `MembershipAdmin.save_model` records `membership.created`, or `membership.updated` only when the role changed from the stored value.
    - `MembershipAdmin.delete_model` and `delete_queryset` record `membership.deleted`, with data and `object_id` captured before the delete.
    - `OrganizationAdmin.save_formset` handles new, changed and `formset.deleted_objects` rows the same way.
    - All of them use `MembershipSerializer(...).data` and `actor=request.user`. They run inside the admin's own `transaction.atomic`.
- **`customers/admin.py`.** `CustomerAdmin` makes `organization` read-only on change.
- **`catalog/admin.py`**
  - `ProductAdmin` makes `organization` read-only on change.
  - `PriceAdmin`:
    - On change, every field except `active` is read-only.
    - The change form's `clean()` refuses a change of `active` from `False` to `True` with the form error `"A price cannot be changed after creation; only active can be set to false."`.
    - `has_delete_permission` returns `False` and `get_actions` drops `delete_selected`.
    - The add form's `clean()` calls `validate_price_fields` and `normalize_currency`. It refuses a product whose `organization_id` differs from the chosen organization, with the error `Invalid pk "<id>" - object does not exist.` on `product`.
- **`audit/admin.py`.** `AuditLogAdmin` returns `False` from `has_add_permission`, `has_change_permission` and `has_delete_permission`, and drops `delete_selected`.

Acceptance criteria (`tests/test_admin.py`, with a superuser logged in through `client.force_login` or `/admin/login/`):

- **Registration and access:**
  - The changelist of each of the six models gets 200.
  - The Customer changelist lists customers of both `acme` and `beta`.
  - A user with `is_staff=False` is refused at `/admin/login/`, and `GET /admin/` redirects to `/admin/login/`.
- **Organizations:**
  - The Organization add form with name "Acme", slug "acme" and an empty inline management form creates `acme` with `payment_terms_days` 30.
  - An add with one inline row for user U as `owner` lets U get 200 from both `GET /api/orgs/acme/` and `PATCH {"payment_terms_days": 14}` with their token, and the membership list shows U as `owner`.
  - The delete confirmation for `acme`, which has customers and memberships, leaves the organization, its customers and its memberships in place.
- **Membership audit.** The test runs this sequence:
  1. Add `acme` with an inline owner row for U.
  2. Add V as `viewer` on the Membership add page.
  3. Change V to `member`.
  4. Save V's change page again with `member`.
  5. Delete V's membership.

  Afterwards exactly these rows exist:
  - one `membership.created` row each for U and V, with the superuser as actor;
  - one `membership.updated` row for V, from `viewer` to `member`; the second save wrote none;
  - one `membership.deleted` row with `object_id` equal to V's former id, from `member` to `None`.
- **Prices:**
  - Posting the change form of an active `acme` price with a different `unit_amount`, `currency`, `type`, `interval`, `interval_count`, `product` and `organization` leaves every field unchanged on a fresh read.
  - Posting with `active` off then deactivates it, with the other fields unchanged.
  - Posting with `active` on then shows a form error, and the price stays inactive.
  - A POST of the delete confirmation for an unreferenced price gets 403, and the price is unchanged.
  - The Price add form gets a form error for a recurring price with no `interval`, and for an `acme` price with a `beta` product. The price count is unchanged.
- **Fixed organization.** Posting the change forms of an `acme` customer, product and membership with `organization` set to `beta`, and the membership with a different `user`, leaves all three in `acme`. The membership keeps its user.
- **Audit log in admin.** `GET` on the AuditLog add page and a POST of the delete confirmation for one row each get 403. The rows are unchanged, and that row's change page gets 200.
- **System check.** `uv run pytest -q tests/test_smoke.py::test_system_check_passes` still passes with every registration.

Exercise: `uv run pytest -q tests/test_admin.py`, then the full gate:

1. `uv run ruff check .`
2. `uv run python manage.py check`
3. `uv run pytest -q`
4. `DJANGO_DB_PATH=$(mktemp -d)/e.sqlite3 uv run python manage.py migrate`
5. `uv run python manage.py makemigrations --check --dry-run`, run with the same `DJANGO_DB_PATH` value as step 4

Each must exit 0. `git diff main -- .github/workflows/ci.yml tests/test_smoke.py` must be empty, and `git diff main -- pyproject.toml` must be empty.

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
- Consumes: Block 7: `catalog.validation.validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None` (raises `django.core.exceptions.ValidationError({"interval": ["Required for recurring prices."]})`, `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`, `{"interval": ["Must be empty for one-off prices."]}` or `{"interval_count": ["Must be empty for one-off prices."]}`)
- Consumes: Block 1: `tests.factories.make_user(username: str | None = None, password: str = "pw", **kw) -> User`
- Consumes: Block 1: `tests.factories.make_org(name: str | None = None, slug: str | None = None, **kw) -> Organization`
- Consumes: Block 7: `tests.factories.make_price(product: Product | None = None, **kw) -> Price` (defaults: `currency="USD"`, `unit_amount=1000`, `type="one_off"`)
- Consumes: Block 1: `tests.api.client_for(user) -> rest_framework.test.APIClient`

Satisfies: operator-admin ("Every model of this component is registered in Django admin, unscoped", all scenarios: Superuser sees every changelist, Admin is not tenant-scoped, Non-staff user is kept out, Organization created in admin, First owner added in admin, Membership changes in admin are audited, Price is immutable in admin, Price cannot be deleted in admin, Price added in admin follows the creation rules, Organization is fixed on admin change pages, Admin delete of a referenced organization is refused, Audit log is read-only in admin); memberships ("Membership changes write audit rows", admin-made changes); migrations-and-checks ("System check stays clean at WARNING", "No new runtime dependency", "Pytest configuration unchanged", "Migrations stay excluded from ruff", "Fresh clone passes every check")