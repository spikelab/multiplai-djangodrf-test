# Capability: api-platform-settings

## ADDED Requirements

### Requirement: Installed apps for the tenant foundation
`INSTALLED_APPS` in `config/settings.py` SHALL keep its current entries (the Django contrib apps, `rest_framework` and `django_filters`) and SHALL gain `rest_framework.authtoken`, `tenancy`, `customers`, `catalog` and `audit` (R1 changes). Later components add their own apps to this list under this same rule.

#### Scenario: New apps are installed
- **WHEN** a test reads `django.conf.settings.INSTALLED_APPS`
- **THEN** it contains `rest_framework.authtoken`, `tenancy`, `customers`, `catalog` and `audit`
- **AND** it still contains `django.contrib.admin`, `django.contrib.auth`, `django.contrib.contenttypes`, `django.contrib.sessions`, `django.contrib.messages`, `django.contrib.staticfiles`, `rest_framework` and `django_filters`

#### Scenario: Token table exists after migrate
- **WHEN** `migrate` runs on an empty SQLite file
- **THEN** the `authtoken_token` table exists and a `Token` can be created for a user

### Requirement: Page-number pagination at 50 per page
`REST_FRAMEWORK` in `config/settings.py` SHALL set `DEFAULT_PAGINATION_CLASS` to `rest_framework.pagination.PageNumberPagination` and `PAGE_SIZE` to 50 (R2 changes). Every list endpoint SHALL return an object with `count`, `next`, `previous` and `results`. A page number past the end of a list SHALL get 404 with body `{"detail": "Invalid page."}`. This is the one exception to the tenant-access rule that every 404 from a tenant endpoint has the body `{"detail": "Not found."}` (see "Tenant querysets are filtered by the organization").

#### Scenario: First page holds 50 items
- **WHEN** an organization has 51 customers and a member sends `GET /api/orgs/<slug>/customers/`
- **THEN** the response is 200 with `count` 51, 50 items in `results`, a non-null `next` and a null `previous`

#### Scenario: Second page holds the rest
- **WHEN** the same member follows `next` (`?page=2`)
- **THEN** the response is 200 with 1 item in `results`, a null `next` and a non-null `previous`

#### Scenario: Page past the end
- **WHEN** the member sends `?page=3`
- **THEN** the response is 404 with body `{"detail": "Invalid page."}`

#### Scenario: Every list endpoint of this component is paginated
- **WHEN** a caller with enough role lists organization memberships, customers, products, prices and the audit log
- **THEN** each response body has the keys `count`, `next`, `previous` and `results`

### Requirement: Default permission stays IsAuthenticated
`DEFAULT_PERMISSION_CLASSES` in `REST_FRAMEWORK` in `config/settings.py` SHALL stay `IsAuthenticated` (R3 unchanged). The baseline is the value on `main` at the bootstrap merge; a test written by this component asserts it.

#### Scenario: Setting value is unchanged
- **WHEN** a test reads `settings.REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"]`
- **THEN** it equals `["rest_framework.permissions.IsAuthenticated"]`

#### Scenario: Anonymous call to a tenant endpoint
- **WHEN** a request without credentials is sent to `GET /api/orgs/<slug>/customers/`
- **THEN** the response is 401 with body `{"detail": "Authentication credentials were not provided."}`

### Requirement: Default filter backend stays DjangoFilterBackend
`DEFAULT_FILTER_BACKENDS` in `REST_FRAMEWORK` in `config/settings.py` SHALL stay `DjangoFilterBackend` (R4 unchanged). The baseline is the value on `main` at the bootstrap merge; a test written by this component asserts it.

#### Scenario: Setting value is unchanged
- **WHEN** a test reads `settings.REST_FRAMEWORK["DEFAULT_FILTER_BACKENDS"]`
- **THEN** it equals `["django_filters.rest_framework.DjangoFilterBackend"]`

### Requirement: Session authentication is off for the API
`DEFAULT_AUTHENTICATION_CLASSES` SHALL be set to `rest_framework.authentication.TokenAuthentication` only (R5 changes). Today the key is unset in `config/settings.py`, so DRF accepts a Django session cookie on API views. After this change a session cookie SHALL NOT authenticate any API request.

#### Scenario: Session cookie alone is refused
- **WHEN** a superuser logs in at `/admin/login/` and then sends `GET /api/orgs/<slug>/` with only the resulting session cookie, for an organization they are a member of
- **THEN** the response is 401 with body `{"detail": "Authentication credentials were not provided."}` and a `WWW-Authenticate: Token` header

#### Scenario: Setting value
- **WHEN** a test reads `settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]`
- **THEN** it equals `["rest_framework.authentication.TokenAuthentication"]`

### Requirement: HTTP Basic authentication is off for the API
HTTP Basic credentials SHALL NOT authenticate any API request (R6 changes, default of Q1). A password is used only at `POST /api/auth/token/`.

#### Scenario: Basic credentials alone are refused
- **WHEN** a member of an organization sends `GET /api/orgs/<slug>/` with a valid `Authorization: Basic <base64 username:password>` header and no token
- **THEN** the response is 401 with body `{"detail": "Authentication credentials were not provided."}`

### Requirement: The API renders JSON only
`DEFAULT_RENDERER_CLASSES` SHALL be `rest_framework.renderers.JSONRenderer` only, so the browsable HTML API is no longer served (R7 changes, default of Q2).

#### Scenario: Browser Accept header gets JSON
- **WHEN** an authenticated member sends `GET /api/orgs/<slug>/` with `Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8`
- **THEN** the response is 200 with `Content-Type: application/json` and a JSON body

#### Scenario: HTML-only Accept header never gets HTML
- **WHEN** an authenticated member sends `GET /api/orgs/<slug>/` with `Accept: text/html` only
- **THEN** the response has `Content-Type: application/json` and its body does not contain `<html`
- **AND** the status is 406 with body `{"detail": "Could not satisfy the request Accept header."}`

#### Scenario: Setting value
- **WHEN** a test reads `settings.REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"]`
- **THEN** it equals `["rest_framework.renderers.JSONRenderer"]`

### Requirement: Middleware stays unchanged for Django admin
`MIDDLEWARE` in `config/settings.py` SHALL stay as it is on `main`, with session, CSRF, authentication and message middleware (R8 unchanged). The baseline is the list on `main` at the bootstrap merge; a test written by this component compares against that list.

#### Scenario: Middleware list is unchanged
- **WHEN** a test reads `settings.MIDDLEWARE`
- **THEN** it equals the list on `main` at the bootstrap merge, including `django.contrib.sessions.middleware.SessionMiddleware`, `django.middleware.csrf.CsrfViewMiddleware`, `django.contrib.auth.middleware.AuthenticationMiddleware` and `django.contrib.messages.middleware.MessageMiddleware`

#### Scenario: Admin session login still works
- **WHEN** a superuser posts valid credentials to `/admin/login/` and then sends `GET /admin/`
- **THEN** the second response is 200

### Requirement: SQLite stays the database
`DATABASES` in `config/settings.py` SHALL stay a single SQLite database whose path comes from `DJANGO_DB_PATH` or defaults to `db.sqlite3` in the repository root (R9 unchanged). The baseline is the setting on `main` at the bootstrap merge; a test written by this component asserts it.

SQLite has no row locks, so Django's row-lock query option takes no lock on it and SHALL NOT be relied on to keep concurrent requests apart. With `DATABASES` unchanged, SQLite starts each transaction without taking the write lock, and a transaction that reads first and writes later can be refused at once with `database is locked` instead of waiting. The following rule therefore applies to every change, in this and later components, that is guarded by a check on stored state, such as a limit, a uniqueness rule, a status or a role. Every write through a tenant endpoint of this and later components is checked against the caller's role, which is stored in `Membership`, so every such write is a guarded change, whether or not it also checks other stored state:
- The change SHALL run in one transaction.
- Before reading the state it checks, that transaction SHALL take SQLite's database write lock with an update that leaves the stored values unchanged, such as an update of the organization's or the target's row to its own values.
- Only then SHALL it re-read the rows it checks, and make every check against that fresh read, never against a value or instance read earlier in the request.
- For a write through a tenant endpoint, the rows re-read SHALL include the caller's membership in the organization. The checks SHALL run in this order, and the first that fails decides the response:
  1. The caller no longer has a membership in the organization: 404 with body `{"detail": "Not found."}`.
  2. The caller's current role no longer meets the action's minimum role: 403 with body `{"detail": "You do not have permission to perform this action."}`.
  3. A record the write acts on no longer exists: 404 with body `{"detail": "Not found."}` for a record named in the URL, or 400 with body `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}` for a record named in the body by its id. A record named in the body by a field other than its id gets the 400 body its component states, such as `{"username": ["No user with this username."]}` for membership create.
  4. The write's own checks, as its component states.

Each component SHALL state, for each of its guarded changes, which row's update takes the write lock and the 409 body a request gets when the lock cannot be taken in time.

Concurrent guarded changes are thereby serialized. The second waits, within SQLite's busy timeout (the driver default, since `DATABASES` is unchanged), until the first commits, and then checks against the committed state. A request that loses the race gets the refusal that the fresh read calls for, as its component states, and it writes no change and no audit row. It SHALL NOT get a 500 or a raw database-locked error. If the lock still cannot be taken when the busy timeout expires, the request is rolled back, writes nothing, and gets the conflict response its component states. This serialized write is what "runs under a row lock" means for this project. Each component that guards a change SHALL state what a request that loses the race receives.

Tests of concurrent writers SHALL run against a file-based SQLite database, because pytest-django's default in-memory test database does not make a second writer wait. Only those tests do so. Each such test SHALL start a subprocess with `DJANGO_DB_PATH` set to a new temporary file, run `migrate` there, run its threads inside that subprocess with one database connection per thread, and read the results back. The rest of the suite keeps pytest-django's default test database. This uses the existing `DJANGO_DB_PATH` setting and does not change `DATABASES` or the pytest config.

#### Scenario: Engine is SQLite
- **WHEN** a test reads `settings.DATABASES["default"]["ENGINE"]`
- **THEN** it equals `django.db.backends.sqlite3`

#### Scenario: Path follows DJANGO_DB_PATH
- **WHEN** `config.settings` is loaded in a subprocess with `DJANGO_DB_PATH` set to a temporary file path
- **THEN** `DATABASES["default"]["NAME"]` equals that path

#### Scenario: Write lock is taken before the re-read
- **WHEN** a test captures the SQL of an owner's membership `PATCH` with `CaptureQueriesContext`
- **THEN** the first statement after the change's transaction begins is an `UPDATE` of the organization's row
- **AND** every `SELECT` of memberships made for the change's checks comes after that `UPDATE`

