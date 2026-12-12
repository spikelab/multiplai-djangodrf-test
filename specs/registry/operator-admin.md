## ADDED Requirements

### Requirement: Every model of this component is registered in Django admin, unscoped
Django admin SHALL register `Organization`, `Membership`, `Customer`, `Product`, `Price` and `AuditLog`, alongside the existing User and Group (R12 changes, default of Q11). Admin SHALL show rows of every organization with no tenant scoping and SHALL stay limited to staff and superusers. Later components register their models under this rule.

Deletes in admin are bound by the foreign keys' `on_delete` rules:
- Every foreign key, in this and later components, that points at `Organization`, `Customer`, `Product` or `Price` SHALL use `on_delete=PROTECT`.
- The foreign keys from `Membership` and `AuditLog` to `User` SHALL use `on_delete=PROTECT`.

Deleting an organization, customer, product, price or user is therefore refused, in admin and in code, while any of those records references it. An operator who wants to stop a user signing in sets `is_active` to false instead. Memberships and audit rows are never deleted, cleared or reassigned by deleting a user or an organization. `AuditLog` SHALL be read-only in admin: staff can view its changelist and rows but cannot add, change or delete them.

Staff can add and change rows of the other five models of this component in admin, within these limits:
- On the change pages of `Membership`, `Customer`, `Product` and `Price`, `organization` SHALL be read-only, so a row never moves to another organization after it is added. On the `Membership` change page, and in existing rows of the `Organization` membership inline, `user` SHALL also be read-only, so only `role` can be changed.
- A price SHALL be immutable in admin as it is through the API (see "A price can only be deactivated after creation"). On the `Price` change page every field except `active` SHALL be read-only, and values posted for them are not applied. A save that sets `active` from false to true SHALL be refused with a form error and change nothing. Staff SHALL NOT delete a price in admin, whether or not any record references it: the `Price` admin offers no delete, and a posted delete confirmation gets 403 and changes nothing.
- The `Price` add page SHALL apply the field rules of "Price creation and validation" to `currency`, `unit_amount`, `type`, `interval` and `interval_count`, and SHALL refuse a `product` whose organization differs from the price's organization. Each refusal is a form error with the message the API gives for that field, and no price is saved.

Other admin edits are held to the database constraints and the `on_delete` rules, not to this component's API rules; for example, the last-owner rule does not apply. Membership adds, role changes and deletes made in admin, including through the `Organization` inline, SHALL each write one audit row through `record_event` in the same transaction as the change, with the staff user as actor and the action, states, `object_id` and `data` given in "Membership changes write audit rows". An admin save that leaves a membership's role unchanged writes no row. Other admin edits of this component write no audit row. Each later component states, for each of its own models, whether Django admin may add, change or delete it, and whether admin edits are held to that component's rules.

The `Organization` add and change pages SHALL offer an inline for memberships. The operator adds an organization's first owner through it, or through the `Membership` add page.

#### Scenario: Superuser sees every changelist
- **WHEN** a superuser with a session login sends `GET` to the admin changelist of each of the six models
- **THEN** each response is 200

#### Scenario: Admin is not tenant-scoped
- **WHEN** customers exist in `acme` and `beta` and a superuser opens the Customer changelist
- **THEN** the page lists customers of both organizations

#### Scenario: Non-staff user is kept out
- **WHEN** a user with `is_staff=False` logs in at `/admin/login/`
- **THEN** login is refused and `GET /admin/` redirects to `/admin/login/`

#### Scenario: Organization created in admin
- **WHEN** a superuser posts the Organization add form with name "Acme" and slug "acme"
- **THEN** an Organization with slug "acme" and `payment_terms_days` 30 exists

#### Scenario: First owner added in admin
- **WHEN** a superuser posts the Organization add form with name "Acme", slug "acme" and one membership inline row for user U with role `owner`, and U then sends `GET /api/orgs/acme/` and `PATCH /api/orgs/acme/` with `{"payment_terms_days": 14}` with their token
- **THEN** both responses are 200, and the membership list shows U as `owner`

#### Scenario: Membership changes in admin are audited
- **WHEN** a superuser posts the Organization add form for "acme" with one membership inline row for user U with role `owner`, then adds a membership for user V with role `viewer` on the Membership add page, changes V's role to `member` on its change page, saves V's change page again with role `member`, and deletes V's membership in admin
- **THEN** exactly one `membership.created` row exists for U's membership and one for V's, each with the superuser as actor, from_state null and to_state the role
- **AND** exactly one `membership.updated` row exists for V's membership, with from_state `viewer` and to_state `member`, and the second save wrote no row
- **AND** exactly one `membership.deleted` row exists with object_id V's former membership id, from_state `member` and to_state null

#### Scenario: Price is immutable in admin
- **WHEN** a superuser posts the change form of an active `acme` price with a different `unit_amount`, `currency`, `type`, `interval`, `interval_count`, `product` and `organization`, then posts it with `active` false, and then posts it with `active` true
- **THEN** after the first post a fresh read shows every field as the test read it before the request
- **AND** after the second post the price is inactive with its other fields unchanged
- **AND** the third post shows a form error and the price stays inactive

#### Scenario: Price cannot be deleted in admin
- **WHEN** a superuser posts the admin delete confirmation for an `acme` price that no record references
- **THEN** the response is 403
- **AND** the price still exists and a fresh read shows every field as the test read it before the request

#### Scenario: Price added in admin follows the creation rules
- **WHEN** a superuser posts the Price add form for a recurring `acme` price with no `interval`, and then for an `acme` price whose `product` is a `beta` product
- **THEN** each response shows a form error, and the price count matches what the test read before the requests

#### Scenario: Organization is fixed on admin change pages
- **WHEN** a superuser posts the change forms of an `acme` customer, an `acme` product and an `acme` membership with `organization` set to `beta`, and the membership's form also with a different `user`
- **THEN** a fresh read shows the customer, the product and the membership still in `acme`, and the membership still names its original user

#### Scenario: Referenced records cannot be deleted
- **WHEN** a test calls `delete()` on a product that has a price, on an organization that has a customer, on a user who has a membership, and on a user with no membership who is the actor of an audit row
- **THEN** each call raises `django.db.models.ProtectedError`
- **AND** each of those rows, and the price, customer, membership and audit row that reference them, still exist

#### Scenario: Admin delete of a referenced organization is refused
- **WHEN** a superuser posts the admin delete confirmation for organization `acme`, which has customers and memberships
- **THEN** `acme`, its customers and its memberships still exist

#### Scenario: Audit log is read-only in admin
- **WHEN** a superuser sends `GET` to the AuditLog add page, and posts the admin delete confirmation for one audit row
- **THEN** both responses are 403, and the AuditLog rows match what the test read before the requests
- **AND** the change page of that audit row returns 200
