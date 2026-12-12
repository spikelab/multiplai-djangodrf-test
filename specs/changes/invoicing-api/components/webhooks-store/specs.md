# Capability: webhook-endpoints

## ADDED Requirements

### Requirement: Webhook endpoint model and registration
The `webhooks` app SHALL be added to `INSTALLED_APPS` and SHALL define `WebhookEndpoint` with these fields: `organization`, `url`, `event_types` (a list of event type names), `active` (default `true`) and `signing_secret`. The model SHALL be registered in Django admin without tenant scoping. The admin changelist, add page and change page for `WebhookEndpoint` SHALL NOT show `signing_secret`, so that after the API create response nobody can read an endpoint's secret, including staff users in Django admin. An endpoint added through Django admin SHALL get a `signing_secret` generated the same way as one created through the API. `tests/factories.py` SHALL gain a plain-function factory for it. `manage.py check` at `fail_level=WARNING` SHALL stay clean.

The `WebhookEndpoint` add and change pages in Django admin SHALL hold `url` and `event_types` to the same field rules as the API: `url` must be a valid URL, and `event_types` must follow "Closed list of event types" (only the 13 names, at least one name, no duplicates, stored in the order of that list). A form that breaks one of these rules SHALL be refused: the page is shown again with the same error message the API would put under that field, such as `Unknown event type: invoice.deleted.` or `Enter a valid URL.`, and no endpoint is created or changed. Every value that admin stores therefore reads back through the API as a value the API itself accepts.

An endpoint's `organization` SHALL be set only on the admin add page. On the admin change page it SHALL be read-only, and no admin action or form SHALL change it. An endpoint, and every delivery stored for it, therefore stays in the organization the endpoint was created in: only that organization's admins and owners can read those deliveries through the API, and no other organization's list ever includes them. Apart from these field rules, admin edits of endpoints are not held to this component's API rules: they make no role check, take no write lock under the shared rule, and write no audit row (see "Webhook state changes are audited").

#### Scenario: App and admin check clean
- **WHEN** `tests/test_smoke.py` runs the system check at `fail_level=WARNING` with the `webhooks` app installed
- **THEN** the check reports no errors or warnings

#### Scenario: Endpoint is visible in admin across organizations
- **WHEN** a superuser opens the `WebhookEndpoint` changelist in Django admin while endpoints exist for two organizations
- **THEN** the response is 200 and lists the endpoints of both organizations

#### Scenario: Admin pages never show the signing secret
- **WHEN** a superuser opens the `WebhookEndpoint` changelist and the change page of an existing endpoint in Django admin
- **THEN** both responses are 200, and neither response body contains the endpoint's stored `signing_secret` value or a `signing_secret` form field

#### Scenario: Endpoint added in admin gets a generated secret
- **WHEN** a superuser posts the `WebhookEndpoint` add form in Django admin with an organization, a `url` and `event_types`
- **THEN** the endpoint is created with a non-empty `signing_secret`, and the add form had no `signing_secret` field

#### Scenario: Admin refuses an unknown event type
- **WHEN** a superuser posts the `WebhookEndpoint` add form with an organization, `url` `https://example.com/hook` and `event_types` containing `invoice.deleted`, and then posts the change form of an existing endpoint subscribed to `invoice.paid` with `event_types` containing `invoice.deleted`
- **THEN** each response re-shows the form with the error `Unknown event type: invoice.deleted.`
- **AND** no endpoint is created, and the existing endpoint's `event_types` is still `["invoice.paid"]`

#### Scenario: Admin refuses an invalid URL
- **WHEN** a superuser posts the `WebhookEndpoint` add form with an organization, `url` `not a url` and `event_types` `["invoice.paid"]`
- **THEN** the response re-shows the form with the error `Enter a valid URL.`, and no endpoint is created