#### Scenario: Caller's role is re-checked on the fresh read for every write of this component
- **WHEN** for each of these requests a hook the test installs in the service lowers the caller's membership after the request's first role check and before its transaction starts:
  - an owner's organization settings `PATCH`, with the owner changed to `admin`
  - an admin's product create, product `PATCH` with `{"active": false}`, price create and price `PATCH` with `{"active": false}`, with the admin changed to `member`
  - a member's customer create, customer `PATCH` and customer archive, with the member changed to `viewer`
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the organization, product, price and customer rows and the AuditLog row count match what the test read before the requests

#### Scenario: Caller removed before a write of this component
- **WHEN** a member posts a new customer, and a hook the test installs in the customer service deletes that member's membership after the request's first role check and before its transaction starts
- **THEN** the response is 404 with body `{"detail": "Not found."}`
- **AND** the customer count and the AuditLog row count match what the test read before the request

#### Scenario: Concurrency tests use a file-based database
- **WHEN** the concurrency tests of this component run under `uv run pytest -q`
- **THEN** each runs its threads in a subprocess whose `DATABASES["default"]["NAME"]` is a temporary file path that has been migrated
- **AND** `git diff main -- config/settings.py pyproject.toml` shows no change to `DATABASES` or `[tool.pytest.ini_options]`

# Capability: token-auth

## ADDED Requirements

### Requirement: Token login endpoint
`config/urls.py` SHALL route `POST /api/auth/token/` (R11 and R15 change). Given a valid username and password, it SHALL return `{"token": "<key>"}` with status 200. It needs no prior authentication.

#### Scenario: Valid credentials return a token
- **WHEN** a user with password `pw` posts `{"username": "<username>", "password": "pw"}` as JSON to `/api/auth/token/`
- **THEN** the response is 200 with a `token` string, and that string equals the key of the user's `Token` row

#### Scenario: Second login returns the same token
- **WHEN** the same user posts valid credentials again
- **THEN** the response is 200 with the same `token` value as before

#### Scenario: Token reaches a tenant endpoint
- **WHEN** a member of an organization sends `GET /api/orgs/<slug>/` with `Authorization: Token <key>`
- **THEN** the response is 200

### Requirement: Token login refuses bad credentials
`POST /api/auth/token/` SHALL refuse a wrong password, an unknown username, an inactive user or missing fields with 400.

#### Scenario: Wrong password
- **WHEN** a client posts a valid username with a wrong password
- **THEN** the response is 400 with body `{"non_field_errors": ["Unable to log in with provided credentials."]}` and no `token` key

#### Scenario: Unknown username
- **WHEN** a client posts a username that no account has
- **THEN** the response is 400 with body `{"non_field_errors": ["Unable to log in with provided credentials."]}`

#### Scenario: Inactive user
- **WHEN** a user with `is_active=False` posts their correct password
- **THEN** the response is 400 with body `{"non_field_errors": ["Unable to log in with provided credentials."]}`

#### Scenario: Missing password
- **WHEN** a client posts only `{"username": "<username>"}`
- **THEN** the response is 400 with body `{"password": ["This field is required."]}`

#### Scenario: GET is not allowed
- **WHEN** a client sends `GET /api/auth/token/`
- **THEN** the response is 405 with body `{"detail": "Method \"GET\" not allowed."}`

### Requirement: Invalid token is refused
A request carrying an `Authorization: Token` header with an unknown key SHALL be refused.

#### Scenario: Unknown token key
- **WHEN** a client sends `GET /api/orgs/<slug>/` with `Authorization: Token notarealkey`
- **THEN** the response is 401 with body `{"detail": "Invalid token."}`

### Requirement: Default user model and no signup
The default `django.contrib.auth` User model SHALL stay in use and `AUTH_USER_MODEL` SHALL NOT be overridden in `config/settings.py` (R21 unchanged). Accounts are created only through Django admin or `createsuperuser`; the API SHALL offer no route that creates a user.

#### Scenario: User model is the default
- **WHEN** a test reads `settings.AUTH_USER_MODEL`
- **THEN** it equals `auth.User`

#### Scenario: No signup route
- **WHEN** an anonymous client posts `{"username": "new", "password": "pw"}` to `/api/auth/register/`, `/api/users/` and `/api/signup/`
- **THEN** each response is 404 and no User row is created

#### Scenario: Account created with createsuperuser can log in
- **WHEN** `createsuperuser --noinput` creates a user with `DJANGO_SUPERUSER_PASSWORD` set, and that user posts their credentials to `/api/auth/token/`
- **THEN** the response is 200 with a `token`

# Capability: health-endpoint

## ADDED Requirements

### Requirement: Health endpoint stays anonymous and unchanged
`GET /api/health/` SHALL stay routed in `config/urls.py` to `health()` in `config/views.py` with permission `AllowAny`, returning `{"status": "ok"}` (R13 and R14 unchanged). The baseline is captured by the existing test `test_health_answers_without_login` in `tests/test_smoke.py` (R24), which this component SHALL NOT edit and which SHALL keep passing.

#### Scenario: Anonymous health check
- **WHEN** a client with no credentials sends `GET /api/health/`
- **THEN** the response is 200 with body `{"status": "ok"}` and `Content-Type: application/json`

#### Scenario: Existing smoke test is untouched and passes
- **WHEN** `uv run pytest -q tests/test_smoke.py::test_health_answers_without_login` runs on the PR branch
- **THEN** it passes, and `git diff main -- tests/test_smoke.py` run by the PR reviewer shows no change to that function

# Capability: tenant-access

## ADDED Requirements

### Requirement: Tenant router under /api/orgs/<org_slug>/
`config/urls.py` SHALL mount a tenant router at `/api/orgs/<org_slug>/` (R11 changes). Every tenant viewset in this and later components SHALL be registered on that router.

#### Scenario: This component's routes resolve
- **WHEN** a test resolves `/api/orgs/acme/`, `/api/orgs/acme/memberships/`, `/api/orgs/acme/customers/`, `/api/orgs/acme/products/`, `/api/orgs/acme/prices/` and `/api/orgs/acme/audit-log/`
- **THEN** each resolves to a view, with `org_slug` equal to `acme`

### Requirement: Organization resolved from the slug for every tenant request
A single base viewset or mixin SHALL resolve the organization and the caller's membership from `<org_slug>` once per request. Every tenant viewset SHALL use it (R20 changes).

#### Scenario: Member's request is resolved
- **WHEN** a member of organization `acme` sends `GET /api/orgs/acme/customers/`
- **THEN** the response is 200 and lists only customers of `acme`

### Requirement: Non-members and unknown slugs get the same 404
A request from an authenticated user who has no membership in the organization, or a request for a slug that no organization has, SHALL get 404, never 403. Both SHALL return the same body, `{"detail": "Not found."}`.

#### Scenario: Non-member is refused with 404
- **WHEN** a user who is a member of `beta` only sends `GET /api/orgs/acme/` and `GET /api/orgs/acme/customers/`
- **THEN** each response is 404 with body `{"detail": "Not found."}`

#### Scenario: Unknown slug
- **WHEN** a member of `acme` sends `GET /api/orgs/no-such-org/customers/`
- **THEN** the response is 404 with body `{"detail": "Not found."}`, byte-identical to the non-member response

#### Scenario: Non-member write is also 404
- **WHEN** a user who is not a member of `acme` posts a valid customer to `/api/orgs/acme/customers/`
- **THEN** the response is 404 with body `{"detail": "Not found."}` and no customer is created

#### Scenario: Cross-organization 404 on every viewset of this component
- **WHEN** a non-member of `acme` sends a request to the organization, memberships, customers, products, prices and audit-log endpoints of `acme`, and then a member of `acme` sends the same requests for slug `no-such-org`
- **THEN** every response is 404 with body `{"detail": "Not found."}`

### Requirement: Tenant querysets are filtered by the organization
Every tenant queryset SHALL be filtered by the resolved organization. An object id that belongs to another organization SHALL be treated as not found. A related-object id sent in a request body that belongs to another organization SHALL be refused exactly like an id that does not exist: 400 with body `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}`. This applies to every related field of every tenant serializer in this and later components, whenever the request sets that field. A related field that a component makes write-once, so that a value sent for it on update is not applied, whether the value is ignored or the request is refused, is not set by an update request and its value is not looked up; that component states what an id sent there on update receives. The price `product` field is such a field (see "A price can only be deactivated after creation").

The `Invalid pk` rule applies to request bodies only, not to query parameters. A list filter whose query parameter names a record by id, such as the `customer` and `invoice` list filters of later components, SHALL be applied to the resolved organization's rows only, in this and later components. An id of another organization's record, or an id that no record has, SHALL match nothing: the response is 200 with `count` 0, null `next` and `previous` and an empty `results`, never 400 and never 404. The audit log's `object_type` and `object_id` filters are not such filters: they do not look up the record they name, and their rule is stated in "Audit log filters by object type and id".

Every 404 from a tenant endpoint of this and later components that comes from a failed lookup SHALL have the body `{"detail": "Not found."}`. A failed lookup is an unknown or foreign slug, a caller who is not a member, an object id of another organization, or an id in the caller's own organization that does not exist. This replaces the framework's default lookup message, such as `No Customer matches the given query.`, which the tenant base viewset SHALL NOT pass on. The one exception is a page number past the end of a list: that 404 keeps the pagination body `{"detail": "Invalid page."}` (see "Page-number pagination at 50 per page"), and the tenant base viewset SHALL NOT rewrite it.

#### Scenario: Object of another organization through a member's own slug
- **WHEN** a user who is a member of both `acme` and `beta` sends `GET /api/orgs/acme/customers/<id>/` with the id of a `beta` customer
- **THEN** the response is 404 with body `{"detail": "Not found."}`

#### Scenario: Unknown id in the caller's own organization
- **WHEN** a member of `acme` sends `GET /api/orgs/acme/customers/<id>/`, `GET /api/orgs/acme/products/<id>/` and `GET /api/orgs/acme/memberships/<id>/` with an id that no row has
- **THEN** each response is 404 with body `{"detail": "Not found."}`, byte-identical to the response for a `beta` customer's id

#### Scenario: Page past the end is not rewritten
- **WHEN** `acme` has 1 customer and a member of `acme` sends `GET /api/orgs/acme/customers/?page=99`
- **THEN** the response is 404 with body `{"detail": "Invalid page."}`

#### Scenario: List never mixes organizations
- **WHEN** `acme` and `beta` each have one customer and a member of both lists `/api/orgs/acme/customers/`
- **THEN** `count` is 1 and the only result is the `acme` customer

#### Scenario: Related id of another organization in a body
- **WHEN** a user who is an admin of both `acme` and `beta` posts a price to `/api/orgs/acme/prices/` whose `product` is a `beta` product id
- **THEN** the response is 400 with body `{"product": ["Invalid pk \"<id>\" - object does not exist."]}` and no price is created

