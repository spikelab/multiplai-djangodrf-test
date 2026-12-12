## ADDED Requirements

### Requirement: Redeliver a failed delivery
`POST /api/orgs/<slug>/webhook-deliveries/<id>/redeliver/` by an admin or owner SHALL reset a `failed` delivery to `status = pending`, `attempts = 0`, `last_error = ""` and `next_attempt_at` equal to the time of the request, and SHALL return 200 with the delivery's read representation.

#### Scenario: Failed delivery becomes pending again
- **WHEN** an admin redelivers a delivery that is `failed` with `attempts = 5`
- **THEN** the response is 200, and the response and the stored row both show `status = pending` and `attempts = 0`

#### Scenario: Redelivered delivery accepts attempts again
- **WHEN** after a redeliver, `record_attempt(ok=False, error="x")` is called on the delivery
- **THEN** it is `pending` with `attempts = 1` and `next_attempt_at` 1 minute after the call time

### Requirement: Only failed deliveries can be redelivered
Redelivering a delivery whose status is `pending` or `succeeded` SHALL return 409 with body `{"detail": "Only failed deliveries can be redelivered."}` and SHALL leave the delivery unchanged. This is a default; the inputs do not cover this case.

The redeliver SHALL make its change and its audit row in one transaction. SQLite has no row locks, so the check SHALL NOT rely on `select_for_update` or on the delivery read before the transaction. That transaction SHALL first take SQLite's write lock with an update to the delivery's row that leaves its values unchanged, and only then re-read the caller's membership in the organization and the delivery's row, and make every check against that fresh read, never against a role, membership or delivery read earlier in the request. The checks run in this order, and the first that fails decides the response:
1. The caller no longer has a membership in the organization: 404 with body `{"detail": "Not found."}`.
2. The caller's current role is below `admin`: 403 with body `{"detail": "You do not have permission to perform this action."}`.
3. The delivery no longer exists: 404 with body `{"detail": "Not found."}`.
4. The delivery's status is not `failed`: 409 with the body above.

A request refused by any of these checks SHALL change nothing and write no audit row. A concurrent redeliver of the same delivery therefore waits until the first one commits and then checks against the committed state, where the delivery is `pending`. The losing request SHALL get 409 with the body above, and it SHALL write no change and no audit row. A redeliver whose caller was removed or demoted by a membership change that commits first gets the step 1 or step 2 response. When the only other writer is another redeliver of the same delivery, the losing request SHALL NOT get a 500 or a database-locked error.

When the write lock cannot be taken before SQLite's lock wait ends, for example because another writer such as a `run_billing` period or a payment holds it longer, the redeliver SHALL roll back, change nothing and write no audit row. The API SHALL respond 409 with body `{"detail": "The delivery is being changed by another request. Try again."}`.

#### Scenario: Redeliver a pending delivery
- **WHEN** the test captures a pending delivery's status, attempts, next_attempt_at and last_error, then an admin redelivers it
- **THEN** the response is 409 with the message above, and the re-read fields equal the captured ones

#### Scenario: Redeliver a succeeded delivery
- **WHEN** the test captures a succeeded delivery's fields, then an owner redelivers it
- **THEN** the response is 409 with the message above, and the re-read fields equal the captured ones

#### Scenario: Two redelivers at the same time
- **WHEN** a delivery on a file-based SQLite database is `failed` with `attempts = 5`, and a transactional test releases two threads together, each sending `POST .../webhook-deliveries/<id>/redeliver/` as an admin
- **THEN** one response is 200 and the other is 409 with body `{"detail": "Only failed deliveries can be redelivered."}`, and neither is 500
- **AND** the stored delivery is `pending` with `attempts = 0`, and exactly one new `webhook_delivery.redelivered` audit row exists for it

#### Scenario: Caller's role is re-checked on the fresh read
- **WHEN** an admin redelivers a `failed` delivery, and a hook the test installs in the redeliver service changes that admin's membership to `member` after the request's first role check and before its transaction starts
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the delivery is still `failed` with the `attempts`, `next_attempt_at` and `last_error` the test read before the request, and the audit table row count is unchanged

#### Scenario: Caller removed before the redeliver is made
- **WHEN** an admin redelivers a `failed` delivery, and a hook the test installs in the redeliver service deletes that admin's membership after the request's first role check and before its transaction starts
- **THEN** the response is 404 with body `{"detail": "Not found."}`
- **AND** the delivery is still `failed` with the `attempts`, `next_attempt_at` and `last_error` the test read before the request, and the audit table row count is unchanged

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the unchanged-values update inside the redeliver to raise `django.db.OperationalError("database is locked")`, and an admin redelivers a `failed` delivery
- **THEN** the response is 409 with body `{"detail": "The delivery is being changed by another request. Try again."}`
- **AND** the delivery is still `failed` with the `attempts`, `next_attempt_at` and `last_error` the test read before the request, and the audit table row count is unchanged

### Requirement: Deliveries are otherwise read-only
The delivery viewset SHALL offer only list, retrieve and the `redeliver` action. POST to the list, and PUT, PATCH or DELETE on a delivery, SHALL return 405.

#### Scenario: Owner cannot edit a delivery
- **WHEN** an owner sends PATCH `{"status": "succeeded"}` to a delivery detail URL
- **THEN** the response is 405 with body `{"detail": "Method \"PATCH\" not allowed."}` and the delivery is unchanged

#### Scenario: Owner cannot create a delivery
- **WHEN** an owner POSTs to `/api/orgs/<slug>/webhook-deliveries/`
- **THEN** the response is 405 and the `WebhookDelivery` row count is unchanged