#### Scenario: Endpoint organization cannot be changed in admin
- **WHEN** an endpoint of `acme` has one delivery, and a superuser opens its change page in Django admin and then posts the change form with `organization` set to `beta`'s id
- **THEN** the change page shows `organization` as read-only, with no `organization` form field
- **AND** the endpoint still belongs to `acme`, an admin of `beta` listing `/api/orgs/beta/webhook-deliveries/` does not see the delivery, and an admin of `acme` listing `/api/orgs/acme/webhook-deliveries/` still sees it

### Requirement: Closed list of event types
The system SHALL accept exactly these 13 event type names, each equal to the audited action it reports: `invoice.finalized`, `invoice.paid`, `invoice.voided`, `invoice.marked_uncollectible`, `payment.created`, `refund.created`, `credit_note.created`, `subscription.created`, `subscription.renewed`, `subscription.canceled`, `membership.created`, `membership.updated`, `membership.deleted`. This list is the set of webhook event types only; it is not the set of audit actions. Any other audit action that this or another component records, including the webhook audit actions of this component, SHALL be written to the audit log as specified there, SHALL create no webhook delivery, and SHALL NOT be accepted in `event_types`. Adding an audit action elsewhere SHALL NOT change this list.

`event_types` is a set of names:
- It SHALL hold at least one name. An empty list on create, PUT or PATCH SHALL get 400 with body `{"event_types": ["Select at least one event type."]}`, and no endpoint is created or changed.
- It SHALL NOT name the same type twice. A list with a repeated name SHALL get 400 with body `{"event_types": ["Duplicate event type: <name>."]}`, naming the first repeated name, and no endpoint is created or changed.
- The order of names does not matter. The server SHALL store and return `event_types` in the order the 13 names are listed above, whatever order the client sends. Two lists with the same names in a different order are equal, both when a value is stored and when a PUT or PATCH is compared with the stored value (see "Edit and deactivate an endpoint without touching existing deliveries").

#### Scenario: Every known type is accepted
- **WHEN** an admin creates an endpoint at `POST /api/orgs/<slug>/webhook-endpoints/` with `event_types` set to all 13 names
- **THEN** the response is 201 and `event_types` in the response lists all 13 names

#### Scenario: Unknown event type is refused
- **WHEN** an admin creates or updates an endpoint with `event_types` containing `invoice.deleted`
- **THEN** the response is 400 with body `{"event_types": ["Unknown event type: invoice.deleted."]}`, and no endpoint is created or changed

#### Scenario: Audit action outside the list creates no delivery
- **WHEN** a test calls `record_event` with action `customer.archived` in an organization whose one active endpoint is subscribed to all 13 event types
- **THEN** exactly one new audit row with action `customer.archived` exists, and the `WebhookDelivery` table row count is unchanged

#### Scenario: Webhook audit action is not an event type
- **WHEN** an admin creates or updates an endpoint with `event_types` containing `webhook_endpoint.updated`
- **THEN** the response is 400 with body `{"event_types": ["Unknown event type: webhook_endpoint.updated."]}`, and no endpoint is created or changed

#### Scenario: Empty event type list is refused
- **WHEN** an admin creates an endpoint with `event_types` `[]`, and PATCHes an existing endpoint with `{"event_types": []}`
- **THEN** each response is 400 with body `{"event_types": ["Select at least one event type."]}`, no endpoint is created, and the existing endpoint's `event_types` is unchanged

#### Scenario: Duplicate event type is refused
- **WHEN** an admin creates an endpoint with `event_types` `["invoice.paid", "invoice.paid"]`
- **THEN** the response is 400 with body `{"event_types": ["Duplicate event type: invoice.paid."]}`, and no endpoint is created

#### Scenario: Event types are stored in list order
- **WHEN** an admin creates an endpoint with `event_types` `["payment.created", "invoice.paid"]`
- **THEN** the response is 201, and `event_types` in the response and in a later GET is `["invoice.paid", "payment.created"]`

### Requirement: Create a webhook endpoint
An admin or owner SHALL create an endpoint with `url` and `event_types`. The server SHALL set `organization` from the URL slug and SHALL ignore any `organization` or `signing_secret` value the client sends.