#### Scenario: Audit log filter value naming another organization's record or no audit row
- **WHEN** an owner of `acme` only lists `/api/orgs/acme/audit-log/?object_type=membership&object_id=<id of a beta membership that has audit rows>`, and then `/api/orgs/acme/audit-log/?object_type=membership&object_id=<an id that no acme audit row names>`
- **THEN** each response is 200 with `count` 0, null `next` and `previous` and an empty `results`

### Requirement: Role ranks and per-action minimum role
Roles SHALL rank `owner` > `admin` > `member` > `viewer`. Each tenant viewset SHALL declare a minimum role per action through the shared mechanism, and a caller whose role ranks below it SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. Safe methods (GET, HEAD, OPTIONS) with no declared minimum SHALL default to `viewer`. Unsafe actions that a viewset offers with no declared minimum SHALL default to `owner`. Other components declare their own minimums with this mechanism.

A method that a route does not offer SHALL be checked against the viewset's write minimum. The write minimum is the lowest minimum role that applies to any of the viewset's unsafe actions after the defaults above, or, for a viewset that offers no unsafe action, the minimum role of its reads. A caller whose role meets the write minimum SHALL get 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`. A caller below it SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. This one rule applies to every tenant viewset of this and later components. Anonymous callers still get 401 and non-members 404 before any role check.

Tenant viewsets of this and later components SHALL offer updates through `PATCH` only and SHALL NOT offer `PUT`, unless the component's spec states that a route offers `PUT`. A `PUT` that is not offered is answered under the rule for methods not offered above. In this component, no route offers `PUT`.

#### Scenario: Role below the minimum
- **WHEN** a viewer posts a valid customer to `/api/orgs/<slug>/customers/`, where the declared minimum is `member`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no customer is created

#### Scenario: Undeclared unsafe action falls back to owner
- **WHEN** a test-only tenant viewset declares no minimum for `create`, and an admin and then an owner post to it
- **THEN** the admin gets 403 with body `{"detail": "You do not have permission to perform this action."}` and the owner gets 201

#### Scenario: Undeclared read falls back to viewer
- **WHEN** a viewer sends `GET` to the same test-only viewset's list
- **THEN** the response is 200

#### Scenario: Method not offered, caller meets the write minimum
- **WHEN** a member sends `DELETE /api/orgs/<slug>/customers/<id>/` (customers write minimum `member`), and an admin sends `DELETE /api/orgs/<slug>/products/<id>/` (products write minimum `admin`)
- **THEN** the responses are 405 with bodies `{"detail": "Method \"DELETE\" not allowed."}`
- **AND** the customer and the product still exist

#### Scenario: Method not offered, caller below the write minimum
- **WHEN** a viewer sends `DELETE /api/orgs/<slug>/customers/<id>/`, and a member sends `POST /api/orgs/<slug>/audit-log/` (audit log write minimum `admin`)
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the customer still exists and the AuditLog row count is unchanged

#### Scenario: PUT is not offered on this component's viewsets
- **WHEN** a member sends `PUT` with all fields to a customer, an admin sends `PUT` with all fields to a product, and a viewer sends `PUT` with all fields to their own membership (memberships write minimum `viewer`); and then a viewer sends `PUT` to a customer and a member sends `PUT` to a product
- **THEN** the first three responses are 405 with body `{"detail": "Method \"PUT\" not allowed."}`
- **AND** the last two are 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the customer, the product and the membership match what the test read before the requests

### Requirement: Viewer reads this component's tenant data
A viewer SHALL be able to read the organization settings, memberships, customers, products and prices. The audit log is closed to viewers (see audit-log).

#### Scenario: Viewer reads
- **WHEN** a viewer sends `GET` to `/api/orgs/<slug>/`, `/memberships/`, `/customers/`, `/products/` and `/prices/` of their organization
- **THEN** each response is 200

#### Scenario: Viewer writes are refused
- **WHEN** a viewer sends a valid POST to customers, products, prices and memberships, and a valid PATCH to the organization
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}` and nothing in the database changes

### Requirement: Server-set fields are read-only
Fields that the server sets (organization, slug, timestamps, archived_at, audit fields) SHALL be read-only. Values the client sends for them SHALL be ignored, and the response SHALL show the server's values.

#### Scenario: Organization in a customer body is ignored
- **WHEN** a member of `acme` posts `{"name": "C", "email": "c@example.com", "organization": <id of beta>}` to `/api/orgs/acme/customers/`
- **THEN** the response is 201, and the created customer belongs to `acme`

# Capability: organization-settings

## ADDED Requirements

### Requirement: Any member reads organization settings
`GET /api/orgs/<slug>/` SHALL return the organization's `name`, `slug` and `payment_terms_days` to any member of any role (R16 changes, Q4, Q10).

#### Scenario: Viewer reads settings
- **WHEN** a viewer of `acme` sends `GET /api/orgs/acme/`
- **THEN** the response is 200 with body keys `name`, `slug` and `payment_terms_days`, holding the stored values

#### Scenario: Default payment terms
- **WHEN** an organization is created without `payment_terms_days` and a member reads its settings
- **THEN** `payment_terms_days` is 30

### Requirement: Only the owner changes settings
`PATCH /api/orgs/<slug>/` SHALL change `name` and `payment_terms_days` for an owner only. Admin, member and viewer SHALL get 403.

Settings PATCH is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged. Only then SHALL it re-read the caller's membership and the organization, and make the checks in the shared order against that fresh read. The PATCH writes the `organization.updated` row only when it changes `name` or `payment_terms_days` from the values of that fresh read. Of two concurrent settings PATCHes, each gets the response it would get had it run after the other: each is applied in turn, each that changes a value writes one row, and one whose values equal the committed ones gets 200 and writes no row. If the write lock still cannot be taken when SQLite's busy timeout expires, the PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, changing nothing and writing no audit row.

#### Scenario: Owner changes settings
- **WHEN** an owner sends `PATCH /api/orgs/acme/` with `{"name": "Acme Ltd", "payment_terms_days": 14}`
- **THEN** the response is 200 showing `name` "Acme Ltd" and `payment_terms_days` 14, and a following GET returns the same values

#### Scenario: Admin is refused
- **WHEN** an admin sends `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and `payment_terms_days` is unchanged

#### Scenario: Negative payment terms
- **WHEN** an owner sends `PATCH` with `{"payment_terms_days": -1}`
- **THEN** the response is 400 with body `{"payment_terms_days": ["Ensure this value is greater than or equal to 0."]}` and the value is unchanged

#### Scenario: Zero payment terms are allowed
- **WHEN** an owner sends `PATCH` with `{"payment_terms_days": 0}`
- **THEN** the response is 200 with `payment_terms_days` 0

#### Scenario: Two identical settings changes at the same time
- **WHEN** an organization on a file-based SQLite database has `payment_terms_days` 30, and a transactional test releases two threads together, each sending `PATCH` with `{"payment_terms_days": 14}` as an owner
- **THEN** both responses are 200 with `payment_terms_days` 14, and neither is 500
- **AND** exactly one new `organization.updated` AuditLog row exists

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside settings PATCH to raise `django.db.OperationalError("database is locked")`, and an owner sends `PATCH` with `{"payment_terms_days": 14}`
- **THEN** the response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`
- **AND** the organization's `name` and `payment_terms_days` and the AuditLog row count match what the test read before the request

### Requirement: Slug cannot be changed through the API
`slug` SHALL be read-only on `PATCH /api/orgs/<slug>/`.

#### Scenario: Slug in body is ignored
- **WHEN** an owner sends `PATCH /api/orgs/acme/` with `{"slug": "other", "name": "Acme 2"}`
- **THEN** the response is 200 with `slug` "acme" and `name` "Acme 2", and `GET /api/orgs/other/` returns 404

### Requirement: No API endpoint creates, replaces or deletes an organization
Organizations SHALL be created only in Django admin. The API SHALL offer no create route, and PUT and DELETE on `/api/orgs/<slug>/` SHALL not be offered. Under the tenant-access rule for methods not offered (write minimum `owner`), an owner gets 405, and an admin, member or viewer gets 403. This is an inference, because the inputs name no such endpoint.

#### Scenario: No create route
- **WHEN** an authenticated user posts `{"name": "New"}` to `/api/orgs/`
- **THEN** the response is 404 and no Organization row is created

#### Scenario: Delete is not allowed
- **WHEN** an owner sends `DELETE /api/orgs/acme/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the organization still exists

#### Scenario: PUT is not allowed
- **WHEN** an owner sends `PUT /api/orgs/acme/` with all fields
- **THEN** the response is 405 with body `{"detail": "Method \"PUT\" not allowed."}`

#### Scenario: Admin delete is refused with 403
- **WHEN** an admin sends `DELETE /api/orgs/acme/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the organization still exists

# Capability: memberships

## ADDED Requirements

### Requirement: Membership model
`Membership` SHALL link one user to one organization with a role of `owner`, `admin`, `member` or `viewer`, and SHALL be unique per user and organization (R17 changes).

#### Scenario: Duplicate membership is refused at the database
- **WHEN** a test creates a second `Membership` for the same user and organization
- **THEN** an `IntegrityError` is raised

### Requirement: Every member lists memberships
`GET /api/orgs/<slug>/memberships/` SHALL list every membership of the organization to any member, each with `id`, `username` and `role` (Q8).

#### Scenario: Viewer lists memberships
- **WHEN** a viewer of an organization with one owner, one admin and one viewer sends the list request
- **THEN** the response is 200 with `count` 3, and each result has `id`, `username` and `role`

### Requirement: Add a member by existing username
`POST /api/orgs/<slug>/memberships/` with `{"username", "role"}` SHALL create the membership at once, with no invite step (Q9). The minimum role is admin. The user is named by `username`, not by id, so a username that matches no user gets `{"username": ["No user with this username."]}` and never the shared `Invalid pk` body. When the named user already has a membership in the organization, that membership is the create's target: the admin-scope check looks at its current role and the role requested before the already-a-member check runs. An admin who posts the username of an existing `admin` or `owner`, with any role, therefore gets 403, and an admin who posts the username of an existing `member` or `viewer` with role `member` or `viewer` gets 400 with the already-a-member body. The order in which create's checks run, when a request fails more than one, is given in "The organization keeps at least one owner".

#### Scenario: Admin adds a member
- **WHEN** an admin posts `{"username": "<existing user>", "role": "member"}`
- **THEN** the response is 201 with that `username` and `role` "member"

#### Scenario: New membership takes effect at once
- **WHEN** the added user then sends `GET /api/orgs/<slug>/` with their token
- **THEN** the response is 200

