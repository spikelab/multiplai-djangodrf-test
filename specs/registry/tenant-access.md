## ADDED Requirements

### Requirement: Tenant router under /api/orgs/<org_slug>/
`config/urls.py` SHALL mount a tenant router at `/api/orgs/<org_slug>/` (R11 changes). Every tenant viewset in this and later components SHALL be registered on that router.

#### Scenario: This component's routes resolve
- **WHEN** a test resolves `/api/orgs/acme/`, `/api/orgs/acme/memberships/`, `/api/orgs/acme/customers/`, `/api/orgs/acme/products/`, `/api/orgs/acme/prices/` and `/api/orgs/acme/audit-log/`
- **THEN** each resolves to a view, with `org_slug` equal to `acme`

### Requirement: Organization resolved from the slug for every tenant request
A single base viewset or mixin SHALL resolve the organization and the caller's membership from `<org_slug>` once per request. Every tenant viewset SHALL use it (R20 changes).

#### Scenario: Member's request is resolved
- **WHEN** a member of organization `acme` sends `GET /api/orgs/acme/customers/`
- **THEN** the response is 200 and lists only customers of `acme`

### Requirement: Non-members and unknown slugs get the same 404
A request from an authenticated user who has no membership in the organization, or a request for a slug that no organization has, SHALL get 404, never 403. Both SHALL return the same body, `{"detail": "Not found."}`.

#### Scenario: Non-member is refused with 404
- **WHEN** a user who is a member of `beta` only sends `GET /api/orgs/acme/` and `GET /api/orgs/acme/customers/`
- **THEN** each response is 404 with body `{"detail": "Not found."}`

#### Scenario: Unknown slug
- **WHEN** a member of `acme` sends `GET /api/orgs/no-such-org/customers/`
- **THEN** the response is 404 with body `{"detail": "Not found."}`, byte-identical to the non-member response

#### Scenario: Non-member write is also 404
- **WHEN** a user who is not a member of `acme` posts a valid customer to `/api/orgs/acme/customers/`
- **THEN** the response is 404 with body `{"detail": "Not found."}` and no customer is created

#### Scenario: Cross-organization 404 on every viewset of this component
- **WHEN** a non-member of `acme` sends a request to the organization, memberships, customers, products, prices and audit-log endpoints of `acme`, and then a member of `acme` sends the same requests for slug `no-such-org`
- **THEN** every response is 404 with body `{"detail": "Not found."}`

### Requirement: Tenant querysets are filtered by the organization
Every tenant queryset SHALL be filtered by the resolved organization. An object id that belongs to another organization SHALL be treated as not found. A related-object id sent in a request body that belongs to another organization SHALL be refused exactly like an id that does not exist: 400 with body `{"<field>": ["Invalid pk \"<id>\" - object does not exist."]}`. This applies to every related field of every tenant serializer in this and later components, whenever the request sets that field. A related field that a component makes write-once, so that a value sent for it on update is not applied, whether the value is ignored or the request is refused, is not set by an update request and its value is not looked up; that component states what an id sent there on update receives. The price `product` field is such a field (see "A price can only be deactivated after creation").

The `Invalid pk` rule applies to request bodies only, not to query parameters. A list filter whose query parameter names a record by id, such as the `customer` and `invoice` list filters of later components, SHALL be applied to the resolved organization's rows only, in this and later components. An id of another organization's record, or an id that no record has, SHALL match nothing: the response is 200 with `count` 0, null `next` and `previous` and an empty `results`, never 400 and never 404. The audit log's `object_type` and `object_id` filters are not such filters: they do not look up the record they name, and their rule is stated in "Audit log filters by object type and id".

Every 404 from a tenant endpoint of this and later components that comes from a failed lookup SHALL have the body `{"detail": "Not found."}`. A failed lookup is an unknown or foreign slug, a caller who is not a member, an object id of another organization, or an id in the caller's own organization that does not exist. This replaces the framework's default lookup message, such as `No Customer matches the given query.`, which the tenant base viewset SHALL NOT pass on. The one exception is a page number past the end of a list: that 404 keeps the pagination body `{"detail": "Invalid page."}` (see "Page-number pagination at 50 per page"), and the tenant base viewset SHALL NOT rewrite it.

#### Scenario: Object of another organization through a member's own slug
- **WHEN** a user who is a member of both `acme` and `beta` sends `GET /api/orgs/acme/customers/<id>/` with the id of a `beta` customer
- **THEN** the response is 404 with body `{"detail": "Not found."}`

#### Scenario: Unknown id in the caller's own organization
- **WHEN** a member of `acme` sends `GET /api/orgs/acme/customers/<id>/`, `GET /api/orgs/acme/products/<id>/` and `GET /api/orgs/acme/memberships/<id>/` with an id that no row has
- **THEN** each response is 404 with body `{"detail": "Not found."}`, byte-identical to the response for a `beta` customer's id

#### Scenario: Page past the end is not rewritten
- **WHEN** `acme` has 1 customer and a member of `acme` sends `GET /api/orgs/acme/customers/?page=99`
- **THEN** the response is 404 with body `{"detail": "Invalid page."}`

