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