#### Scenario: Unknown username
- **WHEN** an admin posts `{"username": "nobody", "role": "member"}` and no such user exists
- **THEN** the response is 400 with body `{"username": ["No user with this username."]}` and no membership is created

#### Scenario: User already a member
- **WHEN** an admin posts the username of a user who is already a member
- **THEN** the response is 400 with body `{"username": ["This user is already a member of this organization."]}` and the existing role is unchanged

#### Scenario: Invalid role
- **WHEN** an admin posts `{"username": "<existing user>", "role": "boss"}`
- **THEN** the response is 400 with body `{"role": ["\"boss\" is not a valid choice."]}`

#### Scenario: Member cannot add
- **WHEN** a member posts `{"username": "<existing user>", "role": "viewer"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`

#### Scenario: Unknown username with a role the admin may not grant
- **WHEN** an admin posts `{"username": "nobody", "role": "admin"}` and no such user exists
- **THEN** the response is 400 with body `{"username": ["No user with this username."]}` and no membership is created

#### Scenario: Existing member's username with a role the admin may not grant
- **WHEN** an admin posts `{"username": "<username of an existing member>", "role": "admin"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the existing membership's role is unchanged and the AuditLog row count matches what the test counted before the request

#### Scenario: Existing admin's or owner's username with a role the admin may grant
- **WHEN** an admin posts `{"username": "<username of another existing admin>", "role": "member"}`, and then `{"username": "<username of an existing owner>", "role": "viewer"}`
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** both existing memberships keep their roles and the AuditLog row count matches what the test counted before the requests

#### Scenario: Owner posts an existing admin's username
- **WHEN** an owner posts `{"username": "<username of an existing admin>", "role": "member"}`
- **THEN** the response is 400 with body `{"username": ["This user is already a member of this organization."]}`
- **AND** the existing membership's role is still `admin` and the AuditLog row count matches what the test counted before the request

#### Scenario: User deleted before the create's transaction
- **WHEN** an admin posts `{"username": "<existing user>", "role": "member"}`, and a hook the test installs in the membership service deletes that user after the request's first validation and before its transaction starts
- **THEN** the response is 400 with body `{"username": ["No user with this username."]}`
- **AND** no membership is created and the AuditLog row count matches what the test counted before the request

### Requirement: Admins manage only members and viewers
An admin SHALL be able to add, remove and change the role of memberships whose current and new roles are `member` or `viewer` only. Any admin request that creates, changes or removes an `admin` or `owner` membership other than their own removal SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. An admin SHALL NOT change their own role. This check looks at the target's current role and the role requested, whether or not the role would change: an admin's PATCH of their own or another admin's or owner's membership gets 403 even when the role sent equals the current role, or no role is sent.

#### Scenario: Admin changes a viewer to member
- **WHEN** an admin sends `PATCH /memberships/<id>/` with `{"role": "member"}` for a viewer
- **THEN** the response is 200 with `role` "member"

#### Scenario: Admin removes a viewer
- **WHEN** an admin sends `DELETE /memberships/<id>/` for a viewer
- **THEN** the response is 204 and the membership no longer appears in the list

#### Scenario: Admin cannot add an admin
- **WHEN** an admin posts `{"username": "<existing user>", "role": "admin"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no membership is created

#### Scenario: Admin cannot promote a member to admin
- **WHEN** an admin sends `PATCH` with `{"role": "admin"}` for a member
- **THEN** the response is 403 with the same body, and the member's role is unchanged

#### Scenario: Admin cannot change another admin
- **WHEN** an admin sends `PATCH` with `{"role": "member"}` or `DELETE` for another admin's membership
- **THEN** the response is 403 with the same body, and the membership list is unchanged

#### Scenario: Admin cannot raise their own role
- **WHEN** an admin sends `PATCH` with `{"role": "owner"}` for their own membership
- **THEN** the response is 403 with the same body, and their role is still `admin`

#### Scenario: Admin's unchanged-role PATCH of their own membership
- **WHEN** an admin sends `PATCH` with `{"role": "admin"}` for their own membership
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** their role is still `admin` and the AuditLog row count is unchanged

### Requirement: Owners manage every role
An owner SHALL be able to add, remove and change the role of memberships of any role, including admins and owners, subject to the last-owner rule.

#### Scenario: Owner adds an admin
- **WHEN** an owner posts `{"username": "<existing user>", "role": "admin"}`
- **THEN** the response is 201 with `role` "admin"

#### Scenario: Owner promotes an admin to owner
- **WHEN** an owner sends `PATCH` with `{"role": "owner"}` for an admin
- **THEN** the response is 200 and the list shows two owners

#### Scenario: Owner demotes themselves when another owner exists
- **WHEN** an organization has two owners and one sends `PATCH` with `{"role": "admin"}` for their own membership
- **THEN** the response is 200 and their role is `admin`

### Requirement: Anyone may leave the organization
Membership DELETE SHALL have minimum role `viewer`, so any member of any role SHALL be able to delete their own membership, subject to the last-owner rule. A member or viewer who deletes anyone else's membership SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. Membership PATCH SHALL have minimum role `admin`, so members and viewers SHALL get 403 with the same body on any role change, including a change to their own membership, and the role SHALL stay unchanged.

#### Scenario: Viewer leaves
- **WHEN** a viewer sends `DELETE /memberships/<own id>/`
- **THEN** the response is 204, and their next `GET /api/orgs/<slug>/` returns 404 with body `{"detail": "Not found."}`

#### Scenario: Member cannot remove someone else
- **WHEN** a member sends `DELETE` for a viewer's membership
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the viewer is still listed

#### Scenario: Viewer cannot raise their own role
- **WHEN** a viewer sends `PATCH /memberships/<own id>/` with `{"role": "owner"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** their role is still `viewer` and the AuditLog row count is unchanged

### Requirement: The organization keeps at least one owner
Through the API, a delete or role change that would lower the organization's owner count from one to zero, by deleting or demoting its only owner, SHALL be refused with 400 and body `{"detail": "The organization must keep at least one owner."}`. A change that does not lower the owner count is never refused by this rule, including in an organization that already has no owner, such as one created in Django admin with only an admin membership.

Every membership create, PATCH and DELETE SHALL follow the shared rule for guarded changes in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged. Only then SHALL it re-read the caller's membership, the target membership, for create the user named by `username`, and the owner count. For create, the target membership is the named user's existing membership in the organization, if the user has one; a create for a user with no membership has no target. Every check of this capability SHALL be made against that fresh read, not against a role or membership read earlier in the request. Field validation that reads no stored state, such as a missing field or an invalid `role` choice, runs after the request's first role check and before the transaction. The checks run in this order, and the first that fails decides the response:
1. The caller no longer has a membership: 404 with body `{"detail": "Not found."}`.
2. The caller's current role no longer meets the action's minimum role: 403 with body `{"detail": "You do not have permission to perform this action."}`.
3. For PATCH and DELETE, the target membership no longer exists: 404 with body `{"detail": "Not found."}`. For create, the `username` matches no user on the fresh read, including a user deleted after the request's first validation: 400 with body `{"username": ["No user with this username."]}`, which replaces the shared `Invalid pk` body.
4. The target's current role, or the role requested, puts the change outside what the caller's current role may do under "Admins manage only members and viewers" and "Anyone may leave the organization": 403 with the body in item 2. For PATCH, the role requested is the role sent, or the target's current role when none is sent. For create, the role requested is the role sent, and the target's current role is checked only when the named user already has a membership, so an admin's create naming an existing `admin` or `owner` gets 403 whatever role is sent.
5. For create, the user is already a member: 400 with body `{"username": ["This user is already a member of this organization."]}`.
6. For PATCH, the role requested equals the target's current role: 200 showing the membership. Nothing is changed, no audit row is written, and the next check does not run.
7. The change would lower the owner count from one to zero: 400 with the last-owner body above.

A concurrent membership change therefore waits until the first one commits and then is checked against the committed state. When two owners reduce the owner count at once, the losing request gets the response of the first check above that fails on the fresh read, and only that response:
- When two owners each demote themselves, or each delete their own membership, the loser is still a member and still an owner, so the loser gets 400 with the last-owner body.
- When two owners remove each other, the first change has deleted the loser's own membership. The loser is then a non-member of the organization and gets 404 with body `{"detail": "Not found."}` under item 1, not 400 with the last-owner body. This follows the rule that a request for an organization the caller does not belong to gets 404 (see tenant-access), which comes before any role or owner-count check.
- When two owners demote each other, the first change has made the loser an `admin`, and an admin may not change an owner's membership, so the loser gets 403 with the body in item 2 under item 4.

A refused request SHALL NOT get a 500 or a database-locked error, and it SHALL write no change and no audit row. After both requests the organization SHALL still have at least one owner.

If the write lock still cannot be taken when SQLite's busy timeout expires, the membership create, PATCH or DELETE SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`. It changes no membership and writes no audit row.

This rule binds API requests. Django admin is an unscoped operator tool (Q11) and is not held to it. An organization created in admin has no owner until the operator adds an owner membership there (see operator-admin). Only Django admin can give an owner to an organization that has none. An organization with no membership is reachable by no API user.

#### Scenario: Last owner leaves
- **WHEN** the only owner sends `DELETE /memberships/<own id>/`
- **THEN** the response is 400 with body `{"detail": "The organization must keep at least one owner."}` and the list still shows them as `owner`

#### Scenario: Last owner demotes themselves
- **WHEN** the only owner sends `PATCH` with `{"role": "admin"}` for their own membership
- **THEN** the response is 400 with the same body and their role is still `owner`

#### Scenario: Owner removes the other owner
- **WHEN** an organization has two owners and one deletes the other's membership
- **THEN** the response is 204 and the list shows one owner

#### Scenario: Organization with no owner allows changes that keep the owner count
- **WHEN** an organization is created in Django admin with one `admin` membership for user A and no owner, and A adds an existing user as `viewer`, then removes that viewer, then deletes their own membership
- **THEN** the responses are 201, 204 and 204, and none is 400
- **AND** the organization then has no membership

#### Scenario: Two owners demote themselves at the same time
- **WHEN** an organization on a file-based SQLite database has exactly two owners, and a transactional test releases two threads together, each sending `PATCH` with `{"role": "admin"}` for its own owner's membership
- **THEN** one response is 200 and the other is 400 with body `{"detail": "The organization must keep at least one owner."}`, and neither is 500
- **AND** the list shows exactly one owner, and exactly one new `membership.updated` AuditLog row exists

#### Scenario: Two owners remove each other at the same time
- **WHEN** an organization on a file-based SQLite database has exactly two owners, and a transactional test releases two threads together, each sending `DELETE` for the other owner's membership
- **THEN** one response is 204 and the other is 404 with body `{"detail": "Not found."}`, and neither is 400 or 500
- **AND** the list shows exactly one owner, and exactly one new `membership.deleted` AuditLog row exists

#### Scenario: Two owners demote each other at the same time
- **WHEN** an organization on a file-based SQLite database has exactly two owners, and a transactional test releases two threads together, each sending `PATCH` with `{"role": "admin"}` for the other owner's membership
- **THEN** one response is 200 and the other is 403 with body `{"detail": "You do not have permission to perform this action."}`, and neither is 500
- **AND** the list shows exactly one owner, and exactly one new `membership.updated` AuditLog row exists

#### Scenario: Two identical role changes at the same time
- **WHEN** a viewer's membership on a file-based SQLite database is PATCHed by two threads that a transactional test releases together, each sending `{"role": "member"}` as an owner
- **THEN** both responses are 200 with `role` "member", and neither is 500
- **AND** exactly one new `membership.updated` AuditLog row exists, with from_state `viewer` and to_state `member`

#### Scenario: Caller's role is re-checked on the fresh read
- **WHEN** an owner sends `PATCH` with `{"role": "admin"}` for a member, and a hook the test installs in the membership service changes that owner's membership to `viewer` after the request's first role check and before its transaction starts
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the member's role is still `member`, and the AuditLog row count matches what the test counted before the request

#### Scenario: Target removed before the change is made
- **WHEN** an admin sends `PATCH` with `{"role": "member"}` for a viewer, and a hook the test installs in the membership service deletes that viewer's membership after the request's lookup and before its transaction starts
- **THEN** the response is 404 with body `{"detail": "Not found."}`
- **AND** no Membership row exists for that viewer, and the AuditLog row count matches what the test counted before the hook ran

#### Scenario: Target's role changed before the change is made
- **WHEN** an admin sends `DELETE` for a member, and a hook the test installs in the membership service changes that member's role to `admin` after the request's lookup and before its transaction starts
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the membership still exists with role `admin`

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside the membership service to raise `django.db.OperationalError("database is locked")`, and an owner sends a membership `POST` for an existing non-member, a `PATCH` with `{"role": "viewer"}` for a member, and a `DELETE` for that member
- **THEN** each response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and none is 500
- **AND** the membership list and the AuditLog row count match what the test read before the requests

#### Scenario: Organization without an owner
- **WHEN** an organization is created in Django admin with no membership, and any authenticated user sends `GET /api/orgs/<its slug>/`
- **THEN** the response is 404 with body `{"detail": "Not found."}`

### Requirement: Username is fixed on an existing membership
`PATCH` on a membership SHALL change only `role`. A `username` value in the body SHALL be ignored. `PUT` on a membership SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `viewer`, the minimum of membership DELETE), every member of the organization gets 405.

