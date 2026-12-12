# Research request

Why: The specs pin down the app's behaviour, but several requirements depend on exact semantics of Django 5.2, DRF 3.18 and SQLite that are not in the repository: SQLite write-lock acquisition and busy-timeout behaviour under Django's transaction handling, file-based SQLite test databases with threads, and the exact error strings and 403/ProtectedError responses that the scenarios assert. These need confirming against the docs before design.

## Topics

- SQLite locking in Django 5.2: whether a no-op UPDATE as the first statement in transaction.atomic (deferred BEGIN) takes the RESERVED lock and waits for busy_timeout; the immediate SQLITE_BUSY with no wait on a read-to-write lock upgrade; the Django 5.1+ OPTIONS 'transaction_mode' (IMMEDIATE) and 'timeout' settings as alternatives
- Python sqlite3 module and Django backend: how 'database is locked' is raised as django.db.OperationalError, and how a transaction rolls back after it
- pytest-django concurrency tests on SQLite: setting a file-based test DB (DATABASES TEST NAME) instead of in-memory, transactional_db or TransactionTestCase with threads, per-thread connection closing, and CaptureQueriesContext behaviour inside atomic blocks
- Django 5.2 admin: view-only ModelAdmin (has_add/change/delete_permission False) and whether add/change/delete views return 403; delete confirmation behaviour when on_delete=PROTECT blocks a cascade (protected-objects page versus an exception); readonly_fields and excluded fields on add versus change forms; custom ModelForm validation for a JSONField list
- DRF 3.18 exact default messages and behaviour: URLField 'Enter a valid URL.', 405 'Method "X" not allowed.', 403 and 404 detail strings, JSON-only renderer and token-only authentication settings, PageNumberPagination output, ViewSet mixins for list/retrieve plus a custom action
- Django JSONField on SQLite: storing and comparing list values, and serializing DateTimeField to ISO 8601 for webhook payloads (matching DRF serializer output)
