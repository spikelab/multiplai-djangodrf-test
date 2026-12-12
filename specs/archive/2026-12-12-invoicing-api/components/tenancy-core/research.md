# Research: Django 5.2 / DRF 3.18 behaviour for tenancy-core build

Grounded in installed Django 5.2.20 / DRF 3.18.3 source and local experiments, 2026-12-11.

## Conventions

- Environment checked with the target venv: `django.get_version()` = `5.2.20`, `rest_framework.VERSION` = `3.18.3`, `sqlite3.sqlite_version` = `3.45.1`, Python `3.12.3`, pytest-django `4.14.0`, pytest `9.2.0`.
- `django/...`, `rest_framework/...` and `pytest_django/...` paths are relative to
  `/Users/spike/Documents/knowhere/PROJECTS/multiplai-djangodrf-test/.venv/lib/python3.12/site-packages/`.
- `EXP/` is the experiment directory
  `/tmp/claude-501/-Users-spike-Documents-knowhere/cfec7079-6548-4201-8feb-03112cef3209/scratchpad/p1-research-exp/`.
  The test project there (`EXP/expproj/settings.py`) uses the default sqlite3 backend with **no OPTIONS**,
  `TEST: {"NAME": <file path>}`, `TokenAuthentication` only, `IsAuthenticated`, `JSONRenderer` only,
  `PageNumberPagination` with `PAGE_SIZE=2`.
  Saved outputs: `EXP/q1_raw_sqlite.out`, `EXP/q1_immediate.out`, `EXP/all_tests_file_db.out`
  (whole suite, file-based test DB, 17 passed), `EXP/q1q2_in_memory_db.out` (Q1/Q2 suite against Django's default in-memory test DB).
- Every experiment was run with the target venv's interpreter.

---

## 1. SQLite locking with Django 5.2's sqlite3 backend (no OPTIONS)

**Answer.**

- **`transaction.atomic` issues a plain, deferred `BEGIN`.** With no `OPTIONS`, `transaction_mode` is `None`, and
  `_start_transaction_under_autocommit` executes `"BEGIN"`. Setting `OPTIONS={"transaction_mode": "IMMEDIATE"}`
  (or `"EXCLUSIVE"`/`"DEFERRED"`) makes it execute `BEGIN IMMEDIATE` etc. Captured SQL for an atomic block
  that runs one UPDATE: `['BEGIN', 'UPDATE ... SET "value" = 10 WHERE ... = 1', 'COMMIT']`.
- **A deferred `BEGIN`, or `BEGIN` plus a `SELECT`, takes no write lock.** A second connection could still run
  `BEGIN IMMEDIATE` at once.
- **An UPDATE that writes a row's existing values takes the write (RESERVED) lock.** `rowcount` was 1. A
  second connection's `BEGIN IMMEDIATE` then failed with `database is locked` once its 0.5 s timeout ran out.
- **An UPDATE that matches no row also takes the write lock.** `rowcount` was 0, and the probe failed the same way
  with `database is locked` after 0.5 s.
- **The busy timeout defaults to 5 seconds.** Django passes no `timeout`: the string `timeout` does not occur in
  `django/db/backends/sqlite3/base.py`, and `get_connection_params` passes only `database`, `detect_types`,
  `**OPTIONS`, `check_same_thread=False` and `uri=True`. So Python's `sqlite3.connect` default applies, which is
  `timeout=5.0` (from `sqlite3.connect.__text_signature__`). Measured: `PRAGMA busy_timeout` on a Django
  connection returns `5000` ms. A Django write that was blocked by another thread's open write transaction
  failed after **5.13–5.15 s** with `OperationalError: database is locked`. To change it, set
  `OPTIONS={"timeout": N}`, which is passed straight through to `sqlite3.connect` by the `**settings_dict["OPTIONS"]` spread.
- **When the timeout is honoured, and when "database is locked" comes at once** (rollback-journal mode; the journal
  mode of a fresh file DB measured `delete`):
  - **Honoured (the connection waits, then raises):**
    - a write while another connection holds RESERVED, when the waiting connection has **not read inside its
      transaction yet**. It failed after 1.54 s with `timeout=1.5`, and after 5.13 s with the default;
    - `COMMIT` waiting for EXCLUSIVE while another connection still holds SHARED. It failed after 3.09 s with
      `timeout=3`. The transaction stays open (`in_transaction=True`), and a retried `COMMIT` succeeded once the
      reader rolled back.
  - **Raised at once (0.00 s), whatever the timeout:** the deferred read-then-write upgrade. Both connections
    `BEGIN` and `SELECT` (SHARED). A then UPDATEs, which takes RESERVED. When B then UPDATEs, it needs SHARED→RESERVED
    while A holds RESERVED, and B gets `database is locked` immediately. This was reproduced with raw sqlite3
    (`timeout=3`) and with Django threads under `transaction.atomic` (default timeout). After B's atomic block rolls
    back, A commits normally.
  - Why the upgrade case skips the busy handler: this is consistent with SQLite's deadlock avoidance, where the
    busy handler is not invoked when waiting could deadlock. *Recalled from SQLite docs, not verified here*; only
    the behaviour above was measured.
  - **Fix that was verified:** `OPTIONS={"transaction_mode": "IMMEDIATE"}`. Now `atomic()` emits `BEGIN IMMEDIATE`.
    In the same read-then-write race, B **waited** (1.10 s, while A held the lock) and then succeeded. The final
    value was 12: both increments were applied.
- **`select_for_update` is a no-op on SQLite.** `connection.features.has_select_for_update` is `False` (the base
  default; the sqlite3 features class does not override it). The compiler adds `FOR UPDATE` and raises
  "select_for_update cannot be used outside of a transaction" only when `has_select_for_update` is true. On SQLite
  the SQL has no `FOR UPDATE`, and evaluating the queryset **outside** `atomic` does not raise (it returned `[10]`).
- **In-memory test DB caveat:** Django's default sqlite test DB, `file:memorydb_default?mode=memory&cache=shared`,
  behaves differently. The same two-thread UPDATE test raised `database table is locked` at **0.00 s**, and the
  busy timeout was not applied. In the read-then-write race, A (the first writer) failed and B succeeded. Do not
  use the in-memory test DB for concurrency tests (see Q2).

**Citations.**

- `django/db/backends/sqlite3/base.py:144`: `transaction_modes = frozenset(["DEFERRED", "EXCLUSIVE", "IMMEDIATE"])`.
- `django/db/backends/sqlite3/base.py:155-198` (`get_connection_params`):
  - 162-166: kwargs = `database`, `detect_types`, `**settings_dict["OPTIONS"]`;
  - 181: `check_same_thread=False, uri=True`;
  - 182-195: `transaction_mode` is popped from OPTIONS, validated, upper-cased, or set to `None`.
- `django/db/backends/sqlite3/base.py:322-332` (`_start_transaction_under_autocommit`): `BEGIN` if
  `transaction_mode is None`, else `f"BEGIN {self.transaction_mode}"`.
- `django/db/backends/sqlite3/base.py:240-248` (`_set_autocommit`): autocommit maps to `isolation_level=None`.
  `django/db/backends/base/base.py:257` (`self.set_autocommit(self.settings_dict["AUTOCOMMIT"])`) and
  `django/db/utils.py:161` (`AUTOCOMMIT` defaults to `True`) make that the connection's state.
- `django/db/transaction.py:216-218`: the outermost `atomic` calls
  `set_autocommit(False, force_begin_transaction_with_broken_autocommit=True)`.
  `django/db/backends/base/base.py:475-482` turns that into `_start_transaction_under_autocommit()`.
- `grep -c timeout django/db/backends/sqlite3/base.py` → `0`.
  `sqlite3.connect.__text_signature__` → `($module, /, database, timeout=5.0, ...)`.
- `django/db/backends/base/features.py:49` (`has_select_for_update = False`). `django/db/backends/sqlite3/features.py`
  has no override (grep). `django/db/models/sql/compiler.py:839-848` (the `FOR UPDATE` branch and the
  outside-transaction error are both gated on `features.has_select_for_update`).
- Experiments:
  - `EXP/q1_raw_sqlite.py` → `EXP/q1_raw_sqlite.out`:
    ```
    journal_mode: delete
    [BEGIN only] probe after 0.00s: acquired RESERVED -> first conn holds NO write lock
    [BEGIN + SELECT (SHARED)] probe after 0.00s: acquired RESERVED -> first conn holds NO write lock
    [UPDATE same values] rowcount = 1
    [UPDATE same values] probe after 0.54s: OperationalError(database is locked) -> first conn HOLDS write lock
    [UPDATE no row] rowcount = 0
    [UPDATE no row] probe after 0.52s: OperationalError(database is locked) -> first conn HOLDS write lock
    [upgrade] B UPDATE failed after 0.00s: database is locked
    [upgrade] A COMMIT failed after 3.09s: database is locked; A in_transaction=True
    [upgrade] A COMMIT retried after B rolled back: ok (0.01s)
    [write-write, B timeout=1.5] B UPDATE failed after 1.54s: database is locked
    [default timeout] sqlite3.connect() w/o timeout: failed after 5.14s: database is locked
    ```
  - `EXP/tests/test_q1_q2_sqlite_threads.py` → `EXP/all_tests_file_db.out`:
    ```
    OPTIONS: {}
    transaction_mode: None
    has_select_for_update: False
    journal_mode: delete
    busy_timeout pragma (ms): 5000
    SQL inside atomic: ['BEGIN', 'UPDATE "expapp_counter" SET "value" = 10 WHERE "expapp_counter"."id" = 1', 'COMMIT']
    select_for_update SQL: SELECT "expapp_counter"."id", "expapp_counter"."value" FROM "expapp_counter" WHERE "expapp_counter"."id" = 1
    select_for_update outside atomic evaluates: [10]
    A UPDATE same value rowcount: 1 | B (default timeout): OperationalError(database is locked) after 5.15s
    B (read then write while A holds RESERVED): OperationalError(database is locked) after 0.00s
    A: committed 0.00s after B finished | final value: 20
    ```
  - `EXP/q1_immediate.py` → `EXP/q1_immediate.out`:
    ```
    SQL: ['BEGIN IMMEDIATE', 'SELECT v FROM t WHERE id=1', 'COMMIT']
    B: ok after waiting 1.10s
    final v: 12
    ```
  - `EXP/q1q2_in_memory_db.out` (`EXP_MEMDB=1`, which drops `TEST.NAME`):
    ```
    NAME in use: file:memorydb_default?mode=memory&cache=shared
    journal_mode: memory
    A UPDATE same value rowcount: 1 | B (default timeout): OperationalError(database table is locked) after 0.00s
    A: OperationalError(database table is locked: expapp_counter) | final value: 30
    ```

---

## 2. Concurrent-writer tests against a file-based SQLite DB with pytest-django

**Answer.**

- **pytest-django's options for a transactional test:** `@pytest.mark.django_db(transaction=True)`, or requesting the
  `transactional_db` fixture. Either makes `_django_db_helper` build the test on
  `django.test.TransactionTestCase` instead of `django.test.TestCase`. Requesting
  `django_db_reset_sequences` or `live_server` also makes the test transactional. A plain `db`/`django_db` test
  uses `TestCase`, which wraps the test in `atomic` blocks on the main thread's connection. Data it writes is
  **not committed**, so another thread's connection cannot see it. Measured on the file DB: a row created under
  `db` was seen as `count = 0` by another thread. On the in-memory shared-cache DB, the other thread's read raised
  `database table is locked: expapp_counter` instead.
- **Django's sqlite test DB is in-memory by default.** `_get_test_db_name` uses `TEST["NAME"] or ":memory:"`, and
  `:memory:` becomes `file:memorydb_<alias>?mode=memory&cache=shared`. The real `NAME` is **not** used for tests.
  Verified: with `TEST` removed, `NAME in use: file:memorydb_default?mode=memory&cache=shared`.
- **How to point threads at a file DB:** set `DATABASES["default"]["TEST"] = {"NAME": "/path/test_x.sqlite3"}` in
  the settings module the tests use (for example, a test settings module or an env-gated override). The file is
  deleted and recreated at setup, and removed at teardown unless keepdb is set. It can also be changed per session
  by overriding pytest-django's session fixture `django_db_modify_db_settings`, the documented "modify db settings
  just before the databases are configured" hook, which runs before `django_db_setup`. Under xdist/tox, pytest-django
  appends a suffix to a sqlite `TEST.NAME` that is set and is not `:memory:`, so each worker gets its own file.
  Verified run: `NAME in use: .../p1-research-exp/test_file_db.sqlite3`.
- **One connection per thread:** Django connections are thread-local. `BaseConnectionHandler` stores them in
  `asgiref.local.Local(thread_critical=False)`, so `connections["default"]` in a new thread opens a new
  `DatabaseWrapper`. Measured: the main thread, thread A and thread B had three different connection object ids.
  Using one thread's wrapper from another thread raises `DatabaseError` ("DatabaseWrapper objects created in a
  thread can only be used in that same thread") unless sharing is allowed. Each worker thread should call
  `connections.close_all()` in a `finally`, which closes that thread's own connections; the experiment threads do this.
- **Test-pattern caveats from Q1:**
  - a thread blocked on the write lock waits up to the 5 s default busy timeout. Use small `OPTIONS["timeout"]`
    values or events and barriers to keep tests fast;
  - the read-then-write upgrade fails at once regardless of timeout. Set `OPTIONS["transaction_mode"]="IMMEDIATE"`
    if the code under test must serialise read-modify-write rather than fail.

**Citations.**

- `pytest_django/fixtures.py:236-240` (`transactional = transactional or reset_sequences or "transactional_db" in
  fixturenames or "live_server" in fixturenames`). `pytest_django/fixtures.py:250-253` (`TransactionTestCase` if
  transactional, else `TestCase`).
- `pytest_django/fixtures.py:379-393` (`db` docstring: "the outer transaction that wraps the test itself will be
  rolled back"). `pytest_django/fixtures.py:396-410` (`transactional_db`).
- `pytest_django/fixtures.py:84-89` (`django_db_modify_db_settings`). `pytest_django/fixtures.py:162-203`
  (`django_db_setup` depends on it and calls `django.test.utils.setup_databases`).
- `pytest_django/fixtures.py:358-374` (`_set_suffix_to_test_databases`: sqlite with no `TEST.NAME` is skipped,
  `:memory:` is skipped, otherwise `f"{test_name}_{suffix}"`).
- `django/test/testcases.py:1381-1395` (`TestCase._enter_atomics` / `_rollback_atomics`).
- `django/db/backends/sqlite3/creation.py:14-23` (`is_in_memory_db`, `_get_test_db_name`).
  `django/db/backends/sqlite3/creation.py:25-35` (an old file is destroyed before create).
  `django/db/backends/sqlite3/creation.py:109-112` (`_destroy_test_db` removes the file).
- `django/utils/connection.py:37-41` (`thread_critical = False`, `self._connections = Local(self.thread_critical)`).
  `django/db/backends/base/base.py:637-650` (`validate_thread_sharing`).
- Experiments in `EXP/tests/test_q1_q2_sqlite_threads.py`:
  - `EXP/all_tests_file_db.out`:
    ```
    NAME in use: /tmp/.../p1-research-exp/test_file_db.sqlite3
    [db fixture] main thread created row; other thread sees count = 0
    main conn id: 281473061520448 thread A conn: 281473045508464 thread B conn: 281473045141872
    ```
  - `EXP/q1q2_in_memory_db.out`: under the `db` fixture, the reader thread failed with
    `django.db.utils.OperationalError: database table is locked: expapp_counter`.

---

## 3. DRF 3.18 TokenAuthentication and ObtainAuthToken

**Answer.** All of these were measured with `DEFAULT_AUTHENTICATION_CLASSES=[TokenAuthentication]` and
`DEFAULT_PERMISSION_CLASSES=[IsAuthenticated]`. Every response was `Content-Type: application/json`.

| Request | Status | `WWW-Authenticate` | Body |
|---|---|---|---|
| no `Authorization` | 401 | `Token` | `{"detail":"Authentication credentials were not provided."}` |
| `Token nope` (unknown key) | 401 | `Token` | `{"detail":"Invalid token."}` |
| `Token` (keyword only) | 401 | `Token` | `{"detail":"Invalid token header. No credentials provided."}` |
| `Token a b` | 401 | `Token` | `{"detail":"Invalid token header. Token string should not contain spaces."}` |
| `Basic <b64 user:pw>` (valid creds) | 401 | `Token` | `{"detail":"Authentication credentials were not provided."}` |
| session login (`client.login`) | 401 | `Token` | `{"detail":"Authentication credentials were not provided."}` |
| valid token, user `is_active=False` | 401 | `Token` | `{"detail":"User inactive or deleted."}` |
| valid token | 200 | — | paginated list |

The table follows from this code path:

- `TokenAuthentication.authenticate` returns `None` (not authenticated, no error) when the header is absent or its
  first word is not `Token` (case-insensitive). That is why Basic credentials and sessions give the "not provided"
  401.
- `IsAuthenticated` then fails, and `APIView.permission_denied` raises `NotAuthenticated` because the request has
  authenticators but none succeeded.
- `handle_exception` sets `WWW-Authenticate` to `authenticators[0].authenticate_header()` = `"Token"`. That keeps
  the status 401. If the first authenticator returned no header, it would coerce the status to 403.

**ObtainAuthToken** (`rest_framework.authtoken.views.obtain_auth_token`):

- **Class attributes:**
  - `parser_classes = (FormParser, MultiPartParser, JSONParser)`;
  - `renderer_classes = (JSONRenderer,)`;
  - `permission_classes = ()`;
  - `throttle_classes = ()`;
  - `serializer_class = AuthTokenSerializer`.

  It does **not** override `authentication_classes`, so it uses the defaults. With no permission classes, an
  unauthenticated POST is allowed.
- **Measured responses:**

  | Request | Status | Body |
  |---|---|---|
  | bad password | 400 | `{"non_field_errors":["Unable to log in with provided credentials."]}` |
  | inactive user, correct password | 400 | `{"non_field_errors":["Unable to log in with provided credentials."]}` |
  | missing password | 400 | `{"password":["This field is required."]}` |
  | form-encoded good credentials | 200 | `{"token":"<40 hex>"}` |
  | `GET` | 405 | `{"detail":"Method \"GET\" not allowed."}` |
  | `GET` with `Accept: text/html` | 406 | `{"detail":"Could not satisfy the request Accept header."}` |

  - The bad-password case is a `ValidationError` with `code='authorization'`.
  - The inactive user gets the same 400 because `authenticate()` returns `None` for inactive users under the
    default `ModelBackend`, as the serializer comment says.
  - The good-credentials token comes from `Token.objects.get_or_create`.
  - The 406 happens because content negotiation runs before the method check (Q4/Q5).
- The serializer's "Must include \"username\" and \"password\"." branch is unreachable through the view when a field
  is missing, because the required-field errors fire first (shown by the missing-password row). That conclusion is
  judgment from the measured output; the branch exists at `rest_framework/authtoken/serializers.py:38-39`.

**Citations.**

- `rest_framework/authentication.py:161` (`keyword = 'Token'`).
- `rest_framework/authentication.py:177-196` (`authenticate`: `None` if no or other keyword; the three
  header-format messages).
- `rest_framework/authentication.py:198-208` (`'Invalid token.'`, `'User inactive or deleted.'`).
- `rest_framework/authentication.py:210-211` (`authenticate_header` returns `self.keyword`).
- `rest_framework/views.py:174-180` (`permission_denied` raises `NotAuthenticated`).
- `rest_framework/views.py:188-195` (`get_authenticate_header`).
- `rest_framework/views.py:453-466` (401 with header, or coerced to 403).
- `rest_framework/views.py:87-100` (`exception_handler` builds `{'detail': ...}` and `WWW-Authenticate`).
- `rest_framework/exceptions.py:170-178` (`AuthenticationFailed` 401 "Incorrect authentication credentials.",
  `NotAuthenticated` 401 "Authentication credentials were not provided.").
- `rest_framework/authtoken/views.py:8-13` (class attributes) and `rest_framework/authtoken/views.py:26-31` (`post`).
- `rest_framework/authtoken/serializers.py:26-39`.
- Experiment: `EXP/tests/test_q3_q4_q5_drf.py::test_q3_token_auth_bodies` and `::test_q3_obtain_auth_token` →
  `EXP/all_tests_file_db.out`, for example:
  ```
  [Basic creds] 401 CT=application/json WWW-Auth=Token body='{"detail":"Authentication credentials were not provided."}'
  [session login] 401 CT=application/json WWW-Auth=Token body='{"detail":"Authentication credentials were not provided."}'
  [inactive user token] 401 CT=application/json WWW-Auth=Token body='{"detail":"User inactive or deleted."}'
  [obtain bad creds] 400 CT=application/json WWW-Auth=None body='{"non_field_errors":["Unable to log in with provided credentials."]}'
  [obtain GET] 405 CT=application/json WWW-Auth=None body='{"detail":"Method \\"GET\\" not allowed."}'
  ```

---

## 4. Content negotiation with JSONRenderer only and `Accept: text/html`

**Answer.**

- **The response is 406** with `{"detail":"Could not satisfy the request Accept header."}` and
  `Content-Type: application/json`.
  - Negotiation runs first in `APIView.initial`, before authentication, so an **unauthenticated** request with
    `Accept: text/html` also gets **406**, not 401.
  - The error response is rendered by the first configured renderer: `finalize_response` sees no
    `accepted_renderer` and calls `perform_content_negotiation(force=True)`, which falls back to `renderers[0]`,
    which is `JSONRenderer`.
- **`Accept: */*` gives 200 JSON.**
- **A format override `?format=html` gives 404** `{"detail":"Not found."}`, not 406, because `filter_renderers`
  raises `Http404` when no renderer has that format.

**Citations.**

- `rest_framework/negotiation.py:43-91` (`select_renderer`, ending in `raise exceptions.NotAcceptable(available_renderers=renderers)` at :91).
- `rest_framework/negotiation.py:93-101` (`filter_renderers` raises `Http404`).
- `rest_framework/exceptions.py:205-207` (406, "Could not satisfy the request Accept header.").
- `rest_framework/views.py:404-421` (`initial`: negotiation at 411, before `perform_authentication` at 419 and
  `check_permissions` at 420).
- `rest_framework/views.py:307-319` (`force` falls back to `renderers[0]`).
- `rest_framework/views.py:434-437` (`finalize_response` forces negotiation when there is no accepted renderer).
- Experiment: `EXP/tests/test_q3_q4_q5_drf.py::test_q4_accept_html` → `EXP/all_tests_file_db.out`:
  ```
  [Accept text/html, authed] 406 CT=application/json WWW-Auth=None body='{"detail":"Could not satisfy the request Accept header."}'
  [Accept text/html, no creds] 406 CT=application/json WWW-Auth=None body='{"detail":"Could not satisfy the request Accept header."}'
  [?format=html, authed] 404 CT=application/json WWW-Auth=None body='{"detail":"Not found."}'
  [Accept */*] 200 CT=application/json WWW-Auth=None body='{"count":0,"next":null,"previous":null,"results":[]}'
  ```

---

## 5. DRF default messages and the dispatch order

**Answer.**

**Default messages:**

- **`PageNumberPagination`, out-of-range or non-numeric page:** 404 `{"detail":"Invalid page."}`.
  `invalid_page_message` is `'Invalid page.'` and is `.format()`ed with `page_number` and `message`, so a
  subclass can include them.
- **`Http404` → DRF `NotFound`. The body depends on the `Http404` args, and DRF 3.18 passes them through.**
  `exception_handler` does `exceptions.NotFound(*(exc.args))`:
  - `GenericAPIView.get_object` calls DRF's `generics.get_object_or_404`, which calls Django's shortcut. For a
    well-typed pk that does not exist, Django raises `Http404("No Member matches the given query.")`, and DRF
    returns **`{"detail":"No Member matches the given query."}`** (measured). The body is not "Not found.".
  - When the lookup value has the wrong type (`TypeError`/`ValueError`/`ValidationError`), DRF's wrapper raises a
    bare `Http404`, and the body is **`{"detail":"Not found."}`** (measured with pk `"abc"` on an integer pk).
  - A bare `raise NotFound()` gives `"Not found."` (`default_detail`).
  - To always return "Not found.", override `get_object` or the exception handler. *That remedy is judgment,
    not tested.*
- **`PrimaryKeyRelatedField`:**
  - `does_not_exist`: `'Invalid pk "{pk_value}" - object does not exist.'`. Measured:
    `Invalid pk "999" - object does not exist.`
  - `incorrect_type`: `'Incorrect type. Expected pk value, received {data_type}.'`, where `data_type` is
    `type(data).__name__`. Measured: `received str.`
- **`ChoiceField` `invalid_choice`:** `'"{input}" is not a valid choice.'`. Measured: `"owner" is not a valid choice.`
  and `"7" is not a valid choice.`
- **`IntegerField`:**
  - `invalid`: `'A valid integer is required.'`;
  - `min_value`: `'Ensure this value is greater than or equal to {min_value}.'`, code `min_value` (measured with
    `min_value=0`, input `-1`);
  - `max_value`: `'Ensure this value is less than or equal to {max_value}.'`;
  - `max_string_length`: `'String value too large.'` for strings over 1000 characters.
- **`EmailField` `invalid`:** `'Enter a valid email address.'`, code `invalid`.
- **`MethodNotAllowed`:** 405 `{"detail":"Method \"DELETE\" not allowed."}` (`'Method "{method}" not allowed.'`
  with the request method upper-case).

**Order in `APIView.dispatch`:**

- `dispatch` calls `self.initial()` first. `initial()` runs, in order:
  1. content negotiation (406);
  2. versioning;
  3. `perform_authentication`;
  4. `check_permissions` (401/403);
  5. `check_throttles` (429).
- Only after `initial()` does `dispatch` look up the handler. A method that is not in `http_method_names`, or has no
  handler, maps to `http_method_not_allowed` (405).
- **So permission checks run before the 405, including for methods the view does not implement.** Measured:
  - unauthenticated `DELETE` and `PATCH` on a `ListCreateAPIView` → **401** "Authentication credentials were not
    provided.";
  - authenticated `DELETE` → **405**;
  - `GET` on `ObtainAuthToken` → 405, because it has `permission_classes = ()`.

**Citations.**

- `rest_framework/pagination.py:186` (`invalid_page_message = _('Invalid page.')`) and
  `rest_framework/pagination.py:200-207` (`InvalidPage` → `NotFound(msg)`).
- `rest_framework/views.py:82-83` (`Http404` → `exceptions.NotFound(*(exc.args))`).
- `rest_framework/generics.py:13-21` (DRF `get_object_or_404`, bare `Http404` on type errors).
- `rest_framework/generics.py:87-103` (`get_object` → `get_object_or_404`, then `check_object_permissions`).
- `django/shortcuts.py:92-93` (`"No %s matches the given query." % queryset.model._meta.object_name`).
- `rest_framework/exceptions.py:188-201` (`NotFound` "Not found.", `MethodNotAllowed` format).
- `rest_framework/relations.py:238-263`.
- `rest_framework/fields.py:1434-1458` (`ChoiceField`).
- `rest_framework/fields.py:883-912` (`IntegerField` messages at :885-888 and validators at :893-904).
- `rest_framework/fields.py:768-776` (`EmailField`).
- `rest_framework/views.py:404-421` (`initial`) and `rest_framework/views.py:513-523` (`dispatch`: `initial` at 514,
  handler lookup at 517-521).
- Experiment: `EXP/tests/test_q3_q4_q5_drf.py::test_q5_messages` → `EXP/all_tests_file_db.out`:
  ```
  [page=99] 404 ... body='{"detail":"Invalid page."}'
  [page=abc] 404 ... body='{"detail":"Invalid page."}'
  [retrieve missing int pk] 404 ... body='{"detail":"No Member matches the given query."}'
  [retrieve non-int pk (str route)] 404 ... body='{"detail":"Not found."}'
  [DELETE on list (authed)] 405 ... body='{"detail":"Method \\"DELETE\\" not allowed."}'
  [DELETE on list (no creds)] 401 ... WWW-Auth=Token body='{"detail":"Authentication credentials were not provided."}'
  [PATCH on list (no creds)] 401 ... WWW-Auth=Token body='{"detail":"Authentication credentials were not provided."}'
  [model serializer bad payload] 400 ... body='{"organization":["Invalid pk \\"999\\" - object does not exist."],"email":["Enter a valid email address."],"role":["\\"owner\\" is not a valid choice."],"age":["A valid integer is required."]}'
  [plain serializer errors] {'age': [ErrorDetail(string='Ensure this value is greater than or equal to 0.', code='min_value')], 'email': [ErrorDetail(string='Enter a valid email address.', code='invalid')], 'role': [ErrorDetail(string='"7" is not a valid choice.', code='invalid_choice')], 'organization': [ErrorDetail(string='Incorrect type. Expected pk value, received str.', code='incorrect_type')]}
  ```

---

## 6. ModelSerializer and `UniqueConstraint(Lower("email"), "organization", name=...)`

**Answer.**

- **DRF 3.18 generates no validator for this constraint.**
  - A positional string inside `UniqueConstraint(*expressions)` is wrapped as `F("organization")`, so the
    constraint has `fields == ()` and `expressions == (Lower(F(email)), F(organization))`. `fields=` and
    expressions are mutually exclusive.
  - `get_unique_together_constraints` yields a `UniqueConstraint` only `if constraint.fields and
    len(required_fields) > 1`, so expression-only constraints are skipped.
  - The field-level `get_unique_validators` matches `set(c.fields) == {field_name}`, which also misses it.
  - Measured: `MemberSerializer().validators == []`. The `email` field validators were only `MaxLengthValidator`,
    `ProhibitNullCharactersValidator`, `ProhibitSurrogateCharactersValidator` and `EmailValidator`.
  - DRF does not call `Model.full_clean()`/`validate_constraints()` (`grep full_clean rest_framework/serializers.py`
    → no hits), so the model's own constraint validation is not used either.
- **The duplicate reaches the DB.** A case-variant duplicate POST raised
  `IntegrityError: UNIQUE constraint failed: index 'uniq_member_email_ci_org'` from `serializer.save()`, through
  `ModelSerializer.create` → `_default_manager.create`. It is not a 400.
- **Turn it into a 400 by wrapping the save in its own `atomic`** and converting the error:
  ```python
  def perform_create(self, serializer):
      try:
          with transaction.atomic():      # savepoint if already inside an atomic block
              serializer.save()
      except IntegrityError:
          raise serializers.ValidationError(
              {"email": ["A member with this email already exists in this organization."]}, code="unique")
  ```
  Measured: 400 `{"email":["A member with this email already exists in this organization."]}`.
  - **Why the inner atomic is needed:** if an `IntegrityError` escapes a query run directly inside an outer
    `atomic` with no inner savepoint, the outer block is marked `needs_rollback`. The next query raises
    `TransactionManagementError: An error occurred in the current transaction. You can't execute queries until
    the end of the 'atomic' block.` (measured).
  - With a nested `atomic()` around the save, `__exit__` rolls back to the savepoint and clears the flag. The outer
    transaction stays usable (measured: `count = 1` afterwards).
  - When the request runs under `ATOMIC_REQUESTS`, DRF's `exception_handler` calls `set_rollback()`. That marks the
    request's atomic block for rollback for any handled `APIException`, including this `ValidationError`.
- **Alternative (judgment, not tested):** add an explicit `validate()` that queries
  `Member.objects.filter(organization=..., email__iexact=...)`. That check can race, so keep the `IntegrityError`
  handler as the authority.

**Citations.**

- `django/db/models/constraints.py:314-376` (`__init__(*expressions, fields=(), ...)`; 334-336 "fields and
  expressions are mutually exclusive"; 368 `self.fields = tuple(fields)`; 374-376 strings → `F(expression)`).
- `rest_framework/serializers.py:1464-1501` (`get_unique_together_constraints`; the gate is at :1493).
- `rest_framework/serializers.py:1621-1634` (`get_validators`: `Meta.validators` if declared, else
  unique-together + unique-for-date).
- `rest_framework/serializers.py:1647-1720` (`get_unique_together_validators`).
- `rest_framework/utils/field_mapping.py:65-75` (`get_unique_validators` matches `set(c.fields) == field_set`).
- `rest_framework/serializers.py:1008-1021` (`create` → `ModelClass._default_manager.create(**validated_data)`).
- `django/db/transaction.py:268-291` (`atomic.__exit__` on exception: savepoint rollback if `sid`, else
  `needs_rollback = True`).
- `django/db/backends/base/base.py:519-524` (`validate_no_broken_transaction` message).
- `rest_framework/views.py:66-69` (`set_rollback` only when `ATOMIC_REQUESTS` and `in_atomic_block`) and
  `rest_framework/views.py:99` (called from `exception_handler`).
- Experiment: `EXP/tests/test_q6_q7.py::test_q6_validators_generated` / `::test_q6_integrity_error_paths`
  (view at `EXP/expapp/views.py::MemberCreateSafe`) → `EXP/all_tests_file_db.out`:
  ```
  Meta constraint fields: [('uniq_member_email_ci_org', (), (Lower(F(email)), F(organization)))]
  serializer.validators: []
  [plain ListCreate] raised IntegrityError: UNIQUE constraint failed: index 'uniq_member_email_ci_org'
  [safe view]  400 {"email":["A member with this email already exists in this organization."]}
  [no savepoint] next query -> TransactionManagementError An error occurred in the current transaction. You can't execute queries until the end of the 'atomic' block.
  [nested atomic savepoint] next query ok, count = 1
  ```

---

## 7. Django 5.2 admin: delete permission, read-only on change, save/delete hooks, protected objects

**Answer.**

**`has_delete_permission` returning `False`:**

- `delete_view` calls `_delete_view`. For non-safe methods it wraps the call in `transaction.atomic`.
- `_delete_view` fetches the object, then `if not self.has_delete_permission(request, obj): raise PermissionDenied`.
  This happens before anything else, for both GET and POST.
- Django's exception handler turns `PermissionDenied` into a **403**.
- Measured: GET `/admin/expapp/member/<pk>/delete/` → **403**. POST `{"post": "yes"}` → **403**, and the object
  still exists.
- The `delete_selected` action carries `permissions=["delete"]`, so `_filter_actions_by_permissions` drops it from
  the changelist when `has_delete_permission` is false (measured: no `delete_selected` on the changelist page).
- The permission is called with `obj=None` before an object exists, so an implementation must accept `obj=None`.

**Read-only fields on change pages only:**

```python
def get_readonly_fields(self, request, obj=None):
    return ("email",) if obj is not None else ()
```

- `_changeform_view` passes `obj=None` on the add page and the instance on the change page.
- Read-only fields are excluded from the ModelForm in `get_form`, so a POSTed value is ignored. They are rendered as
  text in `AdminReadonlyField` (`class="readonly"`).
- If the user lacks change permission on a change page, **all** fields become read-only.
- Measured: the change page has no `name="email"` input and does have a `readonly` div. The add page has the input.

**Hooks (default implementations):**

| Hook | Default | Called from |
|---|---|---|
| `save_model(request, obj, form, change)` | `obj.save()` | `_changeform_view`, after `save_form` and only when the form and all formsets are valid |
| `save_related(request, form, formsets, change)` | `form.save_m2m()`, then `save_formset(...)` for each inline formset | `_changeform_view`, right after `save_model` |
| `save_formset(request, form, formset, change)` | `formset.save()` | `save_related` |
| `delete_model(request, obj)` | `obj.delete()` | `_delete_view` on a confirmed POST |
| `delete_queryset(request, queryset)` | `queryset.delete()` | the `delete_selected` action |

POST requests to `changeform_view` and `delete_view` run inside `transaction.atomic`.

**Protected objects (`on_delete=PROTECT` / `RESTRICT`):**

- `get_deleted_objects` uses `NestedObjects.collect`, which **catches** `ProtectedError` and `RestrictedError` and
  stores the objects in `collector.protected`. No exception reaches the view.
- `_delete_view` deletes only when `request.POST and not protected`, and raises `PermissionDenied` only if
  `perms_needed`. Otherwise it renders the confirmation page with title "Cannot delete <verbose_name>" and the
  `protected` list, with **status 200**. A POSTed confirmation is also answered with 200, and nothing is deleted.
- The template shows `perms_lacking` **before** `protected`. If a cascaded child's admin denies delete, the page
  lists the missing permissions instead of the protected objects.
- Measured with the child's admin allowing delete:
  - GET → 200, `protected: ['Member: <a href="/admin/expapp/member/1/change/">a@x.io</a>']`, and the text
    "Deleting the organization 'Acme' would require deleting the following protected related objects:";
  - POST `{"post":"yes"}` → 200 "Cannot delete organization", and the object still exists.
- Measured with the child's admin denying delete (`MemberAdmin.has_delete_permission=False`): the page says "...your
  account doesn't have permission to delete the following types of objects: member", and the POST is still 200
  with no deletion. The view does not raise `PermissionDenied` because `protected` is non-empty, so the
  `if request.POST and not protected` branch is skipped.
- The `delete_selected` action behaves the same way: a POST with protected objects gives 200 "Cannot delete", and
  nothing is deleted.

**Citations.**

- `django/contrib/admin/options.py:2209-2215` (`delete_view`, atomic for non-safe methods).
- `django/contrib/admin/options.py:2217-2280` (`_delete_view`):
  - 2227: `get_object`;
  - 2229-2230: `has_delete_permission` → `PermissionDenied`;
  - 2236-2241: `get_deleted_objects`;
  - 2243-2253: confirmed POST → `delete_model`, `response_delete`;
  - 2257-2260: "Cannot delete" title;
  - 2280: `render_delete_form`.
- `django/contrib/admin/options.py:598-612` (default `has_delete_permission` checks the `app.delete_model` perm).
- `django/core/handlers/exception.py:72-75` (`PermissionDenied` → 403 response).
- `django/contrib/admin/options.py:420-424` (`get_readonly_fields`).
- `django/contrib/admin/options.py:797-809` (`get_form` adds read-only fields to `exclude`).
- `django/contrib/admin/options.py:1861-1866` (`add = object_id is None`, `obj = None`).
- `django/contrib/admin/options.py:1926-1929` (all fields read-only without change permission, else
  `get_readonly_fields(request, obj)`).
- `django/contrib/admin/options.py:1316-1348` (`save_model`, `delete_model`, `delete_queryset`, `save_formset`,
  `save_related`).
- `django/contrib/admin/options.py:1899-1901` (`save_model` then `save_related` inside `if all_valid(formsets) and
  form_validated`).
- `django/contrib/admin/options.py:1843-1848` (`changeform_view` atomic for non-safe methods).
- `django/contrib/admin/actions.py:14-17` (`@action(permissions=["delete"])`).
- `django/contrib/admin/actions.py:37-61` (`delete_selected`: `post` and not protected → `delete_queryset`;
  `perms_needed` → `PermissionDenied`).
- `django/contrib/admin/options.py:1068-1083` (`_filter_actions_by_permissions`).
- `django/contrib/admin/utils.py:123-180` (`get_deleted_objects`; `perms_needed` at :148-151, `protected` at :174).
- `django/contrib/admin/utils.py:183-209` (`NestedObjects.collect` catches `ProtectedError`/`RestrictedError`).
- `django/contrib/admin/templates/admin/delete_confirmation.html:23-31` (`perms_lacking` branch first, then
  `protected`).
- Experiments: `EXP/tests/test_q6_q7.py::test_q7_admin_delete_denied`, `::test_q7_admin_delete_protected`,
  `EXP/tests/test_q7b.py`, `EXP/tests/test_q7c.py` → `EXP/all_tests_file_db.out`:
  ```
  [member delete GET, has_delete_permission=False] 403
  [member delete POST] 403 exists: True
  [member change] email input present: False | readonly div: True
  [member add] email input present: True
  [member changelist] delete_selected action offered: False
  [org delete GET, PROTECT children] 200 | title 'Cannot delete': True | protected text: False
  [org delete POST] 200 | still exists: True | 'Cannot delete' shown: True
  [org delete_selected POST] 200 | still exists: True | 'Cannot delete' shown: True
  <div id="content" class="colM"> <h1>Cannot delete organization</h1> <p>Deleting the organization 'Acme' would result in deleting related objects, but your account doesn't have permission to delete the following types of objects:</p> <ul id="deleted-objects"> <li>member</li></ul>
  [GET] 200 perms_lacking: set() protected: ['Member: <a href="/admin/expapp/member/1/change/">a@x.io</a>']
  <div id="content" class="colM"> <h1>Cannot delete organization</h1> <p>Deleting the organization 'Acme' would require deleting the following protected related objects:</p> ...
  [POST] 200 still exists: True | h1: Cannot delete organization
  ```
  In the `protected text: False` line, the "protected" wording did not appear because the denied child permission
  takes the `perms_lacking` branch; `test_q7b`/`test_q7c` show both pages.

---

## 8. Testing data migrations forwards and backwards with `MigrationExecutor`

**Answer.** This pattern was verified with pytest-django 4.14 on SQLite:

```python
import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("expapp", "0001_initial")]
AFTER = [("expapp", "0002_fill_slug")]


@pytest.mark.django_db(transaction=True)      # or request the transactional_db fixture
def test_fill_slug_forwards_and_backwards():
    executor = MigrationExecutor(connection)
    executor.migrate(BEFORE)                   # unapply down to the target
    executor.loader.build_graph()              # refresh loader.applied_migrations
    Org = executor.loader.project_state(BEFORE).apps.get_model("expapp", "Organization")
    Org.objects.create(name="Big Co")          # historical model (__fake__.Organization)

    executor.migrate(AFTER)
    executor.loader.build_graph()
    NewOrg = executor.loader.project_state(AFTER).apps.get_model("expapp", "Organization")
    assert list(NewOrg.objects.values_list("slug", flat=True)) == ["big-co"]

    executor.migrate(BEFORE)                   # run the reverse function
    executor.loader.build_graph()
    assert list(Org.objects.values_list("slug", flat=True)) == [""]

    executor.migrate(executor.loader.graph.leaf_nodes("expapp"))  # leave schema at latest
```

- **Why `build_graph()` between calls:** `migration_plan` reads `self.loader.applied_migrations`, which is filled
  only by `loader.build_graph()`. `migrate()` records applied/unapplied rows through the recorder but does not
  refresh the loader. Without the refresh, the next plan is computed from stale state. Creating a new
  `MigrationExecutor(connection)` per step also works, because `MigrationLoader.__init__` builds the graph. That
  second option is judgment from the constructor code and was not run separately.
- **`project_state(nodes).apps.get_model(...)`** returns the historical model at that node (`__fake__` module), so
  the test writes rows in the shape the migration expects.
- **Plans must be all-forwards or all-backwards.** A mixed plan raises `InvalidMigrationPlan`, so migrate in
  separate steps.
- **The test needs `transaction=True` / `transactional_db`.** Under the plain `db` fixture the test runs inside
  `TestCase` atomics. On SQLite, `DatabaseSchemaEditor.__enter__` must turn `PRAGMA foreign_keys` off, which SQLite
  refuses inside a multi-statement transaction. Even a RunPython-only migration enters `schema_editor(atomic=...)`
  in `apply_migration`/`unapply_migration`. Measured under `db`: `NotSupportedError: SQLite schema editor cannot be
  used while foreign key constraint checks are enabled. Make sure to disable them before entering a
  transaction.atomic() context ...`.
  - On other backends the reason differs. *Judgment, not verified here:* DDL inside the test's wrapping transaction
    would be rolled back or would conflict.
- **Leave the DB at the latest migration at the end.** `TransactionTestCase` teardown flushes tables, which needs
  the current schema. The final `migrate(leaf_nodes)` does that; the run printed `final applied leaf:
  [('expapp', '0002_fill_slug')]`.

**Citations.**

- `django/db/migrations/executor.py:16-20` (`__init__`: `self.loader = MigrationLoader(self.connection)`,
  `self.recorder`).
- `django/db/migrations/executor.py:22-60` (`migration_plan`; :30 reads `self.loader.applied_migrations`; a target
  that is already applied → backwards through its children in the same app).
- `django/db/migrations/executor.py:94-140` (`migrate`; mixed plan → `InvalidMigrationPlan`).
- `django/db/migrations/executor.py:239-287` (`apply_migration`/`unapply_migration` use
  `self.connection.schema_editor(atomic=migration.atomic)` at :252-253 and :279-280; `record_applied` /
  `record_unapplied` at :270-272 and :286-287).
- `django/db/migrations/loader.py:222-235` (`build_graph` sets `applied_migrations` from the recorder).
- `django/db/migrations/loader.py:354-362` (`project_state(nodes, at_end)` → `graph.make_state`).
- `django/db/migrations/state.py:587-589` (`ProjectState.apps` → `StateApps`).
- `django/db/backends/sqlite3/schema.py:25-36` (`__enter__` raises `NotSupportedError` unless constraint checking
  can be disabled).
- `django/db/backends/sqlite3/base.py:250-257` (`disable_constraint_checking`: the pragma has no effect inside a
  transaction).
- `pytest_django/fixtures.py:236-253` (`transaction=True` / `transactional_db` → `TransactionTestCase`).
- Experiment: `EXP/tests/test_q8_migrations.py` with `EXP/expapp/migrations/0002_fill_slug.py` (RunPython
  forwards/backwards) → `EXP/all_tests_file_db.out`:
  ```
  [db fixture] NotSupportedError: SQLite schema editor cannot be used while foreign key constraint checks are enabled. Make sure to disable them before entering a transaction.atomic() context because SQLite does not support disabling them in the middle of a multi-statement transaction.
  historical model class: <class '__fake__.Organization'> __fake__
  after forwards: ['big-co']
  after backwards: ['']
  final applied leaf: [('expapp', '0002_fill_slug')]
  ```

---

## Not confirmed

- Q1: why the read-then-write upgrade fails without waiting. The behaviour was measured; the mechanism (SQLite's
  busy-handler deadlock avoidance) is recalled from SQLite documentation and was not checked, because the SQLite C
  source is not installed here.
- Q1: WAL mode was not tested. Every result above is for the default rollback journal (`journal_mode: delete`).
- Q8: the reason the test needs a transactional DB on non-SQLite backends was not tested; only SQLite was run.