#### Scenario: Username in PATCH is ignored
- **WHEN** an owner sends `PATCH` with `{"username": "someone-else", "role": "viewer"}` for a member
- **THEN** the response is 200, `role` is "viewer" and `username` is the original user's

#### Scenario: PUT on a membership is not offered
- **WHEN** an owner sends `PUT /memberships/<id>/` with `{"username": "<username>", "role": "viewer"}` for a member
- **THEN** the response is 405 with body `{"detail": "Method \"PUT\" not allowed."}` and the member's role is still `member`

### Requirement: Membership changes write audit rows
Creating, updating and deleting a membership SHALL each write exactly one audit row through `record_event`, in the same transaction as the change. The actions are `membership.created` (from_state null, to_state the role), `membership.updated` (from_state the old role, to_state the new role) and `membership.deleted` (from_state the role, to_state null). For `membership.deleted`, the row's `object_id` and `data` follow the delete rule of "record_event helper": they are the deleted membership's id and its read output as it was just before the delete. A PATCH is an update only when it changes the role from the value of the fresh read; a PATCH whose role, or absence of a role, leaves the role as it is gets 200 and writes no row. Refused requests SHALL write no row. Membership changes made in Django admin write the same rows, as stated in operator-admin.

#### Scenario: Add writes one row
- **WHEN** an admin adds a member
- **THEN** exactly one new `AuditLog` row exists with action `membership.created`, actor the admin, object_type `membership`, object_id the new id, from_state null and to_state `member`

#### Scenario: Role change writes one row
- **WHEN** an owner changes a viewer to member
- **THEN** exactly one new row exists with action `membership.updated`, from_state `viewer` and to_state `member`

#### Scenario: Removal writes one row
- **WHEN** an admin removes a viewer
- **THEN** exactly one new row exists with action `membership.deleted`, object_type `membership`, object_id the removed membership's id, from_state `viewer` and to_state null

#### Scenario: PATCH that leaves the role unchanged writes no row
- **WHEN** an owner sends `PATCH` with `{"role": "viewer"}` for a viewer, and then `PATCH` with only `{"username": "someone-else"}` for the same viewer
- **THEN** each response is 200 with `role` "viewer" and the original `username`
- **AND** the AuditLog row count matches what the test counted before the requests

#### Scenario: Audit failure rolls back the change
- **WHEN** a test patches `record_event` to raise an exception and an admin adds a member
- **THEN** no new Membership row and no new AuditLog row exist afterwards

#### Scenario: Refused change writes nothing
- **WHEN** the last owner's demotion is refused with 400
- **THEN** the AuditLog row count is unchanged

# Capability: customers

## ADDED Requirements

### Requirement: Customer CRUD for members and above
`/api/orgs/<slug>/customers/` SHALL let a member, admin or owner create (POST) and edit (PATCH) customers with `name` and `email`. Every member can list and retrieve. Each customer shows `id`, `name`, `email` and `archived_at`. DELETE and PUT SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `member`), a member, admin or owner gets 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`, and a viewer gets 403.
- `name` and `email` SHALL both be required on create. Neither SHALL be null or blank, on create or on PATCH; the `Customer` model SHALL store both as non-null fields that do not allow blank values.
- A missing field SHALL get 400 with `["This field is required."]` under that field's key, and an empty string SHALL get 400 with `["This field may not be blank."]` under that field's key. No customer is created or changed.

#### Scenario: Member creates a customer
- **WHEN** a member posts `{"name": "Acme Buyer", "email": "buyer@example.com"}`
- **THEN** the response is 201 with that name and email and `archived_at` null

#### Scenario: Member edits a customer
- **WHEN** a member sends `PATCH /customers/<id>/` with `{"name": "New Name"}`
- **THEN** the response is 200 with `name` "New Name"

#### Scenario: Invalid email
- **WHEN** a member posts `{"name": "X", "email": "not-an-email"}`
- **THEN** the response is 400 with body `{"email": ["Enter a valid email address."]}`

#### Scenario: Name and email are required
- **WHEN** a member posts `{}`
- **THEN** the response is 400 with body `{"name": ["This field is required."], "email": ["This field is required."]}` and no customer is created

#### Scenario: Blank email or name is refused
- **WHEN** a member posts `{"name": "X", "email": ""}`, and then `{"name": "", "email": "x@example.com"}`
- **THEN** the first response is 400 with body `{"email": ["This field may not be blank."]}`, the second is 400 with body `{"name": ["This field may not be blank."]}`, and no customer is created

#### Scenario: Email cannot be cleared by PATCH
- **WHEN** a member sends `PATCH /customers/<id>/` with `{"email": ""}`
- **THEN** the response is 400 with body `{"email": ["This field may not be blank."]}` and the customer's email is unchanged

#### Scenario: Delete is refused
- **WHEN** an owner sends `DELETE /customers/<id>/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the customer still exists

