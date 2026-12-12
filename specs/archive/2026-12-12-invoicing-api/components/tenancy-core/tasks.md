## 1. Token login reaches organization settings (walking skeleton)

**What it delivers.** The API becomes token-only and JSON-only, with one tenant endpoint. The block adds `rest_framework.authtoken` and the `tenancy` app (Organization, Membership, Role, the four slug migrations), plus the base viewset and permission that every later viewset uses. The organization and caller membership are resolved from `<org_slug>`. Order of responses: anonymous gets 401, then non-member or unknown slug gets 404 `{"detail": "Not found."}`, then the role check runs. `POST /api/auth/token/` and `GET /api/orgs/<slug>/` are added.

**How to exercise it.** Create a membership for a user, post their credentials to `/api/auth/token/`, then send `GET /api/orgs/<slug>/` with `Authorization: Token <key>` and get the settings as JSON.

**Build:**
- `config/settings.py`:
  - Append `"rest_framework.authtoken"` and `"tenancy"` to `INSTALLED_APPS`, after `"django_filters"`.
  - Replace `REST_FRAMEWORK` with exactly these keys:
    - `"DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"]`
    - `"DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"]`
    - `"DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"]`
    - `"DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]`
    - `"DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination"`
    - `"PAGE_SIZE": 50`
    - `"TEST_REQUEST_DEFAULT_FORMAT": "json"`
- `config/urls.py`:
  - `tenant_router = SimpleRouter()`, with no registrations yet.
  - `path("api/auth/token/", obtain_auth_token, name="auth-token")`, using `rest_framework.authtoken.views.obtain_auth_token`.
  - `path("api/orgs/<slug:org_slug>/", organization_settings, name="org-settings")`, where `organization_settings = OrganizationViewSet.as_view({"get": "retrieve"})`.
  - `path("api/orgs/<slug:org_slug>/", include(tenant_router.urls))`, placed after the settings route.
  - `admin/` and `api/health/` stay as they are.
- `tenancy/roles.py`: `Role`, `ROLE_RANK` and `role_at_least`.
- `tenancy/models.py`:
  - `Organization`:
    - `name = CharField(max_length=200)`
    - `slug = SlugField(max_length=50, unique=True)`
    - `payment_terms_days = PositiveIntegerField(default=30)`, with `CheckConstraint(condition=Q(payment_terms_days__gte=0), name="organization_payment_terms_days_gte_0")`
    - `created_at = DateTimeField(auto_now_add=True)`
  - `Membership`:
    - `user`: FK to `settings.AUTH_USER_MODEL`, `on_delete=PROTECT`
    - `organization`: FK to `"tenancy.Organization"`, `on_delete=PROTECT`, `related_name="memberships"`
    - `role = CharField(max_length=10, choices=Role.choices)`
    - `UniqueConstraint(fields=["user", "organization"], name="membership_unique_user_org")`
  - Both models define `__str__`.
- `tenancy/migrations/`:
  - `0001_initial`: Organization without `slug`, plus Membership.
  - `0002_organization_slug_nullable`: `slug` nullable. The model state carries `# noqa: DJ001`.
  - `0003_fill_organization_slug`: `RunPython(forward, reverse)` using `apps.get_model("tenancy", "Organization")`.
    - `forward` walks `order_by("id")`. It sets `slugify(name) or "org"` and adds `-2`, `-3`, … against the slugs already used.
    - `reverse` sets `slug=None` on every row.
  - `0004_organization_slug_unique`: makes `slug` non-null and unique.
- `tenancy/permissions.py`: `TenantRolePermission.has_permission`.
  1. Unauthenticated → `False`, so DRF answers 401 with `WWW-Authenticate: Token`.
  2. Otherwise call `view.resolve_tenant()`.
  3. Then return `role_at_least(view.membership.role, view.required_role())`.
- `tenancy/viewsets.py`:
  - `TenantViewSetMixin.resolve_tenant()`:
    - Reads `Organization` by `self.kwargs["org_slug"]` and the caller's `Membership`.
    - Either missing → `NotFound()`.
    - It caches the result, so it runs once per request.
  - `required_role()`, checked in this order:
    1. `self.action in min_roles` → that value.
    2. `self.action is None` (method not offered) → `write_min_role()`.
    3. Safe method → `"viewer"`.
    4. Anything else → `"owner"`.
  - `write_min_role()`:
    - The lowest rank of `min_roles.get(a, "owner")` over the unsafe actions the class defines: `create`, `update`, `partial_update`, `destroy`, and extra actions with unsafe methods.
    - If the class defines none, the lowest of `min_roles.get(a, "viewer")` over `list` and `retrieve`.
  - `get_object()` catches `Http404` and raises `NotFound()`.
  - `get_serializer_context()` adds `"organization": self.organization`.
- `tenancy/views.py`: `OrganizationViewSet(TenantGenericViewSet)` with `min_roles = {}`. `get_object()` returns `self.organization`, and `retrieve` returns `OrganizationSerializer`.
- `tests/factories.py`: `make_user`, `make_org`, `make_membership`. Each saves one row. Missing parents are built, and default names and slugs come from a counter.
- `tests/api.py`: `client_for`.

**Acceptance criteria.** Tests in `tests/test_settings.py`, `tests/test_auth.py`, `tests/test_organization_settings.py`, `tests/test_tenancy_models.py` and `tests/test_migrations.py`.

*Settings*
- These `settings.REST_FRAMEWORK` keys hold exactly:
  - `DEFAULT_AUTHENTICATION_CLASSES == ["rest_framework.authentication.TokenAuthentication"]`
  - `DEFAULT_RENDERER_CLASSES == ["rest_framework.renderers.JSONRenderer"]`
  - `DEFAULT_PERMISSION_CLASSES == ["rest_framework.permissions.IsAuthenticated"]`
  - `DEFAULT_FILTER_BACKENDS == ["django_filters.rest_framework.DjangoFilterBackend"]`
  - `DEFAULT_PAGINATION_CLASS == "rest_framework.pagination.PageNumberPagination"`
  - `PAGE_SIZE == 50`
- `settings.MIDDLEWARE` equals the seven-entry list on `main`.
- `settings.AUTH_USER_MODEL == "auth.User"`.
- `DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"`.
- A subprocess that loads `config.settings` with `DJANGO_DB_PATH=<tmp file>` reports that path as `DATABASES["default"]["NAME"]`.

*Token login*
- The response is 200 `{"token": key}`, and `key` equals the user's `Token` row. A second login returns the same key.
- A wrong password, an unknown username and an inactive user each get 400 `{"non_field_errors": ["Unable to log in with provided credentials."]}`.
- Posting only `username` gets 400 `{"password": ["This field is required."]}`.
- `GET /api/auth/token/` gets 405 `{"detail": "Method \"GET\" not allowed."}`.
- `Authorization: Token notarealkey` gets 401 `{"detail": "Invalid token."}`.
- After `createsuperuser --noinput` with `DJANGO_SUPERUSER_PASSWORD` set, that user can log in and gets 200 with a token.
- Posting `{"username": "new", "password": "pw"}` to `/api/auth/register/`, `/api/users/` and `/api/signup/` gets 404 each time, and the User count is unchanged.

*Authentication and rendering*
- An admin session cookie alone, from a superuser who is a member, gets 401 `{"detail": "Authentication credentials were not provided."}` with `WWW-Authenticate: Token`.
- A valid HTTP Basic header alone gets 401 with the same body.
- An anonymous `GET /api/orgs/<slug>/` gets 401.
- A browser `Accept` header gets 200 with `Content-Type: application/json`.
- `Accept: text/html` gets 406 `{"detail": "Could not satisfy the request Accept header."}` as JSON, and the body has no `<html`.
- A superuser can still post `/admin/login/` and then get 200 on `GET /admin/`.
- `GET /api/health/` still gets 200 `{"status": "ok"}` as `application/json`.

*Organization settings and tenant access*
- A viewer gets 200 with keys `name`, `slug` and `payment_terms_days`, holding the stored values.
- An organization created without `payment_terms_days` reads 30.
- A member of `beta` only who sends `GET /api/orgs/acme/` gets 404 `{"detail": "Not found."}`.
- A member of `acme` who sends `GET /api/orgs/no-such-org/` gets the byte-identical 404.
- An organization with no membership gets 404 for any user.
- `POST /api/orgs/` gets 404, and no Organization is created.

*Models and migrations*
- A second `Membership` for the same user and organization raises `IntegrityError`.
- `delete()` on a user who has a membership raises `ProtectedError`, and both rows remain.
- `migrate` in a subprocess with `DJANGO_DB_PATH=<tmp>/empty.sqlite3` exits 0, and `authtoken_token` exists there.
- `makemigrations --check --dry-run`, run with a temporary `DJANGO_DB_PATH`, exits 0 and prints `No changes detected`.
- Slug backfill test, using `MigrationExecutor` under `django_db(transaction=True)`:
  - Migrate to `("tenancy", "0002_organization_slug_nullable")`.
  - Insert "Acme Co", "Acme Co", "Acme-Co" and "!!!".
  - Migrate to `0003`. The slugs are `acme-co`, `acme-co-2`, `acme-co-3` and `org`.
  - Migrate back to `0002`. Every slug is null.
  - Teardown migrates to the leaf nodes.
- Two organizations with the same slug raise `IntegrityError` after all migrations.

**Interfaces:**
- Produces: `tenancy.roles.Role(models.TextChoices)` with `OWNER = "owner"`, `ADMIN = "admin"`, `MEMBER = "member"`, `VIEWER = "viewer"`
- Produces: `tenancy.roles.ROLE_RANK: dict[str, int] = {"viewer": 0, "member": 1, "admin": 2, "owner": 3}`
- Produces: `tenancy.roles.role_at_least(role: str, minimum: str) -> bool`
- Produces: `tenancy.models.Organization` (`name`, `slug`, `payment_terms_days`, `created_at`)
- Produces: `tenancy.models.Membership` (`user`, `organization` with `related_name="memberships"`, `role`)
- Produces: `tenancy.permissions.TenantRolePermission.has_permission(self, request, view) -> bool`
- Produces: `tenancy.viewsets.TenantViewSetMixin`:
  - `min_roles: dict[str, str]`
  - `resolve_tenant(self) -> None`: sets `self.organization` and `self.membership`, raises `NotFound()`
  - `required_role(self) -> str`
  - `write_min_role(self) -> str`
  - `get_object(self)`: raises `NotFound()` in place of `Http404`
  - `get_serializer_context(self) -> dict`: adds `"organization"`
- Produces: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Produces: `tenancy.serializers.OrganizationSerializer` with `Meta.fields = ("name", "slug", "payment_terms_days")`, `slug` read-only
- Produces: `tenancy.views.OrganizationViewSet(TenantGenericViewSet)`, bound as `organization_settings = OrganizationViewSet.as_view({"get": "retrieve"})`
- Produces: `config.urls.tenant_router = SimpleRouter()`, included at `api/orgs/<slug:org_slug>/`
- Produces: `POST /api/auth/token/` → 200 `{"token": "<key>"}`
- Produces: `GET /api/orgs/<slug:org_slug>/` → 200 `{"name", "slug", "payment_terms_days"}`
- Produces: `tests.factories.make_user(username=None, password="pw", **kw) -> User`
- Produces: `tests.factories.make_org(name=None, slug=None, **kw) -> Organization`
- Produces: `tests.factories.make_membership(user=None, organization=None, role="member") -> Membership`
- Produces: `tests.api.client_for(user) -> APIClient`

