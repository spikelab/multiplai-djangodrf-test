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