#### Scenario: Endpoint is created in the caller's organization
- **WHEN** an admin of organization `acme` posts `{"url": "https://example.com/hook", "event_types": ["invoice.paid"], "organization": <id of another org>}` to `/api/orgs/acme/webhook-endpoints/`
- **THEN** the response is 201, the stored endpoint belongs to `acme`, and `active` is `true`

#### Scenario: Invalid URL is refused
- **WHEN** an admin posts an endpoint with `url` set to `not a url`
- **THEN** the response is 400 with body `{"url": ["Enter a valid URL."]}` and no endpoint is created

### Requirement: Signing secret is generated and shown once
On create, the server SHALL generate `signing_secret` with Python's `secrets` module and SHALL return it only in the create response. No GET, list, PUT or PATCH response SHALL include the `signing_secret` key.

#### Scenario: Create response contains the secret
- **WHEN** an admin creates an endpoint
- **THEN** the 201 response contains a non-empty `signing_secret` equal to the value stored on the endpoint

#### Scenario: Client-supplied secret is ignored
- **WHEN** an admin creates an endpoint with `"signing_secret": "chosen-by-client"`
- **THEN** the stored and returned `signing_secret` is not `chosen-by-client`

#### Scenario: Later reads never contain the secret
- **WHEN** an admin or owner sends GET for the endpoint detail, GET for the endpoint list, and PATCH `{"url": "https://example.com/new"}` on the endpoint
- **THEN** none of the three responses contains a `signing_secret` key

#### Scenario: Two endpoints get different secrets
- **WHEN** an admin creates two endpoints in a row
- **THEN** the two `signing_secret` values in the create responses differ

### Requirement: Edit and deactivate an endpoint without touching existing deliveries
An admin or owner SHALL change `url`, `event_types` and `active` with PATCH or PUT. Changes SHALL apply only to events recorded afterwards. Deliveries that already exist for the endpoint SHALL be kept. Endpoints SHALL NOT be deleted through the API; DELETE SHALL return 405, so that deliveries are never removed with their endpoint.

Outside the API, deliveries SHALL be kept too. The foreign key from `WebhookDelivery` to `WebhookEndpoint` SHALL use `on_delete=PROTECT`. Deleting an endpoint that has at least one delivery SHALL therefore be refused, whether a staff user deletes it in Django admin, or a staff user deletes its organization in Django admin and the delete would reach the endpoint. Nothing is deleted in that case: the organization, the endpoint and its deliveries all stay. An endpoint with no deliveries MAY be deleted in Django admin.

Endpoint create, PUT and PATCH through the API are guarded changes under the shared rule in "SQLite stays the database" (tenancy-core). Each SHALL run with its audit row in one `transaction.atomic` block. The first statement inside that block SHALL take SQLite's write lock with an update that leaves the stored values unchanged: for create, an update to the organization's row; for PUT and PATCH, an update to the endpoint's row. Only then SHALL it re-read the caller's membership in the organization and, for PUT and PATCH, the endpoint's row. Every check SHALL be made against that fresh read, never against a role, membership or endpoint read earlier in the request. The checks run in this order, and the first that fails decides the response:
1. The caller no longer has a membership in the organization: 404 with body `{"detail": "Not found."}`.
2. The caller's current role is below `admin`: 403 with body `{"detail": "You do not have permission to perform this action."}`.
3. For PUT and PATCH, the endpoint no longer exists: 404 with body `{"detail": "Not found."}`.
4. For PUT and PATCH, the values sent are compared with the endpoint's freshly read values. `event_types` is compared as a set of names, so a list with the same names in a different order is equal to the stored one (see "Closed list of event types"). When all are equal, the response is 200 and no audit row is written. Otherwise the change is applied, and the `webhook_endpoint.updated` row's from_state is taken from the freshly read `active`.

A concurrent create, PUT or PATCH therefore waits until the first one commits and then is checked against the committed state. A request whose caller was removed by a membership change that commits first gets the step 1 response, and one whose caller was demoted below `admin` gets the step 2 response. A PATCH or PUT whose values already equal the stored ones once the other request has committed gets 200 and writes no audit row. A refused request writes no change and no audit row, and no request SHALL get a 500 or a raw database-locked error.