**Satisfies:**
- api-platform-settings: "Installed apps for the tenant foundation" (Token table exists after migrate), "Page-number pagination at 50 per page" (setting value), "Default permission stays IsAuthenticated", "Default filter backend stays DjangoFilterBackend", "Session authentication is off for the API", "HTTP Basic authentication is off for the API", "The API renders JSON only", "Middleware stays unchanged for Django admin", "SQLite stays the database" (Engine is SQLite; Path follows DJANGO_DB_PATH)
- token-auth: all requirements and scenarios
- health-endpoint: Anonymous health check; Existing smoke test is untouched and passes
- tenant-access: "Organization resolved from the slug for every tenant request"; "Non-members and unknown slugs get the same 404" (organization endpoint)
- organization-settings: Viewer reads settings; Default payment terms; No create route
- memberships: Duplicate membership is refused at the database; Organization without an owner
- operator-admin: Referenced records cannot be deleted (user with membership)
- migrations-and-checks: "Organization slug arrives in three migrations" (all scenarios); "Migrate and makemigrations checks run in pytest; CI file unchanged" (Migrate on an empty file; Models and migrations agree)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 2. Owner changes organization settings under the write lock, with an audit row

**What it delivers.** `PATCH /api/orgs/<slug>/` lets an owner change `name` and `payment_terms_days`. It is the first guarded change, so this block builds the shared machinery every later write uses:
- the lock-then-re-read pattern (`lock_row`, `recheck_caller`, the `before_transaction` hook seam);
- the 409 lock-conflict conversion;
- the role-default rules for undeclared and not-offered methods;
- the `audit` app with `AuditLog` and `record_event`;
- the file-based concurrency test harness.

A change writes one `organization.updated` row. A PATCH that changes nothing writes no row.

**How to exercise it.** An owner sends a PATCH and then a GET and sees the new values. `AuditLog.objects.filter(action="organization.updated")` has one row.

**Build:**
- `config/settings.py`: append `"audit"` after `"tenancy"`.
- `tenancy/exceptions.py`:
  - `Conflict(APIException)`: `status_code = 409`, `default_code = "conflict"`.
  - `BadRequest(APIException)`: `status_code = 400`.
- `tenancy/locking.py`:
  - `lock_row` runs `model.objects.filter(pk=pk).update(**{model._meta.pk.attname: F(model._meta.pk.attname)})`.
  - `is_database_locked` returns `isinstance(exc, OperationalError) and "database is locked" in str(exc)`.
  - `api_lock_conflict(detail)` re-raises only locked-database errors, as `Conflict(detail)`.
- `tenancy/guard.py`: `recheck_caller` re-reads the caller's `Membership` with `select_for_update()`. No row → `NotFound()`. Rank too low → `PermissionDenied()`.
- `tenancy/hooks.py`: `before_transaction` is a no-op. Services call it as `hooks.before_transaction(...)` through `from tenancy import hooks`.
- `tenancy/viewsets.py`: add `PatchUpdateMixin`, which defines only `partial_update`. It validates with `partial=True` and calls `perform_update`.
- `audit/` package:
  - `AuditLog` fields:
    - `organization`: FK `"tenancy.Organization"`, PROTECT
    - `actor`: FK `AUTH_USER_MODEL`, PROTECT, `null=True`
    - `action = CharField(max_length=64)`
    - `object_type = CharField(max_length=64)`
    - `object_id = PositiveBigIntegerField()`
    - `from_state` and `to_state`: nullable `CharField(max_length=64)`, `# noqa: DJ001`
    - `data = JSONField()`
    - `created_at = DateTimeField(auto_now_add=True)`
  - `AuditLog` also has an index on `(organization, object_type, object_id)`, `ordering = ("-created_at", "-id")` and `__str__`.
  - `audit/migrations/0001_initial`.
  - `audit/services.py`: `record_event` normalizes `data` with `json.loads(JSONRenderer().render(data))`. It sets `object_type = obj._meta.model_name` and `object_id = object_id or obj.pk`.
- `tenancy/services.py`: `update_settings` runs these steps:
  1. `hooks.before_transaction("tenancy.update_settings", organization_id=organization.pk)`.
  2. `transaction.atomic()`.
  3. `locking.lock_row(Organization, organization.pk)`.
  4. `recheck_caller(..., min_role="owner")`.
  5. Re-read the organization.
  6. Save only the changed fields, using `update_fields`.
  7. If `name` or `payment_terms_days` changed, `record_event(..., "organization.updated", org, None, None, OrganizationSerializer(org).data)`.
- `tenancy/views.py`: `OrganizationViewSet` gains `PatchUpdateMixin` and `min_roles = {"partial_update": "owner"}`. The settings route becomes `as_view({"get": "retrieve", "patch": "partial_update"})`. The view wraps the service call in `locking.api_lock_conflict("The organization is being changed by another request. Try again.")`.
- Concurrency harness:
  - `tests/concurrency.py`: `run_scenario`. It starts `sys.executable -m tests.concurrent_runner <app>.<scenario> '<json params>'` with `DJANGO_DB_PATH=<tmp_path>/db.sqlite3` and returns the JSON printed on the last stdout line.
  - `tests/concurrent_runner.py` runs `django.setup()`, then `call_command("migrate", verbosity=0)`, then `tests.concurrent_scenarios.<app>.<scenario>(**params)`.
  - Scenarios start two threads that meet on `threading.Barrier(2)`. Each thread uses an `APIClient` with a token, and calls `connections.close_all()` before it exits.
  - `tests/concurrent_scenarios/__init__.py` and `tests/concurrent_scenarios/tenancy.py`, with scenario `identical_settings_patch`.
- `tests/urls_role_defaults.py`: a test-only `RoleDefaultsViewSet(TenantGenericViewSet)` with no `min_roles`.
  - `list` returns `Response({"ok": True})`.
  - `create` returns `Response({}, status=201)`.
  - It is routed at `api/orgs/<slug:org_slug>/role-defaults/`.

**Acceptance criteria.** Tests in `tests/test_organization_settings.py`, `tests/test_role_defaults.py` and `tests/test_audit_record_event.py`.

*Settings PATCH*
- An owner sends `{"name": "Acme Ltd", "payment_terms_days": 14}` and gets 200 with those values. A later GET shows the same values.
- An admin sends `{"payment_terms_days": 14}` and gets 403 `{"detail": "You do not have permission to perform this action."}`. The value is unchanged.
- `{"payment_terms_days": -1}` gets 400 `{"payment_terms_days": ["Ensure this value is greater than or equal to 0."]}`.
- `{"payment_terms_days": 0}` gets 200.
- `{"slug": "other", "name": "Acme 2"}` gets 200 with `slug` "acme". `GET /api/orgs/other/` then gets 404.
- A viewer's PATCH gets 403, and nothing changes.

*Methods not offered*
- An owner's `DELETE /api/orgs/acme/` gets 405 `{"detail": "Method \"DELETE\" not allowed."}`.
- An owner's `PUT` gets 405 `{"detail": "Method \"PUT\" not allowed."}`.
- An admin's DELETE gets 403. The organization still exists.

*Role defaults* (`@pytest.mark.urls("tests.urls_role_defaults")`)
- An admin's POST gets 403, and an owner's POST gets 201.
- A viewer's GET gets 200.

*Audit rows*
- An owner's PATCH from 30 to 14 writes exactly one `organization.updated` row:
  - actor is the owner;
  - `object_type` is `organization`;
  - from_state and to_state are null;
  - `data["payment_terms_days"] == 14`.
- A PATCH that sends the stored values writes no row.

*Fresh read, lock conflict and concurrency*
- Re-check on the fresh read: a hook on `"tenancy.update_settings"` changes the owner's role to `admin`. The response is 403, and the organization and the AuditLog count are unchanged.
- Lock conflict: with `tenancy.locking.lock_row` patched to raise `OperationalError("database is locked")`, the response is 409 `{"detail": "The organization is being changed by another request. Try again."}`. Nothing changes and no row is written.
- `run_scenario("tenancy.identical_settings_patch", tmp_path)`: two owners' threads each PATCH `{"payment_terms_days": 14}`. Both responses are 200, none is 500, and exactly one new `organization.updated` row exists. The subprocess's `DATABASES["default"]["NAME"]` is the temporary path.

*record_event*
- A call for a membership in one transaction writes one row, with `object_type` `membership` and `object_id` the membership's id.
- Raising inside the caller's `atomic()` leaves no row.
- `actor=None` saves a null actor.
- `delete()` on a user with no membership who is the actor of an audit row raises `ProtectedError`.

**Interfaces:**
- Consumes: Block 1: `tenancy.roles.role_at_least(role: str, minimum: str) -> bool`
- Consumes: Block 1: `tenancy.models.Organization` (`name`, `slug`, `payment_terms_days`, `created_at`)
- Consumes: Block 1: `tenancy.models.Membership` (`user`, `organization` with `related_name="memberships"`, `role`)
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `tenancy.serializers.OrganizationSerializer` with `Meta.fields = ("name", "slug", "payment_terms_days")`, `slug` read-only
- Consumes: Block 1: `tenancy.views.OrganizationViewSet(TenantGenericViewSet)`, bound as `organization_settings = OrganizationViewSet.as_view({"get": "retrieve"})`
- Consumes: Block 1: `tests.factories.make_user(username=None, password="pw", **kw) -> User`
- Consumes: Block 1: `tests.factories.make_org(name=None, slug=None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user=None, organization=None, role="member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> APIClient`
- Produces: `tenancy.exceptions.Conflict(APIException)` (`status_code = 409`, `default_code = "conflict"`)
- Produces: `tenancy.exceptions.BadRequest(APIException)` (`status_code = 400`)
- Produces: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Produces: `tenancy.locking.is_database_locked(exc: BaseException) -> bool`
- Produces: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Produces: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Produces: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Produces: `tenancy.viewsets.PatchUpdateMixin` (defines `partial_update` only)
- Produces: `audit.models.AuditLog` (`organization`, `actor`, `action`, `object_type`, `object_id`, `from_state`, `to_state`, `data`, `created_at`)
- Produces: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Produces: `tenancy.services.update_settings(*, organization, actor, data) -> Organization`
- Produces: `PATCH /api/orgs/<slug:org_slug>/` (owner only)
- Produces: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`

**Satisfies:**
- organization-settings: "Only the owner changes settings" (all scenarios); "Slug cannot be changed through the API"; "No API endpoint creates, replaces or deletes an organization" (Delete is not allowed; PUT is not allowed; Admin delete is refused with 403)
- api-platform-settings: "SQLite stays the database" (Caller's role is re-checked on the fresh read, settings PATCH part; Concurrency tests use a file-based database)
- tenant-access: "Role ranks and per-action minimum role" (Undeclared unsafe action falls back to owner; Undeclared read falls back to viewer); "Viewer reads this component's tenant data" (Viewer writes are refused, organization PATCH part)
- audit-log: "AuditLog model"; "record_event helper" (One row written; Caller rollback removes the row); "Other audited changes of this component" (Settings change writes one row)
- operator-admin: Referenced records cannot be deleted (user who is the actor of an audit row)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 3. Admins add members by username

**What it delivers.** This block adds `GET`/`POST /api/orgs/<slug>/memberships/` and `GET /memberships/<id>/`.
- Every member can list memberships, each as `id`, `username` and `role`.
- An admin or owner adds an existing user by username, and the membership takes effect at once.
- The create runs the guarded pattern and checks, in order: caller still a member, caller role, user exists, admin scope, already a member.
- It writes `membership.created` in the same transaction.

**How to exercise it.** An admin posts `{"username": "<u>", "role": "member"}` and gets 201. User `<u>` then gets 200 on `GET /api/orgs/<slug>/` with their token.

**Build:**
- `tenancy/serializers.py`:
  - `MembershipSerializer`: `Meta.fields = ("id", "username", "role")`, where `username = CharField(source="user.username", read_only=True)`.
  - `MembershipCreateSerializer`: `username = CharField()`, `role = ChoiceField(choices=Role.choices)`. It does no database lookup.
- `tenancy/roles.py`: add `may_manage_membership(caller_role: str, *roles: str | None) -> bool`. It is the one membership-scope rule, and create, update and delete all call it. It returns `True` when `role_at_least(caller_role, Role.OWNER)`. Otherwise it returns `True` only when `role_at_least(caller_role, Role.ADMIN)` and `not role_at_least(r, Role.ADMIN)` holds for every `r` in `roles` that is not `None`. It spells out no role string: every comparison goes through `Role`, `ROLE_RANK` and `role_at_least`.
- `tenancy/services.py`: `audit_membership_created(membership, actor) -> AuditLog` calls `audit_services.record_event(membership.organization, actor, "membership.created", membership, None, membership.role, MembershipSerializer(membership).data)` in the caller's transaction. It is the only code that writes this row. The API service and the admin hooks (Block 10) both call it.
- `tenancy/services.py`: `create_membership` runs these steps:
  1. `hooks.before_transaction("tenancy.create_membership", organization_id=organization.pk, username=username)`.
  2. `atomic()`.
  3. `lock_row(Organization, organization.pk)`.
  4. `recheck_caller(min_role="admin")`.
  5. Re-read the user by username. Missing → `ValidationError({"username": ["No user with this username."]})`.
  6. Read the existing membership, if any.
  7. Admin scope: if `may_manage_membership(caller.role, role, existing.role if existing else None)` is false → `PermissionDenied()`. Here `caller` is the membership that `recheck_caller` returned.
  8. Existing membership → `ValidationError({"username": ["This user is already a member of this organization."]})`.
  9. Create the membership.
  10. `audit_membership_created(m, actor)`.
- `tenancy/views.py`: `MembershipViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin"}`;
  - queryset `Membership.objects.filter(organization=self.organization).select_related("user").order_by("id")`;
  - create returns 201 with `MembershipSerializer`, wrapped in `api_lock_conflict("The organization is being changed by another request. Try again.")`.