#### Scenario: Viewer delete is refused with 403
- **WHEN** a viewer sends `DELETE /customers/<id>/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the customer still exists

### Requirement: Customer email is unique per organization, ignoring case
Two customers of one organization SHALL NOT share an email when compared case-insensitively. A clash SHALL get 400 with body `{"email": ["A customer with this email already exists in this organization."]}`. The same email in another organization SHALL be allowed. Because every customer has a non-blank email (see Customer CRUD for members and above), the rule covers every customer of the organization, archived or not, and there are no empty emails to exempt.

The rule SHALL hold under concurrent creates and edits. Customer create and PATCH follow the shared rule for guarded changes in "SQLite stays the database": the transaction first takes SQLite's write lock with an update to the organization's row that leaves its values unchanged, then re-reads the caller's membership and, for PATCH, the customer, and makes the checks in the shared order, ending with the clash check, against that fresh read. A database constraint, `UniqueConstraint(Lower("email"), "organization")`, SHALL also hold the rule. A create or PATCH that loses a race with a concurrent clashing write, or whose clash is caught only by the database constraint, SHALL get the same 400 body and change nothing. It SHALL NOT get a 500. If the write lock still cannot be taken when SQLite's busy timeout expires, the create or PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and it changes no customer.

#### Scenario: Same email in different case
- **WHEN** a customer `buyer@example.com` exists and a member posts a customer with `Buyer@Example.COM`
- **THEN** the response is 400 with body `{"email": ["A customer with this email already exists in this organization."]}` and the organization still has one customer with that email

#### Scenario: Edit into a clash
- **WHEN** a member sends `PATCH` changing a second customer's email to `BUYER@example.com`
- **THEN** the response is 400 with the same body and the second customer's email is unchanged

#### Scenario: Same email in another organization
- **WHEN** a member of `beta` posts a customer with `buyer@example.com`, which exists in `acme`
- **THEN** the response is 201

#### Scenario: Database refuses a clash
- **WHEN** a test saves, through the ORM, a second `acme` customer whose email is `BUYER@EXAMPLE.COM` while `acme` has `buyer@example.com`
- **THEN** an `IntegrityError` is raised

#### Scenario: Clash caught only by the database is still a 400
- **WHEN** a test patches the serializer's email clash check to pass, `acme` has a customer `buyer@example.com`, and a member posts a customer with `Buyer@Example.com`
- **THEN** the response is 400 with body `{"email": ["A customer with this email already exists in this organization."]}`, not 500
- **AND** the organization still has one customer with that email

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside customer create and PATCH to raise `django.db.OperationalError("database is locked")`, and a member posts a new customer and sends `PATCH` with `{"name": "New Name"}` to an existing one
- **THEN** each response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and neither is 500
- **AND** the customer count and the existing customer's fields match what the test read before the requests

### Requirement: Archive a customer
`POST /api/orgs/<slug>/customers/<id>/archive/` SHALL set `archived_at` to the current time for member and above. `archived_at` SHALL be read-only on create and PATCH. Archiving an already archived customer SHALL get 400 with body `{"detail": "Customer is already archived."}`. The archive request itself SHALL change only `archived_at`; it changes no existing invoice or subscription of the customer. Refusing new invoices and subscriptions for archived customers, including draft edits and finalize of drafts whose customer has since been archived, and what later billing does with subscriptions of archived customers, are specified by the components that add invoices and subscriptions.

Archive is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the customer's row that leaves its values unchanged, then re-read the caller's membership and the customer, and make the checks in the shared order, ending with the `archived_at` check, against that fresh read. Of two concurrent archives of the same customer, the loser gets 400 with body `{"detail": "Customer is already archived."}`, changes nothing and writes no audit row. If the write lock still cannot be taken when SQLite's busy timeout expires, the archive SHALL be rolled back and SHALL get 409 with body `{"detail": "The customer is being changed by another request. Try again."}`, leaving `archived_at` unchanged and writing no audit row.

#### Scenario: Member archives
- **WHEN** a member posts to the archive route of an active customer
- **THEN** the response is 200 with a non-null `archived_at`

#### Scenario: Archive twice
- **WHEN** a member posts to the archive route of an archived customer
- **THEN** the response is 400 with body `{"detail": "Customer is already archived."}` and `archived_at` is unchanged

#### Scenario: Viewer cannot archive
- **WHEN** a viewer posts to the archive route
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and `archived_at` stays null

#### Scenario: archived_at in PATCH is ignored
- **WHEN** a member sends `PATCH` with `{"archived_at": "2026-01-01T00:00:00Z"}` on an active customer
- **THEN** the response is 200 with `archived_at` null

#### Scenario: Two archives at the same time
- **WHEN** a customer on a file-based SQLite database is active, and a transactional test releases two threads together, each posting to its archive route as a member
- **THEN** one response is 200 and the other is 400 with body `{"detail": "Customer is already archived."}`, and neither is 500
- **AND** exactly one `customer.archived` AuditLog row exists for the customer

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the customer-row update inside archive to raise `django.db.OperationalError("database is locked")`, and a member posts to the archive route of an active customer
- **THEN** the response is 409 with body `{"detail": "The customer is being changed by another request. Try again."}`
- **AND** `archived_at` is still null and the AuditLog row count matches what the test counted before the request

### Requirement: Customer list hides archived customers and filters
The customer list SHALL leave out archived customers unless `?include_archived=true` is given. It SHALL filter by `?email=` (exact match, ignoring case) and by `?archived=true|false`. When `archived` is given, it alone decides which customers are listed. Retrieving an archived customer by id SHALL still return 200.

#### Scenario: Default list hides archived
- **WHEN** an organization has one active and one archived customer and a viewer lists customers
- **THEN** `count` is 1 and the result is the active customer

#### Scenario: include_archived shows both
- **WHEN** the viewer lists with `?include_archived=true`
- **THEN** `count` is 2

#### Scenario: archived=true lists only archived
- **WHEN** the viewer lists with `?archived=true`
- **THEN** `count` is 1 and the result is the archived customer

#### Scenario: Email filter ignores case
- **WHEN** the viewer lists with `?email=BUYER@EXAMPLE.COM` and the active customer's email is `buyer@example.com`
- **THEN** `count` is 1 and the result is that customer

#### Scenario: Archived customer is still retrievable
- **WHEN** the viewer sends `GET /customers/<archived id>/`
- **THEN** the response is 200 with a non-null `archived_at`

# Capability: catalog

## ADDED Requirements

### Requirement: Products are managed by admins and owners
`/api/orgs/<slug>/products/` SHALL let admin and owner create (POST) and edit (PATCH) products with `name` and `active` (default true). Every member can list and retrieve. Member and viewer writes SHALL get 403. DELETE and PUT SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `admin`), an admin or owner gets 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`, and a member or viewer gets 403. Deactivating a product SHALL change only its `active` flag; it does not deactivate its prices. Its effect on new subscriptions and renewals is specified by `subscriptions-billing`.

Product create and PATCH are guarded changes under the shared rule in "SQLite stays the database". Product create SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged, then re-read the caller's membership and make the checks in the shared order against that fresh read. Product PATCH SHALL first take the write lock with an update to the product's row that leaves its values unchanged, then re-read the caller's membership and the product and make the checks in the shared order against that fresh read. A PATCH writes the `product.deactivated` or `product.activated` row only when it changes `active` from the value of that fresh read. Of two concurrent PATCHes that set `active` to the same value on the same product, both get 200 showing that value, and only the one that changes `active` writes a row. If the write lock still cannot be taken when SQLite's busy timeout expires, the request SHALL be rolled back, change nothing and write no audit row: a create gets 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and a PATCH gets 409 with body `{"detail": "The product is being changed by another request. Try again."}`.

#### Scenario: Admin creates a product
- **WHEN** an admin posts `{"name": "Hosting"}`
- **THEN** the response is 201 with `name` "Hosting" and `active` true

#### Scenario: Admin deactivates a product
- **WHEN** an admin sends `PATCH /products/<id>/` with `{"active": false}`
- **THEN** the response is 200 with `active` false

#### Scenario: Member is refused
- **WHEN** a member posts `{"name": "Hosting"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no product is created

#### Scenario: Delete is not offered
- **WHEN** an admin sends `DELETE /products/<id>/`, and then a member sends the same request
- **THEN** the admin gets 405 with body `{"detail": "Method \"DELETE\" not allowed."}`, the member gets 403 with body `{"detail": "You do not have permission to perform this action."}`, and the product still exists

#### Scenario: Two product deactivations at the same time
- **WHEN** an active product on a file-based SQLite database is deactivated by two threads that a transactional test releases together, each sending `PATCH` with `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one `product.deactivated` AuditLog row exists for the product

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside product create and the product-row update inside product PATCH to raise `django.db.OperationalError("database is locked")`, and an admin posts `{"name": "Hosting"}` and sends `PATCH` with `{"active": false}` on an active product
- **THEN** the create response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}` and the PATCH response is 409 with body `{"detail": "The product is being changed by another request. Try again."}`, and neither is 500
- **AND** the product count, the existing product's `active` and the AuditLog row count match what the test read before the requests

### Requirement: Price creation and validation
`/api/orgs/<slug>/prices/` SHALL let admin and owner create prices with `product`, `currency`, `unit_amount`, `type` and, for recurring prices, `interval` and `interval_count`. `active` defaults to true. Every member can list and retrieve. Member and viewer writes SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`.
- `currency` SHALL be three letters and stored upper case. Any other value gets 400 with body `{"currency": ["Currency must be a 3-letter code."]}`.
- `unit_amount` SHALL be an integer ≥ 0 in minor units.
- `type` SHALL be `one_off` or `recurring`.
- A recurring price SHALL need `interval` (`month` or `year`) and `interval_count` ≥ 1. A one-off price SHALL have both null.
- `product` SHALL be a product of the same organization.

Price create is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged, then re-read the caller's membership and the product, and make the checks in the shared order against that fresh read. A product that no longer exists gets the related-field 400 on `product`. If the write lock still cannot be taken when SQLite's busy timeout expires, the create SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and no price is created.

#### Scenario: One-off price with lower-case currency
- **WHEN** an admin posts `{"product": <id>, "currency": "usd", "unit_amount": 1999, "type": "one_off"}`
- **THEN** the response is 201 with `currency` "USD", `unit_amount` 1999, `interval` null, `interval_count` null and `active` true

#### Scenario: Recurring price
- **WHEN** an admin posts `{"product": <id>, "currency": "EUR", "unit_amount": 500, "type": "recurring", "interval": "month", "interval_count": 1}`
- **THEN** the response is 201 with those values

#### Scenario: Bad currency
- **WHEN** an admin posts a price with `currency` "US1" or "USDX"
- **THEN** each response is 400 with body `{"currency": ["Currency must be a 3-letter code."]}`

#### Scenario: Non-integer amount
- **WHEN** an admin posts a price with `unit_amount` "10.5"
- **THEN** the response is 400 with body `{"unit_amount": ["A valid integer is required."]}`

#### Scenario: Negative amount
- **WHEN** an admin posts a price with `unit_amount` -1
- **THEN** the response is 400 with body `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`

#### Scenario: Recurring price without interval
- **WHEN** an admin posts a recurring price with no `interval`
- **THEN** the response is 400 with body `{"interval": ["Required for recurring prices."]}`

#### Scenario: Recurring price with interval_count 0
- **WHEN** an admin posts a recurring price with `interval_count` 0
- **THEN** the response is 400 with body `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`

#### Scenario: One-off price with an interval
- **WHEN** an admin posts a one-off price with `interval` "month"
- **THEN** the response is 400 with body `{"interval": ["Must be empty for one-off prices."]}`

#### Scenario: Product of another organization
- **WHEN** an admin of `acme` posts a price whose `product` is a `beta` product id
- **THEN** the response is 400 with body `{"product": ["Invalid pk \"<id>\" - object does not exist."]}` and no price is created

#### Scenario: Member is refused
- **WHEN** a member posts a valid price
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside price create to raise `django.db.OperationalError("database is locked")`, and an admin posts a valid price
- **THEN** the response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, not 500
- **AND** the price count matches what the test read before the request

### Requirement: A price can only be deactivated after creation
After creation, the only allowed change to a price SHALL be `PATCH` with `{"active": false}`. Any PATCH that changes another field, or that sets `active` to true, SHALL get 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}` and leave the price unchanged. PUT and DELETE SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `admin`), an admin or owner gets 405, and a member or viewer gets 403.

Every field other than `active` that a PATCH sends is compared with the price's stored value on the fresh read, after parsing it the way create parses it: `currency` is compared upper-cased, so `usd` equals a stored `USD`, and `unit_amount` is compared as an integer. A value equal to the stored one is not a change. Any other value, valid or not, is a change and gets the 400 above. A price PATCH never gets a field-level validation body for a field other than `active`, such as `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}` or `{"currency": ["Currency must be a 3-letter code."]}`. Server-set fields are ignored as stated in "Server-set fields are read-only".

`product` is a write-once related field under "Tenant querysets are filtered by the organization". On PATCH its value is not looked up. A `product` equal to the price's current product id is not a change. Any other value, whether the id of another product of the same organization, the id of another organization's product or an id that no product has, is a change to another field and gets the 400 above. Such a request never gets the related-field `Invalid pk` body.

Price PATCH is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the price's row that leaves its values unchanged, then re-read the caller's membership and the price and make the checks in the shared order, ending with the checks above, against that fresh read. Of two concurrent `{"active": false}` PATCHes of the same active price, both get 200 with `active` false, and only the one that changes `active` writes the `price.deactivated` row. If the write lock still cannot be taken when SQLite's busy timeout expires, the PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The price is being changed by another request. Try again."}`, leaving the price unchanged and writing no audit row.

#### Scenario: Deactivate
- **WHEN** an admin sends `PATCH /prices/<id>/` with `{"active": false}`
- **THEN** the response is 200 with `active` false