If the write lock still cannot be taken when SQLite's busy timeout expires, the request SHALL be rolled back, change nothing and write no audit row. A create SHALL then get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and a PUT or PATCH SHALL get 409 with body `{"detail": "The webhook endpoint is being changed by another request. Try again."}`.

#### Scenario: Deactivating keeps existing deliveries
- **WHEN** the test records the ids of the deliveries listed for an endpoint, then an admin PATCHes the endpoint with `{"active": false}`
- **THEN** `GET /api/orgs/<slug>/webhook-deliveries/` still lists every recorded id with the same status and attempts as before

#### Scenario: Changing event types keeps existing deliveries
- **WHEN** an endpoint subscribed to `invoice.paid` has one delivery for an `invoice.paid` event, and an admin PATCHes it to `{"event_types": ["payment.created"]}`
- **THEN** that delivery is still listed, and the next `invoice.paid` event creates no delivery for this endpoint

#### Scenario: Reordered event types change nothing
- **WHEN** an endpoint has `event_types` `["invoice.paid", "payment.created"]`, and an admin PATCHes it with `{"event_types": ["payment.created", "invoice.paid"]}`
- **THEN** the response is 200 with `event_types` `["invoice.paid", "payment.created"]`, and the audit table row count is unchanged

#### Scenario: Delete is not offered
- **WHEN** an owner sends DELETE to an endpoint detail URL
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the endpoint still exists

#### Scenario: Admin delete of an endpoint with deliveries is refused
- **WHEN** an endpoint has one delivery, and a superuser posts the confirmation of the `WebhookEndpoint` delete page for it in Django admin
- **THEN** the endpoint and its delivery still exist, with the same field values the test read before the request
- **AND** a test that calls `delete()` on the same endpoint gets `django.db.models.ProtectedError`

#### Scenario: Admin delete of an organization with deliveries is refused
- **WHEN** organization `acme` has an endpoint with one delivery, and a superuser posts the confirmation of the `Organization` delete page for `acme` in Django admin
- **THEN** `acme`, the endpoint and the delivery still exist
- **AND** a test that calls `delete()` on `acme` gets `django.db.models.ProtectedError`

#### Scenario: Endpoint without deliveries can be deleted in admin
- **WHEN** an endpoint has no deliveries, and a superuser posts the confirmation of its delete page in Django admin
- **THEN** the endpoint no longer exists

#### Scenario: Endpoint writes take the write lock first
- **WHEN** a test captures the SQL that an admin's endpoint create and an admin's endpoint PATCH each run, with `CaptureQueriesContext`
- **THEN** for the create, the first statement run inside the atomic block is an `UPDATE` of the organization's row, and for the PATCH an `UPDATE` of the endpoint's row
- **AND** every `SELECT` of the caller's membership and of the endpoint made for the checks comes after that `UPDATE`