- `config/urls.py`: `tenant_router.register("memberships", MembershipViewSet, basename="memberships")`.

**Acceptance criteria.** Tests in `tests/test_memberships_create.py`.

*Listing*
- In an organization with an owner, an admin and a viewer, a viewer's list gets 200 with `count` 3. Each result has `id`, `username` and `role`, and the body has `count`, `next`, `previous` and `results`.

*Adding*
- An admin adds a `member` and gets 201. The added user's `GET /api/orgs/<slug>/` then gets 200.
- An owner adds an `admin` and gets 201.

*Refusals*
- `{"username": "nobody", "role": "member"}` gets 400 `{"username": ["No user with this username."]}`.
- An admin's `{"username": "nobody", "role": "admin"}` gets the same 400.
- An existing member's username gets 400 `{"username": ["This user is already a member of this organization."]}`. The role is unchanged.
- `{"role": "boss"}` gets 400 `{"role": ["\"boss\" is not a valid choice."]}`.
- A member's POST gets 403.
- An admin's POST of a new user with role `admin` gets 403, and no membership is created.
- An admin's POST of an existing member's username with role `admin` gets 403.
- An admin's POST of another admin's username with role `member`, and of an owner's username with role `viewer`, gets 403. Roles and the AuditLog count are unchanged.
- An owner's POST of an existing admin's username with role `member` gets 400 already-a-member. The role is still `admin`.

*Fresh read, lock conflict and rollback*
- A hook on `"tenancy.create_membership"` deletes the named user. The response is 400 `No user with this username.`, nothing is created and no row is written.
- With `lock_row` patched to raise `OperationalError("database is locked")`, a POST gets 409 `{"detail": "The organization is being changed by another request. Try again."}`.
- With `audit.services.record_event` patched to raise, an admin's add leaves no new Membership and no new AuditLog row.

*Audit*
- An add writes exactly one row:
  - action `membership.created`;
  - actor the admin;
  - `object_type` `membership`;
  - `object_id` the new id;
  - from_state null and to_state `member`.

*Tenant access*
- A non-member gets 404 on the list.
- A member sends `GET /memberships/<id>/` with an id that no row has, and gets 404 `{"detail": "Not found."}`.

*Scope helper*
- `may_manage_membership(Role.OWNER, Role.OWNER, Role.ADMIN)` is true.
- `may_manage_membership(Role.ADMIN, Role.MEMBER, Role.VIEWER)` and `may_manage_membership(Role.ADMIN, Role.MEMBER, None)` are true.
- `may_manage_membership(Role.ADMIN, Role.ADMIN)`, `may_manage_membership(Role.ADMIN, Role.MEMBER, Role.OWNER)` and `may_manage_membership(Role.MEMBER, Role.VIEWER)` are false.

**Interfaces:**
- Consumes: Block 1: `tenancy.roles.Role(models.TextChoices)` with `OWNER = "owner"`, `ADMIN = "admin"`, `MEMBER = "member"`, `VIEWER = "viewer"`
- Consumes: Block 1: `tenancy.models.Membership` (`user`, `organization` with `related_name="memberships"`, `role`)
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `config.urls.tenant_router = SimpleRouter()`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 1: `tenancy.roles.role_at_least(role: str, minimum: str) -> bool`
- Produces: `tenancy.roles.may_manage_membership(caller_role: str, *roles: str | None) -> bool`
- Produces: `tenancy.services.audit_membership_created(membership, actor) -> AuditLog`
- Produces: `tenancy.serializers.MembershipSerializer` with `Meta.fields = ("id", "username", "role")`
- Produces: `tenancy.services.create_membership(*, organization, actor, username: str, role: str) -> Membership`
- Produces: `tenancy.views.MembershipViewSet`, registered as `tenant_router.register("memberships", MembershipViewSet, basename="memberships")`
- Produces: `GET /api/orgs/<slug:org_slug>/memberships/`, `POST /api/orgs/<slug:org_slug>/memberships/` and `GET /api/orgs/<slug:org_slug>/memberships/<pk>/`