#### Scenario: Edit the amount
- **WHEN** an admin sends `PATCH` with `{"unit_amount": 2500}`
- **THEN** the response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}` and `unit_amount` is unchanged

#### Scenario: Invalid value for another field
- **WHEN** an admin sends `PATCH` on an active `USD` price with `{"unit_amount": -1}`, then with `{"currency": "US1"}`, then with `{"interval_count": 0}`
- **THEN** each response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the price's fields match what the test read before the requests

#### Scenario: Value equal after parsing is not a change
- **WHEN** an admin sends `PATCH` with `{"currency": "usd", "unit_amount": 1999, "active": false}` on an active price whose stored `currency` is `USD` and `unit_amount` is 1999
- **THEN** the response is 200 with `currency` "USD", `unit_amount` 1999 and `active` false

#### Scenario: Product sent on PATCH
- **WHEN** an admin of `acme` sends `PATCH /prices/<id>/` with `{"product": <id of another acme product>}`, then with `{"product": <id of a beta product>}`, then with `{"product": <an id that no product has>}`
- **THEN** each response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the price's `product` and `active` are unchanged

#### Scenario: Reactivate
- **WHEN** an admin sends `PATCH` with `{"active": true}` on an inactive price
- **THEN** the response is 400 with the same body and `active` stays false

#### Scenario: Delete a price
- **WHEN** an owner sends `DELETE /prices/<id>/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the price still exists

#### Scenario: Member delete is refused with 403
- **WHEN** a member sends `DELETE /prices/<id>/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the price still exists

#### Scenario: Two deactivations at the same time
- **WHEN** an active price on a file-based SQLite database is deactivated by two threads that a transactional test releases together, each sending `PATCH` with `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one `price.deactivated` AuditLog row exists for the price

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the price-row update inside price PATCH to raise `django.db.OperationalError("database is locked")`, and an admin sends `PATCH` with `{"active": false}` on an active price
- **THEN** the response is 409 with body `{"detail": "The price is being changed by another request. Try again."}`
- **AND** the price is still active and the AuditLog row count matches what the test counted before the request

# Capability: audit-log

## ADDED Requirements

### Requirement: AuditLog model
`AuditLog` SHALL store organization, actor (a user, or null when written by a management command), action, object_type, object_id, from_state, to_state, data (JSON) and created_at.

#### Scenario: Row with no actor
- **WHEN** a test writes an audit row with `actor=None`
- **THEN** the row is saved with a null actor

### Requirement: record_event helper
A helper `record_event(organization, actor, action, obj, from_state, to_state, data)` SHALL write exactly one `AuditLog` row inside the caller's transaction. `object_type` SHALL be the lower-case model name of `obj` and `object_id` its primary key. `data` SHALL be the object's read serializer output, taken at the moment the row is written, inside the caller's transaction and after the change it records. It is a snapshot: later changes to the object SHALL NOT change the row. A test SHALL compare a row's `data` with the object's read output captured right after the event, not with a read made later in the test. This component owns the signature; `webhooks-store` extends it.

A delete is the one exception to taking `object_id` and `data` after the change, because the row no longer exists and Django clears a deleted instance's primary key. For a delete event, such as `membership.deleted`, the row's `object_id` SHALL be the deleted object's id and its `data` SHALL be the object's read serializer output as it was just before the delete. Both are captured inside the same transaction, after the write lock is taken and before the row is deleted, and the audit row is written in that transaction. A test of a delete event SHALL compare the row's `data` with the object's read output captured just before the delete.

#### Scenario: One row written
- **WHEN** a test calls `record_event` for a membership in one database transaction
- **THEN** exactly one AuditLog row exists with object_type `membership`, object_id the membership's id, and the given action, states and data

#### Scenario: Caller rollback removes the row
- **WHEN** a test calls `record_event` in one database transaction and then raises an exception inside that transaction
- **THEN** no AuditLog row exists afterwards

#### Scenario: Row keeps its snapshot
- **WHEN** a member archives a customer, the test captures the customer's read output right after that response, and the member then renames the customer
- **THEN** the `customer.archived` row's `data` equals the captured output, and its `name` is the name before the rename

#### Scenario: Delete row keeps the deleted id and the state before the delete
- **WHEN** the test captures a viewer's membership read output (`GET` on its detail route), an admin then deletes that membership, and the admin lists the audit log with `?object_type=membership&object_id=<deleted id>`
- **THEN** the list includes the `membership.deleted` row, whose `object_id` is the deleted id
- **AND** that row's `data` equals the output the test captured before the delete, including its `id`

### Requirement: Other audited changes of this component
Besides the membership changes in "Membership changes write audit rows", this component SHALL write exactly one audit row through `record_event` for each change below, in the same transaction as the change, with the requesting user as actor:

| Action | Written when | Object | from_state | to_state |
|---|---|---|---|---|
| `organization.updated` | an owner's PATCH changes `name` or `payment_terms_days` | the organization | null | null |
| `customer.archived` | a customer is archived | the customer | `active` | `archived` |
| `product.deactivated` | a PATCH changes a product's `active` from true to false | the product | `active` | `inactive` |
| `product.activated` | a PATCH changes a product's `active` from false to true | the product | `inactive` | `active` |
| `price.deactivated` | a PATCH changes a price's `active` from true to false | the price | `active` | `inactive` |

No other change of this component is audited. Creating or editing customers, creating products and prices, and editing a product's `name` write no audit row. A PATCH that changes none of the values in the table writes no row. Whether a PATCH changes a value is decided against the fresh read made under the write lock, as each change's requirement states, so concurrent PATCHes that set the same value write one row between them. Refused requests write no row. These actions are not webhook event types.

#### Scenario: Archive writes one row
- **WHEN** a member archives a customer
- **THEN** exactly one new AuditLog row exists with action `customer.archived`, actor the member, object_type `customer`, object_id the customer's id, from_state `active` and to_state `archived`

#### Scenario: Settings change writes one row
- **WHEN** an owner sends `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}` while the value is 30
- **THEN** exactly one new AuditLog row exists with action `organization.updated`, actor the owner, object_type `organization`, from_state null and to_state null, and its `data` shows `payment_terms_days` 14

#### Scenario: Deactivations write one row each
- **WHEN** an admin deactivates an active product and then an active price
- **THEN** exactly one new `product.deactivated` row and one new `price.deactivated` row exist, each with from_state `active` and to_state `inactive`

#### Scenario: Unaudited and refused changes write nothing
- **WHEN** a member creates and renames a customer, an admin creates a product and a price, and an admin's `PATCH` with `{"unit_amount": 2500}` on a price is refused with 400
- **THEN** the AuditLog row count matches what the test counted before the requests

### Requirement: Admins and owners read the audit log
`GET /api/orgs/<slug>/audit-log/` SHALL list the organization's audit rows newest first (by `created_at`, then `id`, descending) to admins and owners (R19 changes). Each row shows `id`, `actor` (username or null), `action`, `object_type`, `object_id`, `from_state`, `to_state`, `data` and `created_at`. Members and viewers SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. Rows of other organizations SHALL never appear.

#### Scenario: Newest first
- **WHEN** three membership changes are made in order and an admin lists the audit log
- **THEN** the response is 200 and the results show the third change first and the first change last

#### Scenario: Member and viewer are refused
- **WHEN** a member and then a viewer send `GET /api/orgs/<slug>/audit-log/`
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`

#### Scenario: Other organization's rows are hidden
- **WHEN** `beta` has audit rows and an owner of `acme` lists `/api/orgs/acme/audit-log/`
- **THEN** no result belongs to `beta`

### Requirement: Audit log filters by object type and id
The audit log list SHALL filter by `?object_type=` and `?object_id=`. Both filters select only among the resolved organization's audit rows, by comparing the values stored on those rows; they do not look up the record the values name, so whether that record still exists, or which organization it belongs to, does not matter. Filtering by the id of a record that has since been deleted returns the organization's audit rows for it. A value that matches none of the organization's audit rows returns 200 with `count` 0, null `next` and `previous` and an empty `results`, never 400 and never 404. When `object_id` is given without `object_type`, it matches the organization's rows of every object type with that `object_id`.

#### Scenario: Filter to one membership
- **WHEN** two memberships each have audit rows and an admin lists with `?object_type=membership&object_id=<first id>`
- **THEN** every result has object_type `membership` and object_id equal to the first id, and `count` equals that membership's row count

#### Scenario: Filter by the id of a deleted record
- **WHEN** an admin adds a viewer and then deletes that membership, and lists with `?object_type=membership&object_id=<deleted id>`
- **THEN** the response is 200 with `count` 2, listing the `membership.deleted` row first and the `membership.created` row second

#### Scenario: Filter value that matches no row of the organization
- **WHEN** an owner of `acme` lists with `?object_type=customer&object_id=<an id that no acme audit row names>`
- **THEN** the response is 200 with `count` 0, null `next` and `previous` and an empty `results`

### Requirement: Audit log is read-only through the API
POST, PUT, PATCH and DELETE on the audit log SHALL not be offered and SHALL change no row. Under the tenant-access rule for methods not offered (write minimum `admin`, the audit log's read minimum), admins and owners get 405, and members and viewers get 403.

#### Scenario: Owner tries to write
- **WHEN** an owner sends `POST /audit-log/`, and `PATCH` and `DELETE` on `/audit-log/<id>/`
- **THEN** each response is 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}` and the AuditLog rows are unchanged

#### Scenario: Admin and member try to write
- **WHEN** an admin and then a member send `DELETE /audit-log/<id>/`
- **THEN** the admin gets 405 with body `{"detail": "Method \"DELETE\" not allowed."}`, the member gets 403 with body `{"detail": "You do not have permission to perform this action."}`, and the AuditLog rows are unchanged

# Capability: operator-admin

## ADDED Requirements

### Requirement: Every model of this component is registered in Django admin, unscoped
Django admin SHALL register `Organization`, `Membership`, `Customer`, `Product`, `Price` and `AuditLog`, alongside the existing User and Group (R12 changes, default of Q11). Admin SHALL show rows of every organization with no tenant scoping and SHALL stay limited to staff and superusers. Later components register their models under this rule.

Deletes in admin are bound by the foreign keys' `on_delete` rules:
- Every foreign key, in this and later components, that points at `Organization`, `Customer`, `Product` or `Price` SHALL use `on_delete=PROTECT`.
- The foreign keys from `Membership` and `AuditLog` to `User` SHALL use `on_delete=PROTECT`.

Deleting an organization, customer, product, price or user is therefore refused, in admin and in code, while any of those records references it. An operator who wants to stop a user signing in sets `is_active` to false instead. Memberships and audit rows are never deleted, cleared or reassigned by deleting a user or an organization. `AuditLog` SHALL be read-only in admin: staff can view its changelist and rows but cannot add, change or delete them.