#### Scenario: Two deactivations at the same time
- **WHEN** an active endpoint on a file-based SQLite database is PATCHed by two threads that a transactional test releases together, each sending `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one new `webhook_endpoint.updated` audit row exists for the endpoint, with from_state `active` and to_state `inactive`

#### Scenario: Caller demoted or removed before the change is made
- **WHEN** an admin PATCHes an endpoint with `{"active": false}`, and a hook the test installs in the endpoint service changes that admin's membership to `member` after the request's first role check and before its transaction starts; and separately an admin creates an endpoint, and such a hook deletes that admin's membership
- **THEN** the PATCH response is 403 with body `{"detail": "You do not have permission to perform this action."}`, and the create response is 404 with body `{"detail": "Not found."}`
- **AND** the endpoint is still active, no new endpoint exists, and the audit table row count matches what the test counted before the requests

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the unchanged-values updates inside endpoint create and endpoint PATCH to raise `django.db.OperationalError("database is locked")`, and an admin creates an endpoint and PATCHes an existing one with `{"active": false}`
- **THEN** the create response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and the PATCH response is 409 with body `{"detail": "The webhook endpoint is being changed by another request. Try again."}`, and neither is 500
- **AND** the endpoint count, the existing endpoint's fields and the audit table row count match what the test read before the requests

### Requirement: Webhook state changes are audited
Every state change of a webhook endpoint or delivery made through the API, by redeliver or by `record_attempt` SHALL write one audit row through `record_event`, in the same transaction as the change, with the endpoint or delivery as the audited object. The actions SHALL be: `webhook_endpoint.created` on create; `webhook_endpoint.updated` on a PUT or PATCH that changes at least one stored value, including a change of `active`; `webhook_delivery.redelivered` on redeliver; `webhook_delivery.succeeded` when `record_attempt` sets `status = succeeded`; and `webhook_delivery.failed` when `record_attempt` sets `status = failed`. A PUT or PATCH whose values all equal the stored ones SHALL return 200 and write no audit row. API changes SHALL record the requesting user as actor; `record_attempt` SHALL record no actor. A failed attempt that leaves the delivery `pending` SHALL write no audit row. Refused requests and refused attempts SHALL write no audit row. No audit row SHALL contain the endpoint's `signing_secret`. These actions are not webhook event types and SHALL create no delivery. Whether a PUT or PATCH changes a stored value, and the `active` value before the change, are taken from the fresh read described in "Edit and deactivate an endpoint without touching existing deliveries".

Each row SHALL carry these states:

| Action | from_state | to_state |
|---|---|---|
| `webhook_endpoint.created` | null | `active` if the stored `active` is true after create, otherwise `inactive` |
| `webhook_endpoint.updated` | `active` or `inactive`, from `active` before the change | `active` or `inactive`, from `active` after the change |
| `webhook_delivery.redelivered` | `failed` | `pending` |
| `webhook_delivery.succeeded` | `pending` | `succeeded` |
| `webhook_delivery.failed` | `pending` | `failed` |

Changes made in Django admin SHALL write no audit row. Admin is the unscoped operator tool: staff can add, edit and delete endpoints there, subject to the field rules and the fixed `organization` in "Webhook endpoint model and registration" and the delete rule in "Edit and deactivate an endpoint without touching existing deliveries", and deliveries are view-only there (see "Webhook delivery model and registration").

#### Scenario: Deactivating an endpoint is audited
- **WHEN** an admin PATCHes an endpoint with `{"active": false}`
- **THEN** exactly one new audit row with action `webhook_endpoint.updated` exists for that endpoint with the admin as actor, it does not contain the endpoint's `signing_secret`, and the `WebhookDelivery` table row count is unchanged
- **AND** the row has from_state `active` and to_state `inactive`

#### Scenario: Endpoint creation is audited with its states
- **WHEN** an admin creates an endpoint
- **THEN** exactly one new audit row with action `webhook_endpoint.created` exists for it, with the admin as actor, from_state null and to_state `active`

#### Scenario: URL change keeps the same states
- **WHEN** an owner PATCHes an active endpoint with a new `url`
- **THEN** exactly one new `webhook_endpoint.updated` row exists for it, with from_state `active` and to_state `active`

#### Scenario: PATCH that changes nothing writes no row
- **WHEN** an admin PATCHes an endpoint with its current `url` and `event_types`
- **THEN** the response is 200 and the audit table row count is unchanged

#### Scenario: Redelivery is audited
- **WHEN** an owner redelivers a `failed` delivery
- **THEN** exactly one new audit row with action `webhook_delivery.redelivered` exists for that delivery with the owner as actor
- **AND** the row has from_state `failed` and to_state `pending`

#### Scenario: Final attempt outcomes are audited
- **WHEN** a test calls `record_attempt(ok=True)` on one pending delivery, and calls `record_attempt(ok=False, error="x")` five times on another
- **THEN** exactly one `webhook_delivery.succeeded` audit row exists for the first delivery, exactly one `webhook_delivery.failed` audit row exists for the second, both have no actor, and the first four failures wrote no audit row
- **AND** the `succeeded` row has from_state `pending` and to_state `succeeded`, and the `failed` row has from_state `pending` and to_state `failed`

#### Scenario: Refused changes write no audit row
- **WHEN** an admin redelivers a `pending` delivery and a test calls `record_attempt` on a `succeeded` delivery
- **THEN** the redeliver returns 409, the call raises `DeliveryNotPending`, and the audit table row count is unchanged

#### Scenario: Admin changes write no audit row
- **WHEN** a superuser adds an endpoint and then changes its `active` flag through Django admin
- **THEN** both changes are stored, and the audit table row count is unchanged

# Capability: webhook-event-fanout

## ADDED Requirements

### Requirement: Webhook delivery model and registration
The `webhooks` app SHALL define `WebhookDelivery` with these fields: `endpoint`, `event_type`, `payload` (JSON), `status` (`pending`, `succeeded` or `failed`), `attempts` (integer), `next_attempt_at` (nullable datetime) and `last_error` (text). The model SHALL be registered in Django admin. Deliveries SHALL be view-only in Django admin: the admin SHALL offer no add, change or delete for `WebhookDelivery`, so that a delivery's `status`, `attempts`, `next_attempt_at` and `last_error` change only through `record_attempt` and redeliver. `tests/factories.py` SHALL gain a plain-function factory for it.

#### Scenario: Delivery is visible in admin
- **WHEN** a superuser opens the `WebhookDelivery` changelist in Django admin
- **THEN** the response is 200 and lists deliveries of every organization

#### Scenario: Delivery cannot be added, changed or deleted in admin
- **WHEN** a superuser sends GET to the `WebhookDelivery` add page, posts the change form of a pending delivery with `status` `succeeded`, and posts the confirmation of that delivery's delete page
- **THEN** each response is 403
- **AND** the delivery still exists with the `status`, `attempts`, `next_attempt_at` and `last_error` the test read before the requests

### Requirement: One pending delivery per active subscribed endpoint
`record_event` from `tenancy-core` SHALL be extended so that every audited event with one of the 13 event types creates exactly one `WebhookDelivery` for each endpoint that belongs to the event's organization, has `active = true`, and lists the event type in `event_types`. A new delivery SHALL have `status = pending`, `attempts = 0`, `last_error = ""` and `next_attempt_at` equal to the time it was created. Inactive endpoints, endpoints not subscribed to the type, and endpoints of other organizations SHALL get no delivery. Fan-out SHALL apply to events from API requests, membership changes and `manage.py run_billing`.

#### Scenario: Each of the 13 event types fans out
- **WHEN** for each of the 13 event types a test sets up two active endpoints subscribed to it, one inactive endpoint subscribed to it, one active endpoint subscribed only to a different type, and one active subscribed endpoint in another organization, then triggers the event through the action that produces it
- **THEN** exactly one pending delivery with `attempts = 0` exists for each of the two active subscribed endpoints, and none exists for the other three endpoints

#### Scenario: run_billing renewals fan out
- **WHEN** `manage.py run_billing` bills one period of a subscription in an organization with one active endpoint subscribed to `subscription.renewed`
- **THEN** that endpoint has exactly one pending `subscription.renewed` delivery for the period

#### Scenario: Organization with no endpoints
- **WHEN** an audited event is recorded in an organization that has no webhook endpoints
- **THEN** the audit row is written and the `WebhookDelivery` table row count is unchanged

### Requirement: Delivery payload form
Each delivery's `payload` SHALL be `{"type": <event type>, "created_at": <ISO 8601 time of the audit row>, "organization": <organization slug>, "data": <the audit row's data>}`, and its `event_type` SHALL equal `payload["type"]`. `data` SHALL be the same snapshot that `record_event` in `tenancy-core` stores in the audit row's `data`, taken under the rules stated there. For a delete event such as `membership.deleted`, that snapshot is the object's read serializer output as it was just before the delete, captured inside the same transaction, and the audit row's `object_id` is the deleted object's id; for every other event it is the read output after the change. The delivery SHALL NOT take its own, separate snapshot.

#### Scenario: Payload for a finalized invoice
- **WHEN** an admin finalizes an invoice in organization `acme` that has one active endpoint subscribed to `invoice.finalized`
- **THEN** the delivery's payload has exactly the keys `type`, `created_at`, `organization` and `data`; `type` is `invoice.finalized`; `organization` is `acme`; `created_at` equals the audit row's timestamp; and `data` equals the invoice read serializer output for that invoice after finalizing

#### Scenario: Payload for a deleted membership
- **WHEN** an owner removes a membership in an organization with an endpoint subscribed to `membership.deleted`, and the test captured that membership's read serializer output just before the delete
- **THEN** the delivery's `data` equals the captured output, including the membership's `id`, and equals the `data` of the `membership.deleted` audit row
- **AND** that audit row's `object_id` equals the deleted membership's id

### Requirement: Deliveries share the audit row's transaction
Deliveries SHALL be written in the same database transaction as the audit row they belong to. If the transaction rolls back, neither the audit row nor its deliveries SHALL remain.

#### Scenario: Failure after record_event rolls back both
- **WHEN** a test calls `record_event` for `invoice.paid` inside `transaction.atomic()` in an organization with one subscribed active endpoint, then raises an exception before the block ends
- **THEN** after the exception, the audit table and the `WebhookDelivery` table have the same row counts the test captured before the block

### Requirement: Nothing is sent
The `webhooks` app SHALL contain no code that opens a network connection or sends HTTP. An endpoint's `url` SHALL only be stored.

#### Scenario: Fan-out with network blocked
- **WHEN** the test suite patches `socket.socket.connect` to raise, then triggers every event type with subscribed endpoints and calls `record_attempt`
- **THEN** no call to the patched `connect` is made and the deliveries are created and updated as specified

# Capability: webhook-delivery-retry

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

# Capability: webhook-redelivery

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

# Capability: webhook-access

## ADDED Requirements

### Requirement: Admins and owners read and manage webhooks (R18)
R18 changes: `/api/orgs/<slug>/webhook-endpoints/` and `/api/orgs/<slug>/webhook-deliveries/` do not exist in `config/urls.py` today and are added. Admins and owners SHALL list and retrieve endpoints and deliveries, create and edit endpoints, and redeliver failed deliveries. Delivery reads SHALL show `id`, `endpoint`, `event_type`, `payload`, `status`, `attempts`, `next_attempt_at` and `last_error`.

#### Scenario: Owner reads deliveries with payload and last error
- **WHEN** an owner GETs `/api/orgs/<slug>/webhook-deliveries/` while a failed delivery with `last_error = "timeout"` exists
- **THEN** the response is 200, and that delivery's item shows all eight fields, with `payload` equal to the stored payload and `last_error = "timeout"`

#### Scenario: Admin manages an endpoint
- **WHEN** an admin creates, retrieves and PATCHes an endpoint in their organization
- **THEN** the responses are 201, 200 and 200

### Requirement: Members and viewers are refused (R18)
Per R18, members and viewers SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}` on every method of both webhook viewsets, including `redeliver`.

#### Scenario: Member is refused
- **WHEN** a member sends GET to the endpoint list, GET to the delivery list, POST to the endpoint list and POST to `redeliver` on a failed delivery
- **THEN** each response is 403 with the message above, and no endpoint or delivery changes

#### Scenario: Viewer is refused
- **WHEN** a viewer sends GET to the endpoint list and GET to a delivery detail
- **THEN** each response is 403 with the message above

### Requirement: Non-members and other organizations' objects get 404 (R18)
Per R18, a user who is not a member of `<slug>` SHALL get 404 on both webhook viewsets, the same response as a slug that does not exist. An admin of one organization SHALL get 404 for an endpoint or delivery id that belongs to another organization, and lists SHALL never include another organization's endpoints or deliveries. A delivery belongs to the organization of its endpoint, which never changes after the endpoint is created (see "Webhook endpoint model and registration").

#### Scenario: Non-member gets 404
- **WHEN** an admin of organization `beta` GETs `/api/orgs/acme/webhook-endpoints/` and `/api/orgs/acme/webhook-deliveries/`
- **THEN** both responses are 404 with the same body as a request to a slug that does not exist

#### Scenario: Foreign id under own slug gets 404
- **WHEN** an admin of `beta` GETs `/api/orgs/beta/webhook-endpoints/<id of an acme endpoint>/` and POSTs `/api/orgs/beta/webhook-deliveries/<id of a failed acme delivery>/redeliver/`
- **THEN** both responses are 404, and the `acme` delivery stays `failed`

#### Scenario: Lists are scoped
- **WHEN** both `acme` and `beta` have endpoints and deliveries, and an admin of `acme` lists both viewsets
- **THEN** every listed item belongs to `acme`

# Capability: build-verification

## ADDED Requirements

### Requirement: Fresh clone passes every check
The check SHALL run on a fresh clone of the head of the webhooks-store branch, the commit that merges, not on a fresh clone of `main` after the merge. On that fresh clone, dependencies SHALL first be installed with `uv sync`. That install step is the only step allowed to use the network: it may download from the package index or use a uv cache already filled in the container. After it, `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run` SHALL all pass without Docker, a database server or outbound network access. The app and its test run SHALL open no outbound connection.

The verification report SHALL record the SHA of the branch-head commit it checked. A fresh-clone check of `main` after the merge is outside this build: it is done by the whole-repo review before the `base-v1` tag. The report SHALL NOT claim a result for `main` after the merge.

#### Scenario: All commands pass
- **WHEN** `uv sync` has run on a fresh clone of the head of the webhooks-store branch, and then each of the five commands is run with network services unavailable and `UV_OFFLINE=1` set
- **THEN** each exits 0, `pytest -q` reports no failures or errors, and `makemigrations --check --dry-run` prints `No changes detected`

#### Scenario: Report names the checked commit and makes no post-merge claim
- **WHEN** the verification report is produced for the five commands
- **THEN** it states the SHA of the webhooks-store branch head the fresh clone was made from
- **AND** it states no result for a fresh clone of `main` after the merge, and notes that this check is done by the whole-repo review before the `base-v1` tag

### Requirement: Measured app size
`cloc --include-lang=Python` SHALL be run over the app directories, with `tests/` and every `migrations/` directory excluded. `cloc` is not a project dependency and SHALL NOT be added to `pyproject.toml`. The verification run SHALL use only a `cloc` already present in the container; it SHALL NOT install `cloc` for this check, because the `uv sync` step is the only step allowed to use the network. The report SHALL show at least 3,000 lines of code. If it shows fewer, the work SHALL stop and report the count, and no scope or padding SHALL be added. If `cloc` is not present in the container or cannot be run, the report SHALL mark the size as `not measured`, quote the error output, and SHALL NOT claim that the 3,000-line goal is met.

#### Scenario: cloc count is reported
- **WHEN** the `cloc` command is run on the merged build
- **THEN** its Python `code` figure is at least 3,000, or the verification report states the exact figure and the shortfall

#### Scenario: cloc is unavailable
- **WHEN** `cloc` is not present in the container
- **THEN** no attempt is made to install it, the verification report marks the size `not measured`, quotes the error output of the failed `cloc` call, and does not state that the 3,000-line goal is met

### Requirement: Verification table
The final report SHALL include a table with one row for each of the five commands and the `cloc` count. Each command row SHALL be marked pass or fail, and the `cloc` row SHALL be marked pass, fail or `not measured`. Each row SHALL quote the output line that proves the result.

#### Scenario: Table lists every command with proof
- **WHEN** the verification report is produced
- **THEN** it has six rows, each command row marked pass or fail and the `cloc` row marked pass, fail or `not measured`, and each row quotes an output line from that run, such as the `pytest` summary line and the `cloc` Python line or its error