**Satisfies:**
- memberships: "Every member lists memberships"; "Add a member by existing username" (all scenarios); "Admins manage only members and viewers" (Admin cannot add an admin); "Owners manage every role" (Owner adds an admin); "Membership changes write audit rows" (Add writes one row; Audit failure rolls back the change); "The organization keeps at least one owner" (Write lock not taken in time, POST part)
- tenant-access: "Tenant querysets are filtered by the organization" (Unknown id in the caller's own organization, memberships part)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 4. Membership role changes and removals keep at least one owner

**What it delivers.** This block adds `PATCH` (role only) and `DELETE` on `/memberships/<id>/`.
- Admins manage only members and viewers.
- Anyone may delete their own membership.
- Members and viewers cannot change roles.
- Nothing may lower the owner count from one to zero.
- Every change locks the organization row first and re-checks on the fresh read, in the spec's seven-step order. Two-owner races therefore resolve to 400, 404 or 403 and never 500.
- Changes write `membership.updated` and `membership.deleted`. The delete row's `object_id` and `data` are captured before the delete.

**How to exercise it.** In an organization with one owner, the owner's self-demotion PATCH gets 400. After a second owner is added, it gets 200.

**Build:**
- `tenancy/serializers.py`: `MembershipUpdateSerializer` with `role = ChoiceField(choices=Role.choices, required=False)`. `username` is not a field, so a value sent for it is ignored.
- `tenancy/services.py`, shared membership audit recorders. Each one runs in the caller's transaction and opens none. The API services and the admin hooks (Block 10) call them, and nothing else writes these rows:
  - `audit_membership_updated(membership, actor, *, old_role: str) -> AuditLog` calls `audit_services.record_event(membership.organization, actor, "membership.updated", membership, old_role, membership.role, MembershipSerializer(membership).data)`.
  - `audit_membership_deleted(membership, actor) -> AuditLog` works in this order:
    1. Capture `organization = membership.organization`, `data = MembershipSerializer(membership).data`, `pk = membership.pk` and `role = membership.role`.
    2. Call `membership.delete()`.
    3. Call `audit_services.record_event(organization, actor, "membership.deleted", membership, role, None, data, object_id=pk)`.
- `tenancy/services.py`, `update_membership`:
  1. `hooks.before_transaction("tenancy.update_membership", organization_id=..., membership_id=membership.pk)`.
  2. `atomic()`.
  3. `lock_row(Organization, organization_id)`.
  4. `recheck_caller(min_role="admin")`.
  5. Re-read the target. Missing → `NotFound()`.
  6. Scope check: if `may_manage_membership(caller.role, target.role, requested)` is false → `PermissionDenied()`. Here `caller` is the membership that `recheck_caller` returned, and `requested` defaults to the target's current role.
  7. If the requested role equals the current role, return the membership with no write and no audit row.
  8. Last-owner check: target role `Role.OWNER`, requested role not `Role.OWNER`, and `Membership.objects.filter(organization_id=..., role=Role.OWNER).count() == 1` → `BadRequest("The organization must keep at least one owner.")`.
  9. Save with `update_fields=["role"]`, then `audit_membership_updated(m, actor, old_role=old_role)`.
- `tenancy/services.py`, `delete_membership`:
  1. `hooks.before_transaction("tenancy.delete_membership", organization_id=..., membership_id=membership.pk)`.
  2. `atomic()`, then `lock_row(Organization, ...)`.
  3. `recheck_caller(min_role="viewer")`.
  4. Re-read the target. Missing → `NotFound()`.
  5. Scope check. The caller's own membership is always allowed. Otherwise, if `may_manage_membership(caller.role, target.role)` is false → `PermissionDenied()`. The helper is false for every target when the caller ranks below admin.
  6. Last-owner check: target role `Role.OWNER` and owner count (`role=Role.OWNER`) `== 1` → the same `BadRequest`.
  7. `audit_membership_deleted(m, actor)`. It captures the pre-delete data and pk, deletes the row and writes the `membership.deleted` row with `object_id=pk`.
- `tenancy/views.py`, `MembershipViewSet`:
  - adds `PatchUpdateMixin` and `DestroyModelMixin`;
  - `min_roles = {"create": "admin", "partial_update": "admin", "destroy": "viewer"}`, so the write minimum is `viewer`;
  - PATCH and DELETE are wrapped in `api_lock_conflict("The organization is being changed by another request. Try again.")`.
- `tests/sql.py`: `block_statements`. It returns the statements from the first `SAVEPOINT` or `BEGIN` up to the matching `RELEASE SAVEPOINT`, or to the end after a `BEGIN`, with savepoint and `BEGIN` lines removed.
- `tests/concurrent_scenarios/tenancy.py`: add scenarios `owners_demote_themselves`, `owners_remove_each_other`, `owners_demote_each_other` and `identical_role_change`.

**Acceptance criteria.** Tests in `tests/test_memberships_change.py`.

*Admin scope*
- An admin may:
  - change a viewer to member (200);
  - remove a viewer (204), after which the viewer is gone from the list.
- An admin is refused, with 403 `{"detail": "You do not have permission to perform this action."}`, when they:
  - PATCH a member to `admin`;
  - PATCH another admin to `member`;
  - DELETE another admin;
  - PATCH themselves to `owner`;
  - PATCH themselves to `admin` (unchanged).
  In each case roles and the AuditLog count are unchanged.

*Members and viewers*
- A member deleting a viewer gets 403, and the viewer is still listed.
- A viewer's PATCH of their own membership to `owner` gets 403. The role stays `viewer`, and no audit row is written.
- A viewer deleting their own membership gets 204. Their next `GET /api/orgs/<slug>/` gets 404 `{"detail": "Not found."}`.

*Owners and the last-owner rule*
- An owner may:
  - promote an admin to owner (200, and the list shows two owners);
  - demote themselves while another owner exists (200);
  - remove the other owner (204, leaving one owner).
- The only owner deleting their own membership, or PATCHing themselves to `admin`, gets 400 `{"detail": "The organization must keep at least one owner."}`. They stay `owner`, and the AuditLog count is unchanged.
- An organization with only an admin A and no owner allows these in order: A adds a viewer (201), removes it (204), then deletes their own membership (204). None is 400.

*Username and PUT*
- `{"username": "someone-else", "role": "viewer"}` gets 200 with the original username.
- An owner's PUT gets 405 `{"detail": "Method \"PUT\" not allowed."}`, and the role is unchanged.
- A viewer's PUT on their own membership gets 405.

*Audit rows*
- An owner changing viewer to member writes exactly one `membership.updated` row, with from_state `viewer` and to_state `member`.
- An admin removing a viewer writes one `membership.deleted` row:
  - `object_id` is the removed id;
  - from_state `viewer` and to_state null;
  - `data` equals the detail GET output captured just before the delete.
- A PATCH `{"role": "viewer"}` on a viewer, and a PATCH of only `{"username": "someone-else"}`, each get 200 and write no row.

*Lock order*
- An owner's membership PATCH is captured with `CaptureQueriesContext`. In `block_statements(ctx)`:
  - the first statement is an `UPDATE` of `"tenancy_organization"`;
  - every `SELECT` on `"tenancy_membership"` comes after it.

*Hooks*
- An owner's PATCH of a member to `admin`, with the owner changed to `viewer` in the hook, gets 403. The member is still `member`.
- An admin's PATCH of a viewer, with the viewer's membership deleted in the hook, gets 404 `{"detail": "Not found."}`. No row is written.
- An admin's DELETE of a member, with the member changed to `admin` in the hook, gets 403. The membership still exists.

*Lock conflict*
- With `lock_row` raising `OperationalError("database is locked")`, an owner's PATCH and DELETE each get 409 `{"detail": "The organization is being changed by another request. Try again."}`. The membership list and the AuditLog count are unchanged.

*Concurrency* (`run_scenario`, file database)
- Two owners each demote themselves: one gets 200 and the other gets 400 last-owner.
- Two owners remove each other: one gets 204 and the other gets 404 `{"detail": "Not found."}`.
- Two owners demote each other: one gets 200 and the other gets 403.
- In those three races, none is 500, exactly one owner remains, and exactly one new `membership.updated` or `membership.deleted` row exists.
- Two owners PATCH the same viewer to `member`: both get 200, and exactly one `membership.updated` row exists, with `viewer` → `member`.

**Interfaces:**
- Consumes: Block 1: `tenancy.roles.Role(models.TextChoices)` with `OWNER = "owner"`, `ADMIN = "admin"`, `MEMBER = "member"`, `VIEWER = "viewer"`
- Consumes: Block 1: `tenancy.models.Membership` (`user`, `organization` with `related_name="memberships"`, `role`)
- Consumes: Block 2: `tenancy.exceptions.BadRequest(APIException)` (`status_code = 400`)
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` (defines `partial_update` only)
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 3: `tenancy.serializers.MembershipSerializer` with `Meta.fields = ("id", "username", "role")`
- Consumes: Block 3: `tenancy.views.MembershipViewSet`, registered as `tenant_router.register("memberships", MembershipViewSet, basename="memberships")`
- Consumes: Block 3: `tenancy.roles.may_manage_membership(caller_role: str, *roles: str | None) -> bool`
- Produces: `tenancy.services.audit_membership_updated(membership, actor, *, old_role: str) -> AuditLog`
- Produces: `tenancy.services.audit_membership_deleted(membership, actor) -> AuditLog`
- Produces: `tenancy.services.update_membership(*, membership, actor, data) -> Membership`
- Produces: `tenancy.services.delete_membership(*, membership, actor) -> None`
- Produces: `PATCH /api/orgs/<slug:org_slug>/memberships/<pk>/` and `DELETE /api/orgs/<slug:org_slug>/memberships/<pk>/`
- Produces: `tests.sql.block_statements(ctx: CaptureQueriesContext) -> list[str]`

**Satisfies:**
- memberships: "Admins manage only members and viewers" (all except Admin cannot add an admin); "Owners manage every role" (Owner promotes an admin to owner; Owner demotes themselves when another owner exists); "Anyone may leave the organization"; "The organization keeps at least one owner" (all scenarios except Organization without an owner); "Username is fixed on an existing membership"; "Membership changes write audit rows" (Role change writes one row; Removal writes one row; PATCH that leaves the role unchanged writes no row; Refused change writes nothing)
- api-platform-settings: "SQLite stays the database" (Write lock is taken before the re-read)
- tenant-access: "Role ranks and per-action minimum role" (PUT is not offered, membership part)
- audit-log: "record_event helper" (Delete row keeps the deleted id and the state before the delete, captured-data part)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 5. Members create, edit and list customers

**What it delivers.** This block adds the `customers` app and `/api/orgs/<slug>/customers/`.
- Members and above create and PATCH customers with a required, non-blank `name` and `email`. Every member can list and retrieve.
- Email is unique per organization, ignoring case. The service enforces this on the fresh read under the organization lock, and `UniqueConstraint(Lower("email"), "organization")` backs it up.
- The list pages at 50, hides archived customers unless `?include_archived=true`, and filters by `?email=` (case-insensitive) and `?archived=`.
- This is the first list that shows pagination and cross-organization object scoping end to end.

**How to exercise it.** A member posts `{"name": "Acme Buyer", "email": "buyer@example.com"}` and gets 201. A second post with `Buyer@Example.COM` gets 400.

**Build:**
- `config/settings.py`: insert `"customers"` after `"tenancy"`, before `"audit"`.
- `customers/models.py`: `Customer`:
  - `organization`: FK `"tenancy.Organization"`, PROTECT
  - `name = CharField(max_length=200)`
  - `email = EmailField(max_length=254)`
  - `archived_at = DateTimeField(null=True, blank=True)`
  - `UniqueConstraint(Lower("email"), "organization", name="customer_email_ci_per_org")`
  - `__str__`
- `customers/migrations/0001_initial`.
- `customers/serializers.py`: `CustomerSerializer`, with `Meta.fields = ("id", "name", "email", "archived_at")` and `read_only_fields = ("id", "archived_at")`.
- `customers/services.py`:
  - `email_taken` runs `Customer.objects.filter(organization_id=..., email__iexact=email).exclude(pk=exclude_pk).exists()`. It is the clash check, and tests patch it.
  - `create_customer` and `update_customer`:
    1. Hook points `"customers.create_customer"` and `"customers.update_customer"`.
    2. `atomic()`, then `lock_row(Organization, ...)`.
    3. `recheck_caller(min_role="member")`.
    4. For update, re-read the customer. Missing → `NotFound()`.
    5. If `email_taken(...)` → `ValidationError({"email": ["A customer with this email already exists in this organization."]})`.
    6. Save inside a nested `atomic()`. An `IntegrityError` there maps to the same 400.
- `customers/filters.py`: `CustomerFilter`:
  - `email = CharFilter(field_name="email", lookup_expr="iexact")`
  - `archived = BooleanFilter(method="filter_archived")`
- `customers/views.py`: `CustomerViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "member", "partial_update": "member"}`;
  - `get_queryset` returns `Customer.objects.filter(organization=self.organization).order_by("id")`. For `list` with neither `archived` nor `include_archived=true`, it also excludes `archived_at__isnull=False`;
  - writes are wrapped in `api_lock_conflict("The organization is being changed by another request. Try again.")`.
- `config/urls.py`: `tenant_router.register("customers", CustomerViewSet, basename="customers")`.
- `tests/factories.py`: `make_customer`.

**Acceptance criteria.** Tests in `tests/test_customers.py`.

*Create and edit*
- A member's create gets 201 with `archived_at` null. A PATCH of `name` gets 200.
- `not-an-email` gets 400 `{"email": ["Enter a valid email address."]}`.
- `{}` gets 400 `{"name": ["This field is required."], "email": ["This field is required."]}`.
- A blank `email` or `name` gets 400 `["This field may not be blank."]` under that field. A PATCH `{"email": ""}` gets the same 400, and the email is unchanged.
- A PATCH `{"archived_at": "2026-01-01T00:00:00Z"}` gets 200 with `archived_at` null.
- `"organization": <beta id>` in an `acme` create gets 201, and the customer belongs to `acme`.

*Email uniqueness*
- `Buyer@Example.COM` against `buyer@example.com` gets 400 `{"email": ["A customer with this email already exists in this organization."]}`.
- A PATCH that changes another customer's email to `BUYER@example.com` gets 400 and changes nothing.
- The same email in `beta` gets 201.
- An ORM save of `BUYER@EXAMPLE.COM` raises `IntegrityError`.
- With `customers.services.email_taken` patched to return `False`, a clashing create gets the same 400, not 500, and there is still one customer with that email.

*Pagination*
- With 51 customers, page 1 has `count` 51, 50 results, a non-null `next` and a null `previous`.
- `?page=2` has 1 result, a null `next` and a non-null `previous`.
- `?page=3` gets 404 `{"detail": "Invalid page."}`.
- With 1 customer, `?page=99` gets 404 `{"detail": "Invalid page."}`.

*List filters*
- Default list: one active and one archived customer give `count` 1.
- `?include_archived=true` gives 2.
- `?archived=true` gives only the archived customer.
- `?email=BUYER@EXAMPLE.COM` finds `buyer@example.com`.
- `GET /customers/<archived id>/` gets 200.

*Tenant access*
- An anonymous list gets 401 `{"detail": "Authentication credentials were not provided."}`.
- A non-member gets 404 on GET and on POST, and nothing is created.
- `GET /api/orgs/no-such-org/customers/` gets 404.
- A member of both `acme` and `beta` requesting a `beta` customer id under `acme` gets 404 `{"detail": "Not found."}`. An unknown id gets the byte-identical body.
- A list for a member of both organizations shows only `acme` customers.
- A viewer's POST gets 403, and nothing is created.

*Methods not offered*
- A member's or owner's DELETE gets 405 `{"detail": "Method \"DELETE\" not allowed."}`, and a viewer's DELETE gets 403. The customer still exists.
- A member's PUT gets 405, and a viewer's PUT gets 403. The customer is unchanged.

*Fresh read and lock conflict*
- A hook changes the member to `viewer` before create, and before PATCH. Each gets 403, and nothing changes.
- A hook deletes the member's membership before create. The response is 404, and the customer count and the AuditLog count are unchanged.
- With `lock_row` raising `OperationalError("database is locked")`, a create and a PATCH each get 409 `{"detail": "The organization is being changed by another request. Try again."}`. Nothing changes.
- Creates and edits write no audit row.
- `delete()` on an organization that has a customer raises `ProtectedError`.

**Interfaces:**
- Consumes: Block 1: `tenancy.models.Organization` (`name`, `slug`, `payment_terms_days`, `created_at`)
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `config.urls.tenant_router = SimpleRouter()`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 1: `tests.factories.make_org(name=None, slug=None, **kw) -> Organization`
- Consumes: Block 1: `tests.factories.make_membership(user=None, organization=None, role="member") -> Membership`
- Consumes: Block 1: `tests.api.client_for(user) -> APIClient`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` (defines `partial_update` only)
- Produces: `customers.models.Customer` (`organization`, `name`, `email`, `archived_at`)
- Produces: `customers.serializers.CustomerSerializer` with `Meta.fields = ("id", "name", "email", "archived_at")`
- Produces: `customers.services.email_taken(*, organization_id: int, email: str, exclude_pk: int | None) -> bool`
- Produces: `customers.services.create_customer(*, organization, actor, data: dict) -> Customer`
- Produces: `customers.services.update_customer(*, customer, actor, data: dict) -> Customer`
- Produces: `customers.views.CustomerViewSet`, registered as `tenant_router.register("customers", CustomerViewSet, basename="customers")`
- Produces: `tests.factories.make_customer(organization=None, **kw) -> Customer`

