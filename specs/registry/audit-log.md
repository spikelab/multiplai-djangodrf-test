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
