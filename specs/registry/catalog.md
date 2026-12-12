## ADDED Requirements

### Requirement: Products are managed by admins and owners
`/api/orgs/<slug>/products/` SHALL let admin and owner create (POST) and edit (PATCH) products with `name` and `active` (default true). Every member can list and retrieve. Member and viewer writes SHALL get 403. DELETE and PUT SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `admin`), an admin or owner gets 405 with body `{"detail": "Method \"<METHOD>\" not allowed."}`, and a member or viewer gets 403. Deactivating a product SHALL change only its `active` flag; it does not deactivate its prices. Its effect on new subscriptions and renewals is specified by `subscriptions-billing`.

Product create and PATCH are guarded changes under the shared rule in "SQLite stays the database". Product create SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged, then re-read the caller's membership and make the checks in the shared order against that fresh read. Product PATCH SHALL first take the write lock with an update to the product's row that leaves its values unchanged, then re-read the caller's membership and the product and make the checks in the shared order against that fresh read. A PATCH writes the `product.deactivated` or `product.activated` row only when it changes `active` from the value of that fresh read. Of two concurrent PATCHes that set `active` to the same value on the same product, both get 200 showing that value, and only the one that changes `active` writes a row. If the write lock still cannot be taken when SQLite's busy timeout expires, the request SHALL be rolled back, change nothing and write no audit row: a create gets 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and a PATCH gets 409 with body `{"detail": "The product is being changed by another request. Try again."}`.

#### Scenario: Admin creates a product
- **WHEN** an admin posts `{"name": "Hosting"}`
- **THEN** the response is 201 with `name` "Hosting" and `active` true

#### Scenario: Admin deactivates a product
- **WHEN** an admin sends `PATCH /products/<id>/` with `{"active": false}`
- **THEN** the response is 200 with `active` false

#### Scenario: Member is refused
- **WHEN** a member posts `{"name": "Hosting"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no product is created

#### Scenario: Delete is not offered
- **WHEN** an admin sends `DELETE /products/<id>/`, and then a member sends the same request
- **THEN** the admin gets 405 with body `{"detail": "Method \"DELETE\" not allowed."}`, the member gets 403 with body `{"detail": "You do not have permission to perform this action."}`, and the product still exists

#### Scenario: Two product deactivations at the same time
- **WHEN** an active product on a file-based SQLite database is deactivated by two threads that a transactional test releases together, each sending `PATCH` with `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one `product.deactivated` AuditLog row exists for the product

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside product create and the product-row update inside product PATCH to raise `django.db.OperationalError("database is locked")`, and an admin posts `{"name": "Hosting"}` and sends `PATCH` with `{"active": false}` on an active product
- **THEN** the create response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}` and the PATCH response is 409 with body `{"detail": "The product is being changed by another request. Try again."}`, and neither is 500
- **AND** the product count, the existing product's `active` and the AuditLog row count match what the test read before the requests

### Requirement: Price creation and validation
`/api/orgs/<slug>/prices/` SHALL let admin and owner create prices with `product`, `currency`, `unit_amount`, `type` and, for recurring prices, `interval` and `interval_count`. `active` defaults to true. Every member can list and retrieve. Member and viewer writes SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`.
- `currency` SHALL be three letters and stored upper case. Any other value gets 400 with body `{"currency": ["Currency must be a 3-letter code."]}`.
- `unit_amount` SHALL be an integer ≥ 0 in minor units.
- `type` SHALL be `one_off` or `recurring`.
- A recurring price SHALL need `interval` (`month` or `year`) and `interval_count` ≥ 1. A one-off price SHALL have both null.
- `product` SHALL be a product of the same organization.

Price create is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged, then re-read the caller's membership and the product, and make the checks in the shared order against that fresh read. A product that no longer exists gets the related-field 400 on `product`. If the write lock still cannot be taken when SQLite's busy timeout expires, the create SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and no price is created.

#### Scenario: One-off price with lower-case currency
- **WHEN** an admin posts `{"product": <id>, "currency": "usd", "unit_amount": 1999, "type": "one_off"}`
- **THEN** the response is 201 with `currency` "USD", `unit_amount` 1999, `interval` null, `interval_count` null and `active` true

#### Scenario: Recurring price
- **WHEN** an admin posts `{"product": <id>, "currency": "EUR", "unit_amount": 500, "type": "recurring", "interval": "month", "interval_count": 1}`
- **THEN** the response is 201 with those values

#### Scenario: Bad currency
- **WHEN** an admin posts a price with `currency` "US1" or "USDX"
- **THEN** each response is 400 with body `{"currency": ["Currency must be a 3-letter code."]}`

#### Scenario: Non-integer amount
- **WHEN** an admin posts a price with `unit_amount` "10.5"
- **THEN** the response is 400 with body `{"unit_amount": ["A valid integer is required."]}`

#### Scenario: Negative amount
- **WHEN** an admin posts a price with `unit_amount` -1
- **THEN** the response is 400 with body `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}`

#### Scenario: Recurring price without interval
- **WHEN** an admin posts a recurring price with no `interval`
- **THEN** the response is 400 with body `{"interval": ["Required for recurring prices."]}`

