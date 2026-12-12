# Research request

Why: The specs fix the app's behaviour, but several requirements and exact-assertion tests depend on how Django 5.2, DRF 3.18 and SQLite behave, which is not in the repository. The riskiest are SQLite write-lock and busy-timeout behaviour under threads, and DRF's exact error strings and the order it checks permissions and methods. Getting these wrong would make the concurrency and 403/405/400 tests fail or flake.

## Topics

- Django 5.2 SQLite backend transactions: whether `transaction.atomic` starts a deferred `BEGIN`, the `OPTIONS["transaction_mode"]` setting (DEFERRED/IMMEDIATE), and whether a first-statement no-op `UPDATE` reliably takes the RESERVED lock and waits on the busy handler rather than failing at once with SQLITE_BUSY
- Python `sqlite3` / Django default busy timeout (`timeout` option, 5 s), and when SQLite returns 'database is locked' without waiting, such as lock upgrades inside deferred transactions
- Confirming `select_for_update()` is a silent no-op on Django's SQLite backend and does not raise inside `atomic`
- pytest-django threaded concurrency tests on SQLite: the default in-memory test database is not shared across threads, so setting a file-based `TEST: NAME`, using `transaction=True` / `TransactionTestCase`, and closing per-thread connections
- DRF 3.18 exact error messages: PrimaryKeyRelatedField `does_not_exist` ('Invalid pk "{pk_value}" - object does not exist.'), DecimalField `max_decimal_places`, Min/MaxValueValidator wording from IntegerField/DecimalField `min_value`/`max_value`, `required`/`blank`, and `MethodNotAllowed` / `PermissionDenied` detail strings
- DRF request flow: `APIView.initial()` checks permissions before `dispatch` looks up the handler, so a viewer's PUT gets 403 and a member's gets 405 when `http_method_names` leaves out `put`. Also how `get_object` 404s and router `@action` url_path with hyphens behave
- Django 5.2 admin hooks for view-only models: `has_add_permission` / `has_change_permission` returning False and the resulting 403 on posted change forms versus a read-only view, per-object `has_delete_permission`, removing the `delete_selected` action, overriding `delete_view` / `delete_model` to run inside a custom transaction, the redirect for a missing object, and returning a 409 page
- DRF `TokenAuthentication` / `obtain_auth_token` setup together with JSONRenderer-only and JSONParser settings, keeping session auth for Django admin, and a clean system check at `fail_level=WARNING`
- Django data-migration testing with `MigrationExecutor` (migrate to a prior state, create rows with historical models, migrate forward and back) under pytest-django, and running `makemigrations --check --dry-run` from a test
