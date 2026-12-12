# Research request

Why: Most of the design is the project's own logic, but its concurrency guarantees depend on SQLite and Python sqlite3 locking semantics under Django 5.2. Many scenarios also pin exact status codes and error bodies that come from DRF 3.18 and Django 5.2 internals, including rest_framework.authtoken, which is new to the project. These facts should be confirmed against the docs and source before the design commits to them.

## Topics

- SQLite locking with Django 5.2 and the Python sqlite3 driver when DATABASES is unchanged: whether transaction.atomic issues a deferred BEGIN, whether an UPDATE that writes a row's existing values (or matches no row) takes the RESERVED write lock, when the busy timeout (default 5s) is honoured and when SQLITE_BUSY / 'database is locked' is raised at once (lock upgrade after a read, rollback-journal vs WAL mode), and that select_for_update is a no-op on SQLite
- Running concurrent-writer tests against a file-based SQLite database in a subprocess (DJANGO_DB_PATH, migrate, one connection per thread) alongside pytest-django's in-memory test database
- DRF 3.18 TokenAuthentication and ObtainAuthToken: exact 400/401/405 bodies, the WWW-Authenticate: Token header, how inactive users are handled, the default parsers and renderers on the token view, and confirmation that a session cookie or Basic credentials give 401 'Authentication credentials were not provided.'
- DRF 3.18 content negotiation when DEFAULT_RENDERER_CLASSES is JSONRenderer only: whether a request with Accept: text/html gets a 406 rendered as application/json with body 'Could not satisfy the request Accept header.'
- DRF 3.18 default messages and behaviour the specs pin: the PageNumberPagination 'Invalid page.' 404, Http404 / get_object_or_404 'Not found.' bodies versus Django's 'No X matches the given query.', the PrimaryKeyRelatedField 'Invalid pk' message, the ChoiceField, IntegerField and EmailField messages, and the 405 'Method "X" not allowed.' body, including how to order permission checks before the 405
- DRF 3.18 ModelSerializer handling of a model UniqueConstraint over an expression (Lower('email'), 'organization'): whether it generates validators, and how to turn the resulting IntegrityError into a 400 inside an atomic block
- Django 5.2 admin: refusing deletes with has_delete_permission (403 on a posted confirmation), read-only fields on change pages only, inline audit hooks (save_model / save_formset / delete_model), and ProtectedError handling in the admin delete view
- Testing Django data migrations forward and backward with MigrationExecutor at a given migration state under pytest-django