#### Scenario: Recurring price with interval_count 0
- **WHEN** an admin posts a recurring price with `interval_count` 0
- **THEN** the response is 400 with body `{"interval_count": ["Ensure this value is greater than or equal to 1."]}`

#### Scenario: One-off price with an interval
- **WHEN** an admin posts a one-off price with `interval` "month"
- **THEN** the response is 400 with body `{"interval": ["Must be empty for one-off prices."]}`

#### Scenario: Product of another organization
- **WHEN** an admin of `acme` posts a price whose `product` is a `beta` product id
- **THEN** the response is 400 with body `{"product": ["Invalid pk \"<id>\" - object does not exist."]}` and no price is created

#### Scenario: Member is refused
- **WHEN** a member posts a valid price
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside price create to raise `django.db.OperationalError("database is locked")`, and an admin posts a valid price
- **THEN** the response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, not 500
- **AND** the price count matches what the test read before the request

### Requirement: A price can only be deactivated after creation
After creation, the only allowed change to a price SHALL be `PATCH` with `{"active": false}`. Any PATCH that changes another field, or that sets `active` to true, SHALL get 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}` and leave the price unchanged. PUT and DELETE SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `admin`), an admin or owner gets 405, and a member or viewer gets 403.

Every field other than `active` that a PATCH sends is compared with the price's stored value on the fresh read, after parsing it the way create parses it: `currency` is compared upper-cased, so `usd` equals a stored `USD`, and `unit_amount` is compared as an integer. A value equal to the stored one is not a change. Any other value, valid or not, is a change and gets the 400 above. A price PATCH never gets a field-level validation body for a field other than `active`, such as `{"unit_amount": ["Ensure this value is greater than or equal to 0."]}` or `{"currency": ["Currency must be a 3-letter code."]}`. Server-set fields are ignored as stated in "Server-set fields are read-only".

`product` is a write-once related field under "Tenant querysets are filtered by the organization". On PATCH its value is not looked up. A `product` equal to the price's current product id is not a change. Any other value, whether the id of another product of the same organization, the id of another organization's product or an id that no product has, is a change to another field and gets the 400 above. Such a request never gets the related-field `Invalid pk` body.

Price PATCH is a guarded change under the shared rule in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the price's row that leaves its values unchanged, then re-read the caller's membership and the price and make the checks in the shared order, ending with the checks above, against that fresh read. Of two concurrent `{"active": false}` PATCHes of the same active price, both get 200 with `active` false, and only the one that changes `active` writes the `price.deactivated` row. If the write lock still cannot be taken when SQLite's busy timeout expires, the PATCH SHALL be rolled back and SHALL get 409 with body `{"detail": "The price is being changed by another request. Try again."}`, leaving the price unchanged and writing no audit row.

#### Scenario: Deactivate
- **WHEN** an admin sends `PATCH /prices/<id>/` with `{"active": false}`
- **THEN** the response is 200 with `active` false

#### Scenario: Edit the amount
- **WHEN** an admin sends `PATCH` with `{"unit_amount": 2500}`
- **THEN** the response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}` and `unit_amount` is unchanged

#### Scenario: Invalid value for another field
- **WHEN** an admin sends `PATCH` on an active `USD` price with `{"unit_amount": -1}`, then with `{"currency": "US1"}`, then with `{"interval_count": 0}`
- **THEN** each response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the price's fields match what the test read before the requests

#### Scenario: Value equal after parsing is not a change
- **WHEN** an admin sends `PATCH` with `{"currency": "usd", "unit_amount": 1999, "active": false}` on an active price whose stored `currency` is `USD` and `unit_amount` is 1999
- **THEN** the response is 200 with `currency` "USD", `unit_amount` 1999 and `active` false

#### Scenario: Product sent on PATCH
- **WHEN** an admin of `acme` sends `PATCH /prices/<id>/` with `{"product": <id of another acme product>}`, then with `{"product": <id of a beta product>}`, then with `{"product": <an id that no product has>}`
- **THEN** each response is 400 with body `{"detail": "A price cannot be changed after creation; only active can be set to false."}`
- **AND** the price's `product` and `active` are unchanged

#### Scenario: Reactivate
- **WHEN** an admin sends `PATCH` with `{"active": true}` on an inactive price
- **THEN** the response is 400 with the same body and `active` stays false

#### Scenario: Delete a price
- **WHEN** an owner sends `DELETE /prices/<id>/`
- **THEN** the response is 405 with body `{"detail": "Method \"DELETE\" not allowed."}` and the price still exists

#### Scenario: Member delete is refused with 403
- **WHEN** a member sends `DELETE /prices/<id>/`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the price still exists

#### Scenario: Two deactivations at the same time
- **WHEN** an active price on a file-based SQLite database is deactivated by two threads that a transactional test releases together, each sending `PATCH` with `{"active": false}` as an admin
- **THEN** both responses are 200 with `active` false, and neither is 500
- **AND** exactly one `price.deactivated` AuditLog row exists for the price

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the price-row update inside price PATCH to raise `django.db.OperationalError("database is locked")`, and an admin sends `PATCH` with `{"active": false}` on an active price
- **THEN** the response is 409 with body `{"detail": "The price is being changed by another request. Try again."}`
- **AND** the price is still active and the AuditLog row count matches what the test counted before the request