Staff can add and change rows of the other five models of this component in admin, within these limits:
- On the change pages of `Membership`, `Customer`, `Product` and `Price`, `organization` SHALL be read-only, so a row never moves to another organization after it is added. On the `Membership` change page, and in existing rows of the `Organization` membership inline, `user` SHALL also be read-only, so only `role` can be changed.
- A price SHALL be immutable in admin as it is through the API (see "A price can only be deactivated after creation"). On the `Price` change page every field except `active` SHALL be read-only, and values posted for them are not applied. A save that sets `active` from false to true SHALL be refused with a form error and change nothing. Staff SHALL NOT delete a price in admin, whether or not any record references it: the `Price` admin offers no delete, and a posted delete confirmation gets 403 and changes nothing.
- The `Price` add page SHALL apply the field rules of "Price creation and validation" to `currency`, `unit_amount`, `type`, `interval` and `interval_count`, and SHALL refuse a `product` whose organization differs from the price's organization. Each refusal is a form error with the message the API gives for that field, and no price is saved.

Other admin edits are held to the database constraints and the `on_delete` rules, not to this component's API rules; for example, the last-owner rule does not apply. Membership adds, role changes and deletes made in admin, including through the `Organization` inline, SHALL each write one audit row through `record_event` in the same transaction as the change, with the staff user as actor and the action, states, `object_id` and `data` given in "Membership changes write audit rows". An admin save that leaves a membership's role unchanged writes no row. Other admin edits of this component write no audit row. Each later component states, for each of its own models, whether Django admin may add, change or delete it, and whether admin edits are held to that component's rules.

The `Organization` add and change pages SHALL offer an inline for memberships. The operator adds an organization's first owner through it, or through the `Membership` add page.

#### Scenario: Superuser sees every changelist
- **WHEN** a superuser with a session login sends `GET` to the admin changelist of each of the six models
- **THEN** each response is 200

#### Scenario: Admin is not tenant-scoped
- **WHEN** customers exist in `acme` and `beta` and a superuser opens the Customer changelist
- **THEN** the page lists customers of both organizations

#### Scenario: Non-staff user is kept out
- **WHEN** a user with `is_staff=False` logs in at `/admin/login/`
- **THEN** login is refused and `GET /admin/` redirects to `/admin/login/`

#### Scenario: Organization created in admin
- **WHEN** a superuser posts the Organization add form with name "Acme" and slug "acme"
- **THEN** an Organization with slug "acme" and `payment_terms_days` 30 exists

#### Scenario: First owner added in admin
- **WHEN** a superuser posts the Organization add form with name "Acme", slug "acme" and one membership inline row for user U with role `owner`, and U then sends `GET /api/orgs/acme/` and `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}` with their token
- **THEN** both responses are 200, and the membership list shows U as `owner`

#### Scenario: Membership changes in admin are audited
- **WHEN** a superuser posts the Organization add form for "acme" with one membership inline row for user U with role `owner`, then adds a membership for user V with role `viewer` on the Membership add page, changes V's role to `member` on its change page, saves V's change page again with role `member`, and deletes V's membership in admin
- **THEN** exactly one `membership.created` row exists for U's membership and one for V's, each with the superuser as actor, from_state null and to_state the role
- **AND** exactly one `membership.updated` row exists for V's membership, with from_state `viewer` and to_state `member`, and the second save wrote no row
- **AND** exactly one `membership.deleted` row exists with object_id V's former membership id, from_state `member` and to_state null

#### Scenario: Price is immutable in admin
- **WHEN** a superuser posts the change form of an active `acme` price with a different `unit_amount`, `currency`, `type`, `interval`, `interval_count`, `product` and `organization`, then posts it with `active` false, and then posts it with `active` true
- **THEN** after the first post a fresh read shows every field as the test read it before the request
- **AND** after the second post the price is inactive with its other fields unchanged
- **AND** the third post shows a form error and the price stays inactive

#### Scenario: Price cannot be deleted in admin
- **WHEN** a superuser posts the admin delete confirmation for an `acme` price that no record references
- **THEN** the response is 403
- **AND** the price still exists and a fresh read shows every field as the test read it before the request

#### Scenario: Price added in admin follows the creation rules
- **WHEN** a superuser posts the Price add form for a recurring `acme` price with no `interval`, and then for an `acme` price whose `product` is a `beta` product
- **THEN** each response shows a form error, and the price count matches what the test read before the requests

#### Scenario: Organization is fixed on admin change pages
- **WHEN** a superuser posts the change forms of an `acme` customer, an `acme` product and an `acme` membership with `organization` set to `beta`, and the membership's form also with a different `user`
- **THEN** a fresh read shows the customer, the product and the membership still in `acme`, and the membership still names its original user

#### Scenario: Referenced records cannot be deleted
- **WHEN** a test calls `delete()` on a product that has a price, on an organization that has a customer, on a user who has a membership, and on a user with no membership who is the actor of an audit row
- **THEN** each call raises `django.db.models.ProtectedError`
- **AND** each of those rows, and the price, customer, membership and audit row that reference them, still exist

#### Scenario: Admin delete of a referenced organization is refused
- **WHEN** a superuser posts the admin delete confirmation for organization `acme`, which has customers and memberships
- **THEN** `acme`, its customers and its memberships still exist

#### Scenario: Audit log is read-only in admin
- **WHEN** a superuser sends `GET` to the AuditLog add page, and posts the admin delete confirmation for one audit row
- **THEN** both responses are 403, and the AuditLog rows match what the test read before the requests
- **AND** the change page of that audit row returns 200

# Capability: migrations-and-checks

## ADDED Requirements

### Requirement: Organization slug arrives in three migrations
`Organization.slug` SHALL be added in three migrations: (1) add it nullable, (2) a data migration that fills it from the name using `apps.get_model`, with a reverse function, and (3) make it non-null and unique. The data migration SHALL slugify the name, use `org` when the slugified name is empty, and add `-2`, `-3` and so on, on a clash.

#### Scenario: Forward fills unique slugs
- **WHEN** a test migrates to step 1, inserts organizations named "Acme Co", "Acme Co" and "Acme-Co", then migrates forward through step 2
- **THEN** their slugs are `acme-co`, `acme-co-2` and `acme-co-3`, in insertion order, and all differ

#### Scenario: Empty slugified name
- **WHEN** an organization named "!!!" exists at step 1 and the data migration runs forward
- **THEN** its slug is `org`

#### Scenario: Reverse clears slugs
- **WHEN** the test then migrates back to step 1
- **THEN** every Organization row has a null slug

#### Scenario: Final schema enforces uniqueness
- **WHEN** after all migrations a test creates two organizations with the same slug
- **THEN** an `IntegrityError` is raised

### Requirement: Migrate and makemigrations checks run in pytest; CI file unchanged
`.github/workflows/ci.yml` SHALL stay as it is, running `ruff`, `manage.py check` and `pytest` on pull requests only (R25 unchanged, default of Q7). CI therefore runs on each PR's head, not on merge commits to `main`; that `main` stays green after each merge is shown by the fresh-clone check of `main`. A pytest test SHALL run `migrate` on an empty SQLite file and `makemigrations --check --dry-run`, so CI enforces both through `pytest -q`. The baseline is the file on `main`; the PR reviewer confirms that `git diff main -- .github/workflows/ci.yml` is empty.

#### Scenario: Migrate on an empty file
- **WHEN** the test runs `migrate` in a subprocess with `DJANGO_DB_PATH` pointing to a new empty file
- **THEN** the command exits 0

#### Scenario: Models and migrations agree
- **WHEN** the test runs `makemigrations --check --dry-run`
- **THEN** the command exits 0 and prints `No changes detected`

#### Scenario: CI file is unchanged
- **WHEN** the reviewer runs `git diff main -- .github/workflows/ci.yml` on the PR branch
- **THEN** the output is empty

### Requirement: System check stays clean at WARNING
`test_system_check_passes` in `tests/test_smoke.py` SHALL stay as it is and SHALL keep passing with every new app, model and admin registration (R23 unchanged). The baseline is that test on `main`; the PR reviewer confirms with `git diff main -- tests/test_smoke.py` that it is unedited.

#### Scenario: Check passes
- **WHEN** `uv run pytest -q tests/test_smoke.py::test_system_check_passes` runs on the PR branch
- **THEN** it passes

### Requirement: No new runtime dependency
The runtime dependencies in `pyproject.toml` SHALL stay Django 5.2, djangorestframework 3.18 and django-filter (R26 unchanged). `rest_framework.authtoken` ships with djangorestframework. The baseline is the `[project].dependencies` list on `main`; the PR reviewer confirms it with `git diff main -- pyproject.toml`.

#### Scenario: Dependency list unchanged
- **WHEN** the reviewer compares `[project].dependencies` in `pyproject.toml` on the PR branch with `main`
- **THEN** the lists are identical

### Requirement: Pytest configuration unchanged
The pytest config in `pyproject.toml` SHALL keep `DJANGO_SETTINGS_MODULE = "config.settings"` and `testpaths = ["tests"]` (R27 unchanged). New tests SHALL go in `tests/` by app, with plain-function factories for users, organizations, memberships, customers, products and prices in `tests/factories.py`. The baseline is the `[tool.pytest.ini_options]` table on `main`; the PR reviewer confirms it with `git diff main -- pyproject.toml`.

#### Scenario: Pytest config unchanged
- **WHEN** the reviewer compares `[tool.pytest.ini_options]` on the PR branch with `main`
- **THEN** the tables are identical

#### Scenario: Factories are plain functions
- **WHEN** a test imports the user, organization, membership, customer, product and price factories from `tests.factories` and calls each with no arguments
- **THEN** each returns a saved model instance

### Requirement: Migrations stay excluded from ruff
`pyproject.toml` SHALL keep `extend-exclude` covering `migrations/` under ruff, so the hand-written data migration is not linted (R28 unchanged). The baseline is the `[tool.ruff]` table on `main`; the PR reviewer confirms it with `git diff main -- pyproject.toml`.

#### Scenario: Ruff config unchanged and clean
- **WHEN** `uv run ruff check .` runs on a fresh clone of the PR branch
- **THEN** it exits 0, and `[tool.ruff]` matches `main`

### Requirement: Fresh clone passes every check
On a fresh clone of the PR branch, and on a fresh clone of `main` after the PR merges, `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file and `makemigrations --check --dry-run` SHALL all pass, with no network services available.

#### Scenario: All commands pass
- **WHEN** the five commands run in order on a fresh clone inside the container
- **THEN** each exits 0

#### Scenario: Main stays green after merge
- **WHEN** the PR has merged and the five commands run in order on a fresh clone of `main` inside the container
- **THEN** each exits 0