#### Scenario: List never mixes organizations
- **WHEN** `acme` and `beta` each have one customer and a member of both lists `/api/orgs/acme/customers/`
- **THEN** `count` is 1 and the only result is the `acme` customer

#### Scenario: Related id of another organization in a body
- **WHEN** a user who is an admin of both `acme` and `beta` posts a price to `/api/orgs/acme/prices/` whose `product` is a `beta` product id
- **THEN** the response is 400 with body `{"product": ["Invalid pk \"<id>\" - object does not exist."]}` and no price is created

#### Scenario: Audit log filter value naming another organization's record or no audit row
- **WHEN** an owner of `acme` only lists `/api/orgs/acme/audit-log/?object_type=membership&object_id=<id of a beta membership that has audit rows>`, and then `/api/orgs/acme/audit-log/?object_type=membership&object_id=<an id that no acme audit row names>`
- **THEN** each response is 200 with `count` 0, null `next` and `previous` and an empty `results`

### Requirement: Role ranks and per-action minimum role
Roles SHALL rank `owner` > `admin` > `member` > `viewer`. Each tenant viewset SHALL declare a minimum role per action through the shared mechanism, and a caller whose role ranks below it SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. Safe methods (GET, HEAD, OPTIONS) with no declared minimum SHALL default to `viewer`. Unsafe actions that a viewset offers with no declared minimum SHALL default to `owner`. Other components declare their own minimums with this mechanism.

A method that a route does not offer SHALL be checked against the viewset's write minimum. The write minimum is the lowest minimum role that applies to any of the viewset's unsafe actions after the defaults above, or, for a viewset that offers no unsafe action, the minimum role of its reads. A caller whose role meets the write minimum SHALL get 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`. A caller below it SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. This one rule applies to every tenant viewset of this and later components. Anonymous callers still get 401 and non-members 404 before any role check.

Tenant viewsets of this and later components SHALL offer updates through `PATCH` only and SHALL NOT offer `PUT`, unless the component's spec states that a route offers `PUT`. A `PUT` that is not offered is answered under the rule for methods not offered above. In this component, no route offers `PUT`.

#### Scenario: Role below the minimum
- **WHEN** a viewer posts a valid customer to `/api/orgs/<slug>/customers/`, where the declared minimum is `member`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no customer is created

#### Scenario: Undeclared unsafe action falls back to owner
- **WHEN** a test-only tenant viewset declares no minimum for `create`, and an admin and then an owner post to it
- **THEN** the admin gets 403 with body `{"detail": "You do not have permission to perform this action."}` and the owner gets 201

#### Scenario: Undeclared read falls back to viewer
- **WHEN** a viewer sends `GET` to the same test-only viewset's list
- **THEN** the response is 200

#### Scenario: Method not offered, caller meets the write minimum
- **WHEN** a member sends `DELETE /api/orgs/<slug>/customers/<id>/` (customers write minimum `member`), and an admin sends `DELETE /api/orgs/<slug>/products/<id>/` (products write minimum `admin`)
- **THEN** the responses are 405 with bodies `{"detail": "Method \"DELETE\" not allowed."}`
- **AND** the customer and the product still exist

#### Scenario: Method not offered, caller below the write minimum
- **WHEN** a viewer sends `DELETE /api/orgs/<slug>/customers/<id>/`, and a member sends `POST /api/orgs/<slug>/audit-log/` (audit log write minimum `admin`)
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the customer still exists and the AuditLog row count is unchanged

#### Scenario: PUT is not offered on this component's viewsets
- **WHEN** a member sends `PUT` with all fields to a customer, an admin sends `PUT` with all fields to a product, and a viewer sends `PUT` with all fields to their own membership (memberships write minimum `viewer`); and then a viewer sends `PUT` to a customer and a member sends `PUT` to a product
- **THEN** the first three responses are 405 with body `{"detail": "Method \"PUT\" not allowed."}`
- **AND** the last two are 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the customer, the product and the membership match what the test read before the requests

### Requirement: Viewer reads this component's tenant data
A viewer SHALL be able to read the organization settings, memberships, customers, products and prices. The audit log is closed to viewers (see audit-log).

#### Scenario: Viewer reads
- **WHEN** a viewer sends `GET` to `/api/orgs/<slug>/`, `/memberships/`, `/customers/`, `/products/` and `/prices/` of their organization
- **THEN** each response is 200

#### Scenario: Viewer writes are refused
- **WHEN** a viewer sends a valid POST to customers, products, prices and memberships, and a valid PATCH to the organization
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}` and nothing in the database changes

### Requirement: Server-set fields are read-only
Fields that the server sets (organization, slug, timestamps, archived_at, audit fields) SHALL be read-only. Values the client sends for them SHALL be ignored, and the response SHALL show the server's values.

#### Scenario: Organization in a customer body is ignored
- **WHEN** a member of `acme` posts `{"name": "C", "email": "c@example.com", "organization": <id of beta>}` to `/api/orgs/acme/customers/`
- **THEN** the response is 201, and the created customer belongs to `acme`