**Satisfies:**
- customers: "Customer CRUD for members and above" (all scenarios); "Customer email is unique per organization, ignoring case" (all scenarios); "Customer list hides archived customers and filters" (all scenarios); "Archive a customer" (archived_at in PATCH is ignored)
- api-platform-settings: "Page-number pagination at 50 per page" (First page holds 50 items; Second page holds the rest; Page past the end); "Default permission stays IsAuthenticated" (Anonymous call to a tenant endpoint); "SQLite stays the database" (customer parts of Caller's role is re-checked; Caller removed before a write of this component)
- tenant-access: "Organization resolved from the slug for every tenant request"; "Non-members and unknown slugs get the same 404" (customers parts, Non-member write is also 404); "Tenant querysets are filtered by the organization" (Object of another organization through a member's own slug; Unknown id, customers part; Page past the end is not rewritten; List never mixes organizations); "Role ranks and per-action minimum role" (Role below the minimum; method-not-offered and PUT customer parts); "Server-set fields are read-only"
- operator-admin: Referenced records cannot be deleted (organization with a customer)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 6. Members archive customers

**What it delivers.** This block adds `POST /api/orgs/<slug>/customers/<id>/archive/` for members and above.
- The customer's row is locked first, then the customer is re-read.
- An archive sets `archived_at` to `timezone.now()` and writes one `customer.archived` row, with a snapshot of the customer's read output.
- Archiving twice gets 400. A lost race gets the same 400.

**How to exercise it.** Archive a customer, then the default list no longer shows it and `?include_archived=true` does.

**Build:**
- `customers/services.py`, `archive_customer`:
  1. `hooks.before_transaction("customers.archive_customer", customer_id=customer.pk)`.
  2. `atomic()`, then `lock_row(Customer, customer.pk)`.
  3. `recheck_caller(min_role="member")`.
  4. Re-read the customer. Missing → `NotFound()`.
  5. Already archived → `BadRequest("Customer is already archived.")`.
  6. Set `archived_at = timezone.now()`, using `from django.utils import timezone`, and save with `update_fields=["archived_at"]`.
  7. `record_event(..., "customer.archived", c, "active", "archived", CustomerSerializer(c).data)`.
- `customers/views.py`:
  - `@action(detail=True, methods=["post"], url_path="archive") def archive`, returning 200 with `CustomerSerializer`;
  - `min_roles["archive"] = "member"`;
  - wrapped in `api_lock_conflict("The customer is being changed by another request. Try again.")`.
- `tests/clock.py`: `freeze` patches `django.utils.timezone.now`.
- `tests/concurrent_scenarios/customers.py`: scenario `concurrent_archive`.

**Acceptance criteria.** Tests in `tests/test_customer_archive.py`.

*Archiving*
- A member archives with the clock frozen. The response is 200, and `archived_at` equals the frozen time.
- Archiving again gets 400 `{"detail": "Customer is already archived."}`, and `archived_at` is unchanged.
- A viewer gets 403, and `archived_at` stays null.

*Audit row*
- The archive writes exactly one row:
  - action `customer.archived`;
  - actor the member;
  - `object_type` `customer`;
  - `object_id` the customer's id;
  - `active` → `archived`.
- After a later rename, the row's `data` still equals the output captured right after the archive, including the old `name`.

*Fresh read, lock conflict and concurrency*
- A hook changes the member to `viewer` before the archive. The response is 403, and nothing changes.
- With `lock_row` raising `OperationalError("database is locked")`, the response is 409 `{"detail": "The customer is being changed by another request. Try again."}`. `archived_at` stays null, and no row is written.
- `run_scenario("customers.concurrent_archive", tmp_path)`: one response is 200 and the other is 400 `Customer is already archived.`. None is 500, and exactly one `customer.archived` row exists.

**Interfaces:**
- Consumes: Block 2: `tenancy.exceptions.BadRequest(APIException)` (`status_code = 400`)
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 5: `customers.models.Customer` (`organization`, `name`, `email`, `archived_at`)
- Consumes: Block 5: `customers.serializers.CustomerSerializer` with `Meta.fields = ("id", "name", "email", "archived_at")`
- Consumes: Block 5: `customers.views.CustomerViewSet`, registered as `tenant_router.register("customers", CustomerViewSet, basename="customers")`
- Consumes: Block 5: `tests.factories.make_customer(organization=None, **kw) -> Customer`
- Produces: `customers.services.archive_customer(*, customer, actor) -> Customer`
- Produces: `POST /api/orgs/<slug:org_slug>/customers/<pk>/archive/` → 200 with `CustomerSerializer` output
- Produces: `tests.clock.freeze(monkeypatch, at: datetime) -> None`

**Satisfies:**
- customers: "Archive a customer" (Member archives; Archive twice; Viewer cannot archive; Two archives at the same time; Write lock not taken in time)
- audit-log: "record_event helper" (Row keeps its snapshot); "Other audited changes of this component" (Archive writes one row)
- api-platform-settings: "SQLite stays the database" (Caller's role is re-checked on the fresh read, customer archive part)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 7. Admins manage products

**What it delivers.** This block adds the `catalog` app and `/api/orgs/<slug>/products/`.
- Admins and owners create and PATCH products (`name`, `active`, default true). Every member reads.
- Create locks the organization row. PATCH locks the product row.
- A PATCH that changes `active` writes `product.deactivated` or `product.activated`. Creating a product or renaming it writes nothing.
- With this app, `INSTALLED_APPS` and the app layering for this component are complete. `tests/test_layering.py` starts enforcing the import graph.

**How to exercise it.** An admin posts `{"name": "Hosting"}` and gets 201 with `active` true. A PATCH `{"active": false}` gets 200 and writes one audit row.

**Build:**
- `config/settings.py`: insert `"catalog"` after `"customers"`. The final order is `…, "django_filters", "rest_framework.authtoken", "tenancy", "customers", "catalog", "audit"`.
- `catalog/models.py`: `Product`:
  - `organization`: FK `"tenancy.Organization"`, PROTECT
  - `name = CharField(max_length=200)`
  - `active = BooleanField(default=True)`
  - `__str__`
- `catalog/migrations/0001_initial`.
- `catalog/serializers.py`: `ProductSerializer` with `Meta.fields = ("id", "name", "active")`.
- `catalog/services.py`:
  - `create_product`:
    1. Hook `"catalog.create_product"`.
    2. `atomic()`, `lock_row(Organization, ...)`.
    3. `recheck_caller(min_role="admin")`.
    4. Create the product.
  - `update_product`:
    1. Hook `"catalog.update_product"`.
    2. `lock_row(Product, product.pk)`.
    3. `recheck_caller(min_role="admin")`.
    4. Re-read the product. Missing → `NotFound()`.
    5. Save the changed fields.
    6. If `active` changed from true to false, `record_event(..., "product.deactivated", p, "active", "inactive", ProductSerializer(p).data)`. If it changed from false to true, record `"product.activated"` with `"inactive"` → `"active"`.
- `catalog/views.py`: `ProductViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin", "partial_update": "admin"}`;
  - `get_queryset` returns `Product.objects.filter(organization=self.organization).order_by("id")`, so a product id of another organization is not found;
  - create is wrapped in `api_lock_conflict("The organization is being changed by another request. Try again.")`;
  - PATCH is wrapped in `api_lock_conflict("The product is being changed by another request. Try again.")`.
- `config/urls.py`: `tenant_router.register("products", ProductViewSet, basename="products")`.
- `tests/factories.py`: `make_product`.
- `tests/concurrent_scenarios/catalog.py`: scenario `concurrent_product_deactivate`.
- `tests/test_layering.py`: an `ast` import scan of every non-migration `.py` file in `tenancy`, `customers`, `catalog` and `audit`. It asserts:
  - each package yields at least one module;
  - `customers` and `catalog` import only `tenancy`, plus `audit.services`;
  - `tenancy` imports none of the other three, except `audit.services`;
  - `audit` imports only `tenancy`, `customers` and `catalog`.

**Acceptance criteria.** Tests in `tests/test_products.py`, `tests/test_settings.py` and `tests/test_layering.py`.

*Settings and layering*
- `settings.INSTALLED_APPS` equals the six contrib apps, then `"rest_framework"`, `"django_filters"`, `"rest_framework.authtoken"`, `"tenancy"`, `"customers"`, `"catalog"`, `"audit"`.
- `tests/test_layering.py` passes.

*Products*
- An admin creates `Hosting` and gets 201 with `active` true.
- `{"active": false}` gets 200 with `active` false.
- A member's POST gets 403, and nothing is created.
- An admin's DELETE gets 405 `{"detail": "Method \"DELETE\" not allowed."}`, and a member's DELETE gets 403. The product still exists.
- An admin's PUT gets 405, and a member's PUT gets 403. The product is unchanged.
- A non-member gets 404, and `no-such-org` gets 404.
- An unknown product id gets 404 `{"detail": "Not found."}`.
- A member of both `acme` and `beta` sends `GET /api/orgs/acme/products/<beta product id>/` and gets 404 `{"detail": "Not found."}`, byte-identical to the unknown-id body. An admin of both sends a PATCH `{"active": false}` on that id under `acme` and gets the same 404, and the `beta` product stays active.
- When `acme` and `beta` each have one product, a member of both who lists `/api/orgs/acme/products/` gets `count` 1, and the only result is the `acme` product.

*Audit rows*
- Deactivating writes one `product.deactivated` row (`active` → `inactive`).
- Reactivating writes one `product.activated` row (`inactive` → `active`).
- Creating and renaming write no row.

*Fresh read and lock conflict*
- A hook changes the admin to `member` before create, and before PATCH `{"active": false}`. Each gets 403, and the product rows and the AuditLog count are unchanged.
- With `lock_row` raising `OperationalError("database is locked")`:
  - create gets 409 `{"detail": "The organization is being changed by another request. Try again."}`;
  - PATCH gets 409 `{"detail": "The product is being changed by another request. Try again."}`.
  The count, `active` and the AuditLog count are unchanged.

*Concurrency*
- `run_scenario("catalog.concurrent_product_deactivate", tmp_path)`: both responses are 200 with `active` false, none is 500, and exactly one `product.deactivated` row exists.

**Interfaces:**
- Consumes: Block 1: `tenancy.models.Organization` (`name`, `slug`, `payment_terms_days`, `created_at`)
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `config.urls.tenant_router = SimpleRouter()`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` (defines `partial_update` only)
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Produces: `catalog.models.Product` (`organization`, `name`, `active`)
- Produces: `catalog.serializers.ProductSerializer` with `Meta.fields = ("id", "name", "active")`
- Produces: `catalog.services.create_product(*, organization, actor, data: dict) -> Product`
- Produces: `catalog.services.update_product(*, product, actor, data: dict) -> Product`
- Produces: `catalog.views.ProductViewSet`, registered as `tenant_router.register("products", ProductViewSet, basename="products")`
- Produces: `tests.factories.make_product(organization=None, **kw) -> Product`

**Satisfies:**
- catalog: "Products are managed by admins and owners" (all scenarios)
- api-platform-settings: "Installed apps for the tenant foundation" (New apps are installed); "SQLite stays the database" (Caller's role is re-checked, product parts)
- tenant-access: "Role ranks and per-action minimum role" (Method not offered, product parts; PUT is not offered, product parts); "Tenant querysets are filtered by the organization" (Unknown id, products part; Object of another organization through a member's own slug, products part; List never mixes organizations, products part)
- audit-log: "Other audited changes of this component" (product.deactivated / product.activated rows)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 8. Admins create prices that can only be deactivated

**What it delivers.** This block adds `Price` and `/api/orgs/<slug>/prices/`.
- Admins and owners create one-off or recurring prices. Every member reads.
- Currency is a 3-letter code stored upper case.
- A recurring price needs `interval` and `interval_count`. A one-off price must have neither.
- `product` must belong to the same organization. A foreign or unknown product id gets the standard `Invalid pk` 400 through the new org-scoped related field.
- After creation, the only change allowed is `{"active": false}`. Every other change gets one fixed 400 body, and the comparison is made against the fresh read after parsing.
- This block also completes the factories and the "viewer reads, viewer writes refused" checks across all five write endpoints.

**How to exercise it.** An admin posts `{"product": <id>, "currency": "usd", "unit_amount": 1999, "type": "one_off"}` and gets 201 with `"USD"`. A PATCH `{"unit_amount": 2500}` then gets 400.

**Build:**
- `catalog/models.py`: `Price`:
  - `organization`: FK `"tenancy.Organization"`, PROTECT. It is set from `product.organization`.
  - `product`: FK `"catalog.Product"`, PROTECT, `related_name="prices"`.
  - `currency = CharField(max_length=3)`.
  - `unit_amount = PositiveIntegerField()`.
  - `type = CharField(max_length=10, choices=[("one_off", "One-off"), ("recurring", "Recurring")])`.
  - `interval = CharField(max_length=5, choices=[("month", "Month"), ("year", "Year")], null=True, blank=True)`, with `# noqa: DJ001`.
  - `interval_count = PositiveSmallIntegerField(null=True, blank=True)`.
  - `active = BooleanField(default=True)`.
  - `CheckConstraint(condition=Q(type="one_off", interval__isnull=True, interval_count__isnull=True) | Q(type="recurring", interval__isnull=False, interval_count__gte=1), name="price_interval_matches_type")`.
  - `__str__`.
- `catalog/migrations/0001_initial` is regenerated (`uv run python manage.py makemigrations catalog` after deleting it), so `catalog` keeps a single initial migration holding both models.
- `catalog/validation.py`:
  - `normalize_currency` raises `django.core.exceptions.ValidationError("Currency must be a 3-letter code.")` unless `re.fullmatch(r"[A-Za-z]{3}", value)`, and returns `value.upper()`.
  - `validate_price_fields` raises `django.core.exceptions.ValidationError` with these messages:
    - recurring with no `interval` → `{"interval": ["Required for recurring prices."]}`;
    - recurring with no `interval_count` → `{"interval_count": ["Required for recurring prices."]}`;
    - one-off with an `interval` → `{"interval": ["Must be empty for one-off prices."]}`;
    - one-off with an `interval_count` → `{"interval_count": ["Must be empty for one-off prices."]}`;
    - recurring with an `interval_count` below 1 → `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`.
  - The ≥ 1 rule for `interval_count` lives only here. The API serializer and the admin add form (Block 11) both get it from this function.
- `catalog/fields.py`: `CurrencyField(serializers.CharField)`. Its `to_internal_value` calls `normalize_currency` and re-raises as `serializers.ValidationError("Currency must be a 3-letter code.")`.
- `tenancy/fields.py`: `TenantPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField)`. `get_queryset()` returns `super().get_queryset().filter(organization=self.context["organization"])`.
- `catalog/serializers.py`:
  - `PriceSerializer`: `Meta.fields = ("id", "product", "currency", "unit_amount", "type", "interval", "interval_count", "active")`.
    - `product = TenantPrimaryKeyRelatedField(queryset=Product.objects.all())`
    - `currency = CurrencyField()`
    - `unit_amount = IntegerField(min_value=0)`
    - `interval_count = IntegerField(allow_null=True, required=False)`, with no `min_value`: the ≥ 1 rule comes from `validate_price_fields`. DRF's `run_validation` turns the Django `ValidationError` dict that `validate()` raises into the same field-keyed 400.
    - `validate()` calls `validate_price_fields`.
  - Read output uses the same serializer.
- `catalog/services.py`:
  - `create_price`:
    1. Hook `"catalog.create_price"`.
    2. `lock_row(Organization, ...)`.
    3. `recheck_caller(min_role="admin")`.
    4. Re-read the product in the organization. Missing → `ValidationError({"product": [f"Invalid pk \"{id}\" - object does not exist."]})`.
    5. Create the price.
  - `update_price`:
    1. Hook `"catalog.update_price"`.
    2. `lock_row(Price, price.pk)`.
    3. `recheck_caller(min_role="admin")`.
    4. Re-read the price. Missing → `NotFound()`.
    5. If `active` is sent, parse it with `PriceSerializer().fields["active"].run_validation` (a DRF `BooleanField`). A failure re-raises as `ValidationError({"active": exc.detail})`, so `{"active": "maybe"}` gets 400 `{"active": ["Must be a valid boolean."]}`.
    6. Compare each other key of `raw_data`, except `id` and `organization`, with the fresh row. Parse each value first with the same field objects create uses, `fields = PriceSerializer().fields`. A parse failure (`serializers.ValidationError`) counts as a change. Never use Python `int()`:
       - `currency` with `fields["currency"].to_internal_value` (`CurrencyField`).
       - `unit_amount` with `fields["unit_amount"].to_internal_value` (`IntegerField(min_value=0)`). So `1999.5` and `true` fail, which counts as a change, and `"1999.0"` parses to 1999.
       - `interval_count` with `fields["interval_count"].to_internal_value`, with `None` equal to null.
       - `type` and `interval` with the `to_internal_value` of the `ChoiceField`s that the serializer builds from the model choices, with `None` equal to null.
       - `product` with `serializers.IntegerField().to_internal_value`, compared against `product_id`, with no lookup.
    7. Any difference, or `active` true while the stored value is false → `BadRequest("A price cannot be changed after creation; only active can be set to false.")`. `active` true on an active price is not a change.
    8. `active` false on an active price → save and `record_event(..., "price.deactivated", p, "active", "inactive", PriceSerializer(p).data)`.
- `catalog/views.py`: `PriceViewSet(ListModelMixin, RetrieveModelMixin, CreateModelMixin, PatchUpdateMixin, TenantGenericViewSet)`:
  - `min_roles = {"create": "admin", "partial_update": "admin"}`;
  - `get_queryset` returns `Price.objects.filter(organization=self.organization).select_related("product").order_by("id")`, so a price id of another organization is not found;
  - `partial_update` passes `request.data` to `update_price` unvalidated and responds with `PriceSerializer`;
  - create is wrapped in `api_lock_conflict("The organization is being changed by another request. Try again.")`;
  - PATCH is wrapped in `api_lock_conflict("The price is being changed by another request. Try again.")`.
- `config/urls.py`: `tenant_router.register("prices", PriceViewSet, basename="prices")`.
- `tests/factories.py`: `make_price`, defaulting to a one-off `"USD"` price of 1000.
- `tests/concurrent_scenarios/catalog.py`: scenario `concurrent_price_deactivate`.

**Acceptance criteria.** Tests in `tests/test_prices.py`, `tests/test_factories.py` and `tests/test_viewer_access.py`.

*Create*
- A one-off price posted with `usd` gets 201: `"USD"`, 1999, `interval` and `interval_count` null, `active` true.
- A recurring `EUR` price with `month`/1 gets 201.
- `"US1"` and `"USDX"` get 400 `{"currency": ["Currency must be a 3-letter code."]}`.
- `"10.5"` gets 400 `{"unit_amount": ["A valid integer is required."]}`.
- -1 gets 400 `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`.
- A recurring price with no interval gets 400 `{"interval": ["Required for recurring prices."]}`.
- `interval_count` 0 gets 400 `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`.
- `validate_price_fields("recurring", "month", 0)` raises a `ValidationError` with that same message under `interval_count`.
- A one-off price with `interval` gets 400 `{"interval": ["Must be empty for one-off prices."]}`.
- A `beta` product id from an admin of both organizations gets 400 `{"product": ["Invalid pk \"<id>\" - object does not exist."]}`, and nothing is created.
- A member's POST gets 403.

*Tenant scoping*
- A member of both `acme` and `beta` sends `GET /api/orgs/acme/prices/<beta price id>/` and gets 404 `{"detail": "Not found."}`, byte-identical to the body for an unknown price id. An admin of both sends a PATCH `{"active": false}` on that id under `acme` and gets the same 404, and the `beta` price stays active.
- When `acme` and `beta` each have one price, a member of both who lists `/api/orgs/acme/prices/` gets `count` 1, and the only result is the `acme` price.

*PATCH*
- `{"active": false}` gets 200.
- `{"unit_amount": 2500}`, `{"unit_amount": -1}`, `{"currency": "US1"}` and `{"interval_count": 0}` each get 400 `{"detail": "A price cannot be changed after creation; only active can be set to false."}`, and the fields are unchanged.
- `{"currency": "usd", "unit_amount": 1999, "active": false}` on `USD`/1999 gets 200.
- On an active `USD`/1999 price, `{"unit_amount": 1999.5}`, `{"unit_amount": 1999.5, "active": false}` and `{"unit_amount": true, "active": false}` each get the fixed 400 `{"detail": "A price cannot be changed after creation; only active can be set to false."}`. The price stays active with `unit_amount` 1999.
- `{"unit_amount": "1999.0", "active": false}` on the same price gets 200 with `active` false.
- `{"active": "maybe"}` gets 400 `{"active": ["Must be a valid boolean."]}`, and the price stays active.
- `product` set to another `acme` product, a `beta` product or an unknown id each gets the same 400, never `Invalid pk`.
- `{"active": true}` on an inactive price gets 400 and stays false.
- An owner's DELETE gets 405, and a member's DELETE gets 403. The price still exists.

*Audit rows*
- Deactivating writes one `price.deactivated` row (`active` → `inactive`).
- A member creating and renaming a customer, an admin creating a product and a price, and a refused `{"unit_amount": 2500}` PATCH leave the AuditLog count unchanged.

*Fresh read and lock conflict*
- A hook changes the admin to `member` before price create, and before PATCH `{"active": false}`. Each gets 403, and nothing changes.
- With `lock_row` raising `OperationalError("database is locked")`:
  - create gets 409 `{"detail": "The organization is being changed by another request. Try again."}`;
  - PATCH gets 409 `{"detail": "The price is being changed by another request. Try again."}`.
  The price count, `active` and the AuditLog count are unchanged.

*Concurrency*
- `run_scenario("catalog.concurrent_price_deactivate", tmp_path)`: both responses are 200 with `active` false, none is 500, and one `price.deactivated` row exists.

*Protection, viewer access and factories*
- `delete()` on a product that has a price raises `ProtectedError`.
- A viewer gets 200 from `GET` on `/api/orgs/<slug>/`, `/memberships/`, `/customers/`, `/products/` and `/prices/`.
- A viewer's valid POST to customers, products, prices and memberships, and PATCH of the organization, each get 403, and nothing changes.
- `make_user()`, `make_org()`, `make_membership()`, `make_customer()`, `make_product()` and `make_price()`, called with no arguments, each return a saved instance.

**Interfaces:**
- Consumes: Block 1: `tenancy.models.Organization` (`name`, `slug`, `payment_terms_days`, `created_at`)
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `config.urls.tenant_router = SimpleRouter()`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 2: `tenancy.exceptions.BadRequest(APIException)` (`status_code = 400`)
- Consumes: Block 2: `tenancy.locking.lock_row(model: type[Model], pk: int) -> int`
- Consumes: Block 2: `tenancy.locking.api_lock_conflict(detail: str)` (context manager)
- Consumes: Block 2: `tenancy.guard.recheck_caller(*, organization_id: int, user, min_role: str) -> Membership`
- Consumes: Block 2: `tenancy.hooks.before_transaction(point: str, **context) -> None`
- Consumes: Block 2: `tenancy.viewsets.PatchUpdateMixin` (defines `partial_update` only)
- Consumes: Block 2: `audit.services.record_event(organization, actor, action: str, obj, from_state: str | None, to_state: str | None, data: dict, *, object_id: int | None = None) -> AuditLog`
- Consumes: Block 2: `tests.concurrency.run_scenario(name: str, tmp_path: Path, **params) -> dict`
- Consumes: Block 7: `catalog.models.Product` (`organization`, `name`, `active`)
- Consumes: Block 7: `tests.factories.make_product(organization=None, **kw) -> Product`
- Produces: `catalog.models.Price` (`organization`, `product`, `currency`, `unit_amount`, `type`, `interval`, `interval_count`, `active`)
- Produces: `catalog.validation.normalize_currency(value: str) -> str`
- Produces: `catalog.validation.validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None`
- Produces: `catalog.fields.CurrencyField(serializers.CharField)`
- Produces: `tenancy.fields.TenantPrimaryKeyRelatedField(serializers.PrimaryKeyRelatedField)`, whose `get_queryset()` filters `organization=self.context["organization"]`
- Produces: `catalog.serializers.PriceSerializer` with `Meta.fields = ("id", "product", "currency", "unit_amount", "type", "interval", "interval_count", "active")`
- Produces: `catalog.services.create_price(*, organization, actor, data: dict) -> Price`
- Produces: `catalog.services.update_price(*, price, actor, raw_data) -> Price`
- Produces: `catalog.views.PriceViewSet`, registered as `tenant_router.register("prices", PriceViewSet, basename="prices")`
- Produces: `tests.factories.make_price(product=None, **kw) -> Price`

**Satisfies:**
- catalog: "Price creation and validation" (all scenarios); "A price can only be deactivated after creation" (all scenarios)
- tenant-access: "Tenant querysets are filtered by the organization" (Related id of another organization in a body; Object of another organization through a member's own slug, prices part; List never mixes organizations, prices part); "Viewer reads this component's tenant data" (Viewer reads; Viewer writes are refused)
- api-platform-settings: "SQLite stays the database" (Caller's role is re-checked, price parts)
- audit-log: "Other audited changes of this component" (Deactivations write one row each; Unaudited and refused changes write nothing)
- migrations-and-checks: "Pytest configuration unchanged" (Factories are plain functions)
- operator-admin: Referenced records cannot be deleted (product with a price)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 9. Admins read the audit log

**What it delivers.** This block adds `GET /api/orgs/<slug>/audit-log/` and `/audit-log/<id>/`, read-only, for admins and owners.
- Rows list newest first by `created_at`, then `id`, and are scoped to the organization.
- `?object_type=` and `?object_id=` match stored column values without looking up the record they name. A foreign, deleted or unknown id therefore gives an empty 200 page or the deleted record's rows, never 400 or 404.
- Members and viewers get 403 on every method. Admins and owners get 405 on writes.
- The block closes out this component's routes and the cross-organization 404 sweep over all six endpoints.

**How to exercise it.** Make three membership changes, then an admin's list shows the third change first. `?object_type=membership&object_id=<id>` narrows it to one membership.

**Build:**
- `audit/serializers.py`: `AuditLogSerializer`:
  - `Meta.fields = ("id", "actor", "action", "object_type", "object_id", "from_state", "to_state", "data", "created_at")`;
  - `actor = serializers.CharField(source="actor.username", default=None, read_only=True)`.
- `audit/filters.py`: `AuditLogFilter`:
  - `object_type = CharFilter(field_name="object_type")`.
  - `object_id = CharFilter(method="filter_object_id")`, not `NumberFilter`. `NumberFilter` makes `DjangoFilterBackend` answer 400 for a non-numeric value, which the spec forbids.
  - `filter_object_id` returns `queryset.none()` unless the value is a non-negative integer that fits in `2**63 - 1`, checked with `re.fullmatch(r"[0-9]+", value)` and `int(value) <= 2**63 - 1`. Otherwise it returns `queryset.filter(object_id=int(value))`.
- `audit/views.py`: `AuditLogViewSet(ListModelMixin, RetrieveModelMixin, TenantGenericViewSet)`:
  - `min_roles = {"list": "admin", "retrieve": "admin"}`, so the write minimum is `admin`;
  - queryset `AuditLog.objects.filter(organization=self.organization).select_related("actor").order_by("-created_at", "-id")`.
- `config/urls.py`: `tenant_router.register("audit-log", AuditLogViewSet, basename="audit-log")`.

**Acceptance criteria.** Tests in `tests/test_audit_log_api.py`.

*Access*
- Three membership changes list newest first, for an admin.
- A member and a viewer each get 403 `{"detail": "You do not have permission to perform this action."}`.
- An owner of `acme` never sees `beta` rows.

*Filters*
- `?object_type=membership&object_id=<first id>` returns only that membership's rows, and `count` equals its row count.
- An admin adds a viewer and deletes that membership. The filter by the deleted id gets 200 with `count` 2: `membership.deleted` first, then `membership.created`.
- A filter by a `beta` membership id, or by an id no `acme` row names, from an owner of `acme` only gets 200 with `count` 0, null `next` and `previous`, and `results` `[]`.
- `?object_type=customer&object_id=<unused id>` gets the same empty page.
- `?object_id=abc`, `?object_id=-1`, `?object_id=1.5` and `?object_id=99999999999999999999` each get 200 with `count` 0, null `next` and `previous`, and `results` `[]`. None of them gets 400.

*Delete snapshot through the API*
- The test captures a viewer's membership detail output, then an admin deletes the membership.
- Filtered by the deleted id, the `membership.deleted` row has that `object_id`, and its `data` equals the captured output, including `id`.

*Methods not offered*
- An owner's `POST /audit-log/`, and `PATCH` and `DELETE` on `/audit-log/<id>/`, each get 405 `{"detail": "Method \"<METHOD>\" not allowed."}`.
- An admin's DELETE gets 405, and a member's DELETE or POST gets 403.
- AuditLog rows are unchanged after all of these.

*Pagination and routing*
- The memberships, customers, products, prices and audit-log lists, each fetched by a caller with enough role, all have the keys `count`, `next`, `previous` and `results`.
- `resolve()` of `/api/orgs/acme/`, `/memberships/`, `/customers/`, `/products/`, `/prices/` and `/audit-log/` each give a view with `org_slug == "acme"`.

*Cross-organization sweep*
- A non-member of `acme` gets 404 `{"detail": "Not found."}` from the organization, memberships, customers, products, prices and audit-log endpoints of `acme`.
- A member of `acme` gets the same from all six under `no-such-org`.

**Interfaces:**
- Consumes: Block 1: `tenancy.viewsets.TenantGenericViewSet(TenantViewSetMixin, GenericViewSet)` with `permission_classes = [TenantRolePermission]`
- Consumes: Block 1: `config.urls.tenant_router = SimpleRouter()`, included at `api/orgs/<slug:org_slug>/`
- Consumes: Block 2: `audit.models.AuditLog` (`organization`, `actor`, `action`, `object_type`, `object_id`, `from_state`, `to_state`, `data`, `created_at`)
- Consumes: Block 3: `tenancy.services.create_membership(*, organization, actor, username: str, role: str) -> Membership`
- Consumes: Block 4: `tenancy.services.delete_membership(*, membership, actor) -> None`
- Produces: `audit.serializers.AuditLogSerializer` with `Meta.fields = ("id", "actor", "action", "object_type", "object_id", "from_state", "to_state", "data", "created_at")`
- Produces: `audit.filters.AuditLogFilter` (`object_type`, `object_id`)
- Produces: `audit.views.AuditLogViewSet`, registered as `tenant_router.register("audit-log", AuditLogViewSet, basename="audit-log")`
- Produces: `GET /api/orgs/<slug:org_slug>/audit-log/` and `GET /api/orgs/<slug:org_slug>/audit-log/<pk>/` (admin and owner)

**Satisfies:**
- audit-log: "Admins and owners read the audit log"; "Audit log filters by object type and id"; "Audit log is read-only through the API"; "record_event helper" (Delete row keeps the deleted id and the state before the delete)
- tenant-access: "Tenant router under /api/orgs/<org_slug>/" (This component's routes resolve); "Non-members and unknown slugs get the same 404" (Cross-organization 404 on every viewset of this component); "Tenant querysets are filtered by the organization" (Audit log filter value naming another organization's record or no audit row); "Role ranks and per-action minimum role" (Method not offered, caller below the write minimum, audit-log part)
- api-platform-settings: "Page-number pagination at 50 per page" (Every list endpoint of this component is paginated)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 10. Operators create organizations and manage memberships in Django admin

**What it delivers.** Organizations and memberships are registered in Django admin, unscoped, for staff and superusers.
- The Organization add and change pages carry a membership inline. An operator uses it to give a new organization its first owner, who can then use the API.
- On change, `organization` and `user` of a membership are read-only.
- Every membership add, role change and delete made in admin writes one audit row, with the staff user as actor. This covers the inline, the Membership pages and the bulk delete action.
- A save that leaves the role unchanged writes nothing.
- The last-owner rule does not apply in admin.

**How to exercise it.** A superuser posts the Organization add form with one inline row, user U as `owner`. U's token then gets 200 on `GET` and on `PATCH /api/orgs/acme/`.

**Build:**
- `tenancy/admin.py`:
  - `MembershipInlineForm(forms.ModelForm)`: `Meta.fields = ("user", "role")`. It disables `user` when `instance.pk` is set.
  - `MembershipInline(admin.TabularInline)`: `model = Membership`, `form = MembershipInlineForm`, `extra = 1`.
  - `OrganizationAdmin`:
    - `fields = ("name", "slug", "payment_terms_days")`, `inlines = [MembershipInline]`, `list_display = ("name", "slug", "payment_terms_days")`.
    - `save_formset` calls `formset.save(commit=False)` and then handles each form:
      - new instance → save, then `audit_membership_created(m, request.user)`;
      - changed role → save, then `audit_membership_updated(m, request.user, old_role=form.initial["role"])`;
      - each object in `formset.deleted_objects` → `audit_membership_deleted(m, request.user)`.
  - `MembershipAdmin`:
    - `fields = ("organization", "user", "role")`;
    - `get_readonly_fields` returns `("organization", "user")` when `obj` is set;
    - `save_model` saves, then calls `audit_membership_created(obj, request.user)` on add, or `audit_membership_updated(obj, request.user, old_role=form.initial["role"])` when the role changed. It writes no row when the role is unchanged;
    - `delete_model` calls `audit_membership_deleted(obj, request.user)`;
    - `delete_queryset` opens its own `transaction.atomic()` and calls `audit_membership_deleted(m, request.user)` for each membership in the queryset. Either every selected membership is deleted and audited, or none is.
  - No admin hook calls `record_event` or `MembershipSerializer` directly. Every membership audit row comes from the three shared recorders in `tenancy.services`, which the API services also use.
  - Transactions:
    - `save_model`, `save_formset` and `delete_model` run inside the `transaction.atomic()` that Django admin opens for POSTs to `changeform_view` and `delete_view`.
    - `delete_queryset` is called from the `delete_selected` changelist action, which admin does not wrap in a transaction, so it opens its own.

**Acceptance criteria.** Tests in `tests/test_admin_tenancy.py`, using `django.test.Client` with `force_login` on a superuser.

*Organizations*
- Posting the Organization add form with name "Acme" and slug "acme" creates an organization with `payment_terms_days` 30.
- Adding "acme" with an inline owner row for user U: U then gets 200 on `GET /api/orgs/acme/` and on `PATCH` `{"payment_terms_days": 14}`. The membership list shows U as `owner`.
- The changelists for Organization and Membership each get 200.
- A non-staff user's `/admin/login/` post is refused, and `GET /admin/` redirects to `/admin/login/`.

*Audit rows from admin*
- Add "acme" with U as owner via the inline. Add V as `viewer` on the Membership add page. Change V to `member`. Save V again with `member`. Delete V in admin. Then exactly:
  - one `membership.created` row each for U and V, with the superuser as actor, from_state null and to_state the role;
  - one `membership.updated` row for V, `viewer` → `member`, with no row from the second save;
  - one `membership.deleted` row, with `object_id` V's former id, from_state `member` and to_state null.
- Bulk delete: two memberships made with `make_membership`, so no audit rows exist yet, are posted to the Membership changelist with `action=delete_selected`, both ids selected and `post=yes`. Both memberships are gone. Exactly two `membership.deleted` rows exist, each with its membership's former id as `object_id` and the superuser as actor.
- Bulk delete rollback: the same post is made with `audit.services.record_event` patched to raise on its second call. The request raises the patched error. Afterwards both memberships still exist and no AuditLog row exists.

*Read-only fields*
- Posting the Membership change form with `organization` set to `beta` and a different `user` leaves the membership in `acme` with its original user.

*Protected deletes*
- Posting the admin delete confirmation for `acme`, which has customers and memberships, leaves `acme`, its customers and its memberships in place.

**Interfaces:**
- Consumes: Block 1: `tenancy.models.Organization` (`name`, `slug`, `payment_terms_days`, `created_at`)
- Consumes: Block 1: `tenancy.models.Membership` (`user`, `organization` with `related_name="memberships"`, `role`)
- Consumes: Block 3: `tenancy.services.audit_membership_created(membership, actor) -> AuditLog`
- Consumes: Block 4: `tenancy.services.audit_membership_updated(membership, actor, *, old_role: str) -> AuditLog`
- Consumes: Block 4: `tenancy.services.audit_membership_deleted(membership, actor) -> AuditLog`
- Produces: `tenancy.admin.OrganizationAdmin` (registered for `Organization`, with `inlines = [MembershipInline]`)
- Produces: `tenancy.admin.MembershipInline(admin.TabularInline)` with `form = MembershipInlineForm`
- Produces: `tenancy.admin.MembershipAdmin` (registered for `Membership`)

**Satisfies:**
- operator-admin: "Every model of this component is registered in Django admin, unscoped" (Non-staff user is kept out; Organization created in admin; First owner added in admin; Membership changes in admin are audited; Organization is fixed on admin change pages, membership part; Admin delete of a referenced organization is refused)
- memberships: "The organization keeps at least one owner" (the admin-exemption paragraph: Django admin is not held to the last-owner rule)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->

## 11. Operators view customers, catalogue and audit rows in Django admin; prices stay immutable

**What it delivers.** Customer, Product, Price and AuditLog are registered in Django admin, unscoped.
- `organization` is read-only on the change pages of customers, products and prices.
- On the Price change page every field but `active` is read-only. Reactivation is refused with a form error, and prices cannot be deleted.
- The Price add page applies the API's field rules and rejects a product from another organization.
- AuditLog is view-only.
- The block ends with the fresh-clone run of every check for this component.

**How to exercise it.** A superuser opens each of the six changelists and gets 200. Posting a Price change form with a new `unit_amount` leaves the price unchanged.

**Build:**
- `customers/admin.py`: `CustomerAdmin`, with `fields = ("organization", "name", "email", "archived_at")`, `list_display = ("name", "email", "organization", "archived_at")`, and `get_readonly_fields` returning `("organization",)` when `obj` is set.
- `catalog/admin.py`:
  - `ProductAdmin`: `fields = ("organization", "name", "active")`, with `organization` read-only on change.
  - `PriceAddForm(forms.ModelForm)`:
    - `Meta.fields = ("organization", "product", "currency", "unit_amount", "type", "interval", "interval_count", "active")`;
    - `clean_currency` calls `normalize_currency`;
    - `clean()` calls `validate_price_fields(type, interval, interval_count)`, which also refuses a recurring `interval_count` below 1 with the API's message `Ensure this value is greater than or equal to 1.`, and adds the error `{"product": ["Invalid pk \"<id>\" - object does not exist."]}` when `product.organization_id != organization.id`.
  - `PriceChangeForm(forms.ModelForm)`: `Meta.fields = ("active",)`. `clean()` adds a form error `"A price cannot be changed after creation; only active can be set to false."` when the stored `active` is false and the posted one is true.
  - `PriceAdmin`:
    - `get_form` returns `PriceAddForm` on add and `PriceChangeForm` on change;
    - `get_readonly_fields` returns every field except `active` when `obj` is set;
    - `has_delete_permission` returns `False`;
    - `get_actions` removes `"delete_selected"`.
- `audit/admin.py`: `AuditLogAdmin`:
  - `has_add_permission`, `has_change_permission` and `has_delete_permission` return `False`;
  - `get_actions` removes `"delete_selected"`;
  - `list_display = ("created_at", "organization", "action", "object_type", "object_id", "actor")`.
- None of these admin edits writes an audit row.

**Acceptance criteria.** Tests in `tests/test_admin_catalog.py`.

*Changelists*
- The changelists of Organization, Membership, Customer, Product, Price and AuditLog each get 200.
- The Customer changelist lists customers of both `acme` and `beta`.

*Price immutability*
- Posting a Price change form with a different `unit_amount`, `currency`, `type`, `interval`, `interval_count`, `product` and `organization` leaves every field as read before.
- Posting with `active` false makes the price inactive, with its other fields unchanged.
- Posting with `active` true shows a form error, and the price stays inactive.
- Posting the delete confirmation for an unreferenced price gets 403. The price still exists, with its fields unchanged.

*Price add form*
- Posting a recurring price with no `interval`, and a price whose `product` is a `beta` product, each show a form error. The price count is unchanged.
- Posting a recurring price with `interval` `month` and `interval_count` 0 shows the form error `Ensure this value is greater than or equal to 1.` on `interval_count`. The price count is unchanged.

*Read-only organization*
- Posting the change forms of an `acme` customer and an `acme` product with `organization` set to `beta` leaves both in `acme`.

*Audit log in admin*
- `GET` on the AuditLog add page gets 403.
- Posting the delete confirmation for an audit row gets 403. The rows are unchanged.
- That row's change page gets 200.

*Fresh-clone checks*
- On a fresh clone of the PR branch, all five pass with no network services:
  - `uv run ruff check .`
  - `uv run python manage.py check`
  - `uv run pytest -q`
  - `DJANGO_DB_PATH=<tmp>/fresh.sqlite3 uv run python manage.py migrate`
  - `DJANGO_DB_PATH=<tmp>/fresh.sqlite3 uv run python manage.py makemigrations --check --dry-run` (prints `No changes detected`)
- `uv run pytest -q tests/test_smoke.py::test_system_check_passes` passes with all admin registrations.
- `git diff main` shows no change to:
  - `.github/workflows/ci.yml`
  - `tests/test_smoke.py`
  - `config/views.py`
  - `[project].dependencies`, `[tool.pytest.ini_options]` or `[tool.ruff]` in `pyproject.toml`
  - `DATABASES` or `MIDDLEWARE` in `config/settings.py`

**Interfaces:**
- Consumes: Block 2: `audit.models.AuditLog` (`organization`, `actor`, `action`, `object_type`, `object_id`, `from_state`, `to_state`, `data`, `created_at`)
- Consumes: Block 5: `customers.models.Customer` (`organization`, `name`, `email`, `archived_at`)
- Consumes: Block 7: `catalog.models.Product` (`organization`, `name`, `active`)
- Consumes: Block 8: `catalog.models.Price` (`organization`, `product`, `currency`, `unit_amount`, `type`, `interval`, `interval_count`, `active`)
- Consumes: Block 8: `catalog.validation.normalize_currency(value: str) -> str`
- Consumes: Block 8: `catalog.validation.validate_price_fields(type: str, interval: str | None, interval_count: int | None) -> None`
- Produces: `customers.admin.CustomerAdmin` (registered for `Customer`)
- Produces: `catalog.admin.ProductAdmin` (registered for `Product`)
- Produces: `catalog.admin.PriceAdmin` (registered for `Price`; uses `PriceAddForm` on add and `PriceChangeForm` on change)
- Produces: `audit.admin.AuditLogAdmin` (registered for `AuditLog`, view-only)

**Satisfies:**
- operator-admin: "Every model of this component is registered in Django admin, unscoped" (Superuser sees every changelist; Admin is not tenant-scoped; Price is immutable in admin; Price cannot be deleted in admin; Price added in admin follows the creation rules; Organization is fixed on admin change pages, customer and product parts; Audit log is read-only in admin)
- migrations-and-checks: "System stays clean at WARNING" (Check passes); "Migrate and makemigrations checks run in pytest; CI file unchanged" (CI file is unchanged); "No new runtime dependency"; "Pytest configuration unchanged" (Pytest config unchanged); "Migrations stay excluded from ruff"; "Fresh clone passes every check" (All commands pass)
- health-endpoint: Existing smoke test is untouched and passes (`git diff main -- tests/test_smoke.py` is empty)

<!-- buildme:inputs: written by buildme after the plan check; edits here are replaced -->
**What this block's agents also get**

- Requirements: every requirement of this component's specs (not the test writer, which gets them as its specs)
- Implementation plan: the whole of `../../implementation-plan.md`
- `rubric.md`: every agent
- `unknowns.md`: the test writer
- The test writer: signatures of the existing code this block names, read when it runs
- Memory files: `technical-pref.md`, `python.md`
- Reference docs: `django-drf-best-practices.md`
<!-- /buildme:inputs -->