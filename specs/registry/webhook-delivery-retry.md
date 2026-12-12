## ADDED Requirements

### Requirement: Recording a successful attempt
`record_attempt(delivery, ok=True, error=None)` on a `pending` delivery SHALL increment `attempts` by 1, set `status` to `succeeded` and set `next_attempt_at` to null.

#### Scenario: Success on first attempt
- **WHEN** `record_attempt` is called with `ok=True` on a pending delivery with `attempts = 0`
- **THEN** the stored delivery has `status = succeeded`, `attempts = 1` and `next_attempt_at` null

### Requirement: Exponential backoff on failure
`record_attempt(delivery, ok=False, error=<text>)` on a `pending` delivery SHALL increment `attempts` by 1, set `last_error` to `<text>`, and set `next_attempt_at` to the call time plus 2^(n−1) minutes, where n is the new `attempts` value: 1, 2, 4, 8 and 16 minutes. For failures 1 to 4, the delivery SHALL stay `pending`. On failure 5, the delivery SHALL become `failed`, with `next_attempt_at` set to the call time plus 16 minutes. This follows the backoff use case: `next_attempt_at` moves 1, 2, 4, 8 and then 16 minutes later, and the delivery reads `failed` after the fifth failure. A `failed` delivery accepts no further attempts; only redeliver makes it `pending` again.

This is the confirmed product decision for failure 5. The use case states that a failed delivery keeps `next_attempt_at` 16 minutes after the fifth failure, so the value is kept and not cleared; the plan's earlier default of clearing it is replaced by this rule. On a `failed` delivery, `next_attempt_at` only records when the next attempt would have been due under the schedule. It schedules nothing: `record_attempt` refuses the delivery (see S6) until redeliver resets it.

#### Scenario: Five failures follow the schedule
- **WHEN** with the clock frozen at time T a test calls `record_attempt(ok=False, error="timeout n")` five times on one pending delivery, re-reading it from the database after each call
- **THEN** after calls 1 to 4 the delivery is `pending` with `attempts` 1, 2, 3, 4, `next_attempt_at` T+1, T+2, T+4, T+8 minutes and `last_error` `timeout 1` to `timeout 4`; after call 5 it is `failed` with `attempts = 5`, `next_attempt_at` T+16 minutes and `last_error = "timeout 5"`

#### Scenario: Success after earlier failures
- **WHEN** a pending delivery with `attempts = 2` gets `record_attempt(ok=True)`
- **THEN** it is `succeeded` with `attempts = 3` and `next_attempt_at` null

### Requirement: S6 – attempts on a finished delivery are refused
`record_attempt` SHALL make its change in one transaction. SQLite has no row locks, so `record_attempt` SHALL NOT rely on `select_for_update` or on the caller's in-memory instance. That transaction SHALL first take SQLite's write lock with an update to the delivery's row that leaves its values unchanged, and only then re-read the delivery's row and check its `status` against that fresh read. If the fresh row's `status` is `succeeded` or `failed`, it SHALL raise `webhooks.services.DeliveryNotPending` with the message `Delivery <id> is <status>; only pending deliveries accept attempts.` and SHALL write nothing. Otherwise it SHALL compute the new `attempts`, `status`, `next_attempt_at` and `last_error` from the fresh read. A concurrent call therefore waits until the first one commits and then checks against the committed state. If the first call left the delivery `succeeded` or `failed`, the losing call raises `DeliveryNotPending` with the message above and writes no change and no audit row. If the delivery is still `pending`, the losing call records its attempt against the fresh values. When the only other writer is another `record_attempt` call on the same delivery, neither call SHALL raise a database-locked error or any error other than `DeliveryNotPending`.

When the write lock cannot be taken before SQLite's lock wait ends, for example because another writer such as a `run_billing` period or a payment holds it longer, `record_attempt` SHALL roll back, change nothing and write no audit row. It SHALL not catch or convert the error: it passes the `django.db.OperationalError` on to its caller unchanged, with its `database is locked` message.

#### Scenario: test_S6_record_attempt_on_succeeded_delivery
- **WHEN** the test captures `status`, `attempts`, `next_attempt_at` and `last_error` of a succeeded delivery from the database, then calls `record_attempt` with `ok=True` and again with `ok=False`
- **THEN** each call raises `DeliveryNotPending`, and the four re-read values equal the captured ones

#### Scenario: test_S6_record_attempt_on_failed_delivery
- **WHEN** the test captures the same four fields of a failed delivery, then calls `record_attempt` with `ok=True` and again with `ok=False`
- **THEN** each call raises `DeliveryNotPending`, and the four re-read values equal the captured ones

#### Scenario: Stale in-memory instance cannot bypass the check
- **WHEN** a test loads a pending delivery into memory, marks the same row `succeeded` through a separate query, then calls `record_attempt` with the stale instance
- **THEN** the call raises `DeliveryNotPending` and the stored row is unchanged

#### Scenario: test_S6_concurrent_final_attempts
- **WHEN** a delivery on a file-based SQLite database is `pending` with `attempts = 0`, and a transactional test releases two threads together, each calling `record_attempt(ok=True)` with its own in-memory instance of that delivery
- **THEN** one call returns and the other raises `DeliveryNotPending` with the message above, and neither raises a database-locked error or any other error
- **AND** the stored delivery is `succeeded` with `attempts = 1`, and exactly one `webhook_delivery.succeeded` audit row exists for it

#### Scenario: test_S6_concurrent_failures_both_count
- **WHEN** a delivery on a file-based SQLite database is `pending` with `attempts = 0`, and a transactional test releases two threads together, each calling `record_attempt(ok=False, error="x")`
- **THEN** both calls return without error, and the stored delivery is `pending` with `attempts = 2`

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the unchanged-values update inside `record_attempt` to raise `django.db.OperationalError("database is locked")`, and calls `record_attempt(ok=True)` on a pending delivery
- **THEN** the call raises `django.db.OperationalError` whose message contains `database is locked`
- **AND** the delivery's `status`, `attempts`, `next_attempt_at` and `last_error` match what the test read before the call, and the audit table row count is unchanged
