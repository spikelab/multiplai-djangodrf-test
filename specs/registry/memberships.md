## ADDED Requirements

### Requirement: Membership model
`Membership` SHALL link one user to one organization with a role of `owner`, `admin`, `member` or `viewer`, and SHALL be unique per user and organization (R17 changes).

#### Scenario: Duplicate membership is refused at the database
- **WHEN** a test creates a second `Membership` for the same user and organization
- **THEN** an `IntegrityError` is raised

### Requirement: Every member lists memberships
`GET /api/orgs/<slug>/memberships/` SHALL list every membership of the organization to any member, each with `id`, `username` and `role` (Q8).

#### Scenario: Viewer lists memberships
- **WHEN** a viewer of an organization with one owner, one admin and one viewer sends the list request
- **THEN** the response is 200 with `count` 3, and each result has `id`, `username` and `role`

### Requirement: Add a member by existing username
`POST /api/orgs/<slug>/memberships/` with `{"username", "role"}` SHALL create the membership at once, with no invite step (Q9). The minimum role is admin. The user is named by `username`, not by id, so a username that matches no user gets `{"username": ["No user with this username."]}` and never the shared `Invalid pk` body. When the named user already has a membership in the organization, that membership is the create's target: the admin-scope check looks at its current role and the role requested before the already-a-member check runs. An admin who posts the username of an existing `admin` or `owner`, with any role, therefore gets 403, and an admin who posts the username of an existing `member` or `viewer` with role `member` or `viewer` gets 400 with the already-a-member body. The order in which create's checks run, when a request fails more than one, is given in "The organization keeps at least one owner".

#### Scenario: Admin adds a member
- **WHEN** an admin posts `{"username": "<existing user>", "role": "member"}`
- **THEN** the response is 201 with that `username` and `role` "member"

#### Scenario: New membership takes effect at once
- **WHEN** the added user then sends `GET /api/orgs/<slug>/` with their token
- **THEN** the response is 200

#### Scenario: Unknown username
- **WHEN** an admin posts `{"username": "nobody", "role": "member"}` and no such user exists
- **THEN** the response is 400 with body `{"username": ["No user with this username."]}` and no membership is created

#### Scenario: User already a member
- **WHEN** an admin posts the username of a user who is already a member
- **THEN** the response is 400 with body `{"username": ["This user is already a member of this organization."]}` and the existing role is unchanged

#### Scenario: Invalid role
- **WHEN** an admin posts `{"username": "<existing user>", "role": "boss"}`
- **THEN** the response is 400 with body `{"role": ["\"boss\" is not a valid choice."]}`

#### Scenario: Member cannot add
- **WHEN** a member posts `{"username": "<existing user>", "role": "viewer"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`

#### Scenario: Unknown username with a role the admin may not grant
- **WHEN** an admin posts `{"username": "nobody", "role": "admin"}` and no such user exists
- **THEN** the response is 400 with body `{"username": ["No user with this username."]}` and no membership is created

#### Scenario: Existing member's username with a role the admin may not grant
- **WHEN** an admin posts `{"username": "<username of an existing member>", "role": "admin"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the existing membership's role is unchanged and the AuditLog row count matches what the test counted before the request

#### Scenario: Existing admin's or owner's username with a role the admin may grant
- **WHEN** an admin posts `{"username": "<username of another existing admin>", "role": "member"}`, and then `{"username": "<username of an existing owner>", "role": "viewer"}`
- **THEN** each response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** both existing memberships keep their roles and the AuditLog row count matches what the test counted before the requests

#### Scenario: Owner posts an existing admin's username
- **WHEN** an owner posts `{"username": "<username of an existing admin>", "role": "member"}`
- **THEN** the response is 400 with body `{"username": ["This user is already a member of this organization."]}`
- **AND** the existing membership's role is still `admin` and the AuditLog row count matches what the test counted before the request

#### Scenario: User deleted before the create's transaction
- **WHEN** an admin posts `{"username": "<existing user>", "role": "member"}`, and a hook the test installs in the membership service deletes that user after the request's first validation and before its transaction starts
- **THEN** the response is 400 with body `{"username": ["No user with this username."]}`
- **AND** no membership is created and the AuditLog row count matches what the test counted before the request

### Requirement: Admins manage only members and viewers
An admin SHALL be able to add, remove and change the role of memberships whose current and new roles are `member` or `viewer` only. Any admin request that creates, changes or removes an `admin` or `owner` membership other than their own removal SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. An admin SHALL NOT change their own role. This check looks at the target's current role and the role requested, whether or not the role would change: an admin's PATCH of their own or another admin's or owner's membership gets 403 even when the role sent equals the current role, or no role is sent.

#### Scenario: Admin changes a viewer to member
- **WHEN** an admin sends `PATCH /memberships/<id>/` with `{"role": "member"}` for a viewer
- **THEN** the response is 200 with `role` "member"

#### Scenario: Admin removes a viewer
- **WHEN** an admin sends `DELETE /memberships/<id>/` for a viewer
- **THEN** the response is 204 and the membership no longer appears in the list

#### Scenario: Admin cannot add an admin
- **WHEN** an admin posts `{"username": "<existing user>", "role": "admin"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and no membership is created

#### Scenario: Admin cannot promote a member to admin
- **WHEN** an admin sends `PATCH` with `{"role": "admin"}` for a member
- **THEN** the response is 403 with the same body, and the member's role is unchanged

#### Scenario: Admin cannot change another admin
- **WHEN** an admin sends `PATCH` with `{"role": "member"}` or `DELETE` for another admin's membership
- **THEN** the response is 403 with the same body, and the membership list is unchanged

#### Scenario: Admin cannot raise their own role
- **WHEN** an admin sends `PATCH` with `{"role": "owner"}` for their own membership
- **THEN** the response is 403 with the same body, and their role is still `admin`

#### Scenario: Admin's unchanged-role PATCH of their own membership
- **WHEN** an admin sends `PATCH` with `{"role": "admin"}` for their own membership
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** their role is still `admin` and the AuditLog row count is unchanged

### Requirement: Owners manage every role
An owner SHALL be able to add, remove and change the role of memberships of any role, including admins and owners, subject to the last-owner rule.

#### Scenario: Owner adds an admin
- **WHEN** an owner posts `{"username": "<existing user>", "role": "admin"}`
- **THEN** the response is 201 with `role` "admin"

#### Scenario: Owner promotes an admin to owner
- **WHEN** an owner sends `PATCH` with `{"role": "owner"}` for an admin
- **THEN** the response is 200 and the list shows two owners

#### Scenario: Owner demotes themselves when another owner exists
- **WHEN** an organization has two owners and one sends `PATCH` with `{"role": "admin"}` for their own membership
- **THEN** the response is 200 and their role is `admin`

### Requirement: Anyone may leave the organization
Membership DELETE SHALL have minimum role `viewer`, so any member of any role SHALL be able to delete their own membership, subject to the last-owner rule. A member or viewer who deletes anyone else's membership SHALL get 403 with body `{"detail": "You do not have permission to perform this action."}`. Membership PATCH SHALL have minimum role `admin`, so members and viewers SHALL get 403 with the same body on any role change, including a change to their own membership, and the role SHALL stay unchanged.

#### Scenario: Viewer leaves
- **WHEN** a viewer sends `DELETE /memberships/<own id>/`
- **THEN** the response is 204, and their next `GET /api/orgs/<slug>/` returns 404 with body `{"detail": "Not found."}`

#### Scenario: Member cannot remove someone else
- **WHEN** a member sends `DELETE` for a viewer's membership
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}` and the viewer is still listed

#### Scenario: Viewer cannot raise their own role
- **WHEN** a viewer sends `PATCH /memberships/<own id>/` with `{"role": "owner"}`
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** their role is still `viewer` and the AuditLog row count is unchanged

### Requirement: The organization keeps at least one owner
Through the API, a delete or role change that would lower the organization's owner count from one to zero, by deleting or demoting its only owner, SHALL be refused with 400 and body `{"detail": "The organization must keep at least one owner."}`. A change that does not lower the owner count is never refused by this rule, including in an organization that already has no owner, such as one created in Django admin with only an admin membership.

Every membership create, PATCH and DELETE SHALL follow the shared rule for guarded changes in "SQLite stays the database". Its transaction SHALL first take SQLite's write lock with an update to the organization's row that leaves its values unchanged. Only then SHALL it re-read the caller's membership, the target membership, for create the user named by `username`, and the owner count. For create, the target membership is the named user's existing membership in the organization, if the user has one; a create for a user with no membership has no target. Every check of this capability SHALL be made against that fresh read, not against a role or membership read earlier in the request. Field validation that reads no stored state, such as a missing field or an invalid `role` choice, runs after the request's first role check and before the transaction. The checks run in this order, and the first that fails decides the response:
1. The caller no longer has a membership: 404 with body `{"detail": "Not found."}`.
2. The caller's current role no longer meets the action's minimum role: 403 with body `{"detail": "You do not have permission to perform this action."}`.
3. For PATCH and DELETE, the target membership no longer exists: 404 with body `{"detail": "Not found."}`. For create, the `username` matches no user on the fresh read, including a user deleted after the request's first validation: 400 with body `{"username": ["No user with this username."]}`, which replaces the shared `Invalid pk` body.
4. The target's current role, or the role requested, puts the change outside what the caller's current role may do under "Admins manage only members and viewers" and "Anyone may leave the organization": 403 with the body in item 2. For PATCH, the role requested is the role sent, or the target's current role when none is sent. For create, the role requested is the role sent, and the target's current role is checked only when the named user already has a membership, so an admin's create naming an existing `admin` or `owner` gets 403 whatever role is sent.
5. For create, the user is already a member: 400 with body `{"username": ["This user is already a member of this organization."]}`.
6. For PATCH, the role requested equals the target's current role: 200 showing the membership. Nothing is changed, no audit row is written, and the next check does not run.
7. The change would lower the owner count from one to zero: 400 with the last-owner body above.

A concurrent membership change therefore waits until the first one commits and then is checked against the committed state. When two owners reduce the owner count at once, the losing request gets the response of the first check above that fails on the fresh read, and only that response:
- When two owners each demote themselves, or each delete their own membership, the loser is still a member and still an owner, so the loser gets 400 with the last-owner body.
- When two owners remove each other, the first change has deleted the loser's own membership. The loser is then a non-member of the organization and gets 404 with body `{"detail": "Not found."}` under item 1, not 400 with the last-owner body. This follows the rule that a request for an organization the caller does not belong to gets 404 (see tenant-access), which comes before any role or owner-count check.
- When two owners demote each other, the first change has made the loser an `admin`, and an admin may not change an owner's membership, so the loser gets 403 with the body in item 2 under item 4.

A refused request SHALL NOT get a 500 or a database-locked error, and it SHALL write no change and no audit row. After both requests the organization SHALL still have at least one owner.

If the write lock still cannot be taken when SQLite's busy timeout expires, the membership create, PATCH or DELETE SHALL be rolled back and SHALL get 409 with body `{"detail": "The organization is being changed by another request. Try again."}`. It changes no membership and writes no audit row.

This rule binds API requests. Django admin is an unscoped operator tool (Q11) and is not held to it. An organization created in admin has no owner until the operator adds an owner membership there (see operator-admin). Only Django admin can give an owner to an organization that has none. An organization with no membership is reachable by no API user.

#### Scenario: Last owner leaves
- **WHEN** the only owner sends `DELETE /memberships/<own id>/`
- **THEN** the response is 400 with body `{"detail": "The organization must keep at least one owner."}` and the list still shows them as `owner`

#### Scenario: Last owner demotes themselves
- **WHEN** the only owner sends `PATCH` with `{"role": "admin"}` for their own membership
- **THEN** the response is 400 with the same body and their role is still `owner`

#### Scenario: Owner removes the other owner
- **WHEN** an organization has two owners and one deletes the other's membership
- **THEN** the response is 204 and the list shows one owner

#### Scenario: Organization with no owner allows changes that keep the owner count
- **WHEN** an organization is created in Django admin with one `admin` membership for user A and no owner, and A adds an existing user as `viewer`, then removes that viewer, then deletes their own membership
- **THEN** the responses are 201, 204 and 204, and none is 400
- **AND** the organization then has no membership

#### Scenario: Two owners demote themselves at the same time
- **WHEN** an organization on a file-based SQLite database has exactly two owners, and a transactional test releases two threads together, each sending `PATCH` with `{"role": "admin"}` for its own owner's membership
- **THEN** one response is 200 and the other is 400 with body `{"detail": "The organization must keep at least one owner."}`, and neither is 500
- **AND** the list shows exactly one owner, and exactly one new `membership.updated` AuditLog row exists

#### Scenario: Two owners remove each other at the same time
- **WHEN** an organization on a file-based SQLite database has exactly two owners, and a transactional test releases two threads together, each sending `DELETE` for the other owner's membership
- **THEN** one response is 204 and the other is 404 with body `{"detail": "Not found."}`, and neither is 400 or 500
- **AND** the list shows exactly one owner, and exactly one new `membership.deleted` AuditLog row exists

#### Scenario: Two owners demote each other at the same time
- **WHEN** an organization on a file-based SQLite database has exactly two owners, and a transactional test releases two threads together, each sending `PATCH` with `{"role": "admin"}` for the other owner's membership
- **THEN** one response is 200 and the other is 403 with body `{"detail": "You do not have permission to perform this action."}`, and neither is 500
- **AND** the list shows exactly one owner, and exactly one new `membership.updated` AuditLog row exists

#### Scenario: Two identical role changes at the same time
- **WHEN** a viewer's membership on a file-based SQLite database is PATCHed by two threads that a transactional test releases together, each sending `{"role": "member"}` as an owner
- **THEN** both responses are 200 with `role` "member", and neither is 500
- **AND** exactly one new `membership.updated` AuditLog row exists, with from_state `viewer` and to_state `member`

#### Scenario: Caller's role is re-checked on the fresh read
- **WHEN** an owner sends `PATCH` with `{"role": "admin"}` for a member, and a hook the test installs in the membership service changes that owner's membership to `viewer` after the request's first role check and before its transaction starts
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the member's role is still `member`, and the AuditLog row count matches what the test counted before the request

#### Scenario: Target removed before the change is made
- **WHEN** an admin sends `PATCH` with `{"role": "member"}` for a viewer, and a hook the test installs in the membership service deletes that viewer's membership after the request's lookup and before its transaction starts
- **THEN** the response is 404 with body `{"detail": "Not found."}`
- **AND** no Membership row exists for that viewer, and the AuditLog row count matches what the test counted before the hook ran

#### Scenario: Target's role changed before the change is made
- **WHEN** an admin sends `DELETE` for a member, and a hook the test installs in the membership service changes that member's role to `admin` after the request's lookup and before its transaction starts
- **THEN** the response is 403 with body `{"detail": "You do not have permission to perform this action."}`
- **AND** the membership still exists with role `admin`

#### Scenario: Write lock not taken in time
- **WHEN** a test patches the organization-row update inside the membership service to raise `django.db.OperationalError("database is locked")`, and an owner sends a membership `POST` for an existing non-member, a `PATCH` with `{"role": "viewer"}` for a member, and a `DELETE` for that member
- **THEN** each response is 409 with body `{"detail": "The organization is being changed by another request. Try again."}`, and none is 500
- **AND** the membership list and the AuditLog row count match what the test read before the requests

#### Scenario: Organization without an owner
- **WHEN** an organization is created in Django admin with no membership, and any authenticated user sends `GET /api/orgs/<its slug>/`
- **THEN** the response is 404 with body `{"detail": "Not found."}`

### Requirement: Username is fixed on an existing membership
`PATCH` on a membership SHALL change only `role`. A `username` value in the body SHALL be ignored. `PUT` on a membership SHALL not be offered: under the tenant-access rule for methods not offered (write minimum `viewer`, the minimum of membership DELETE), every member of the organization gets 405.

#### Scenario: Username in PATCH is ignored
- **WHEN** an owner sends `PATCH` with `{"username": "someone-else", "role": "viewer"}` for a member
- **THEN** the response is 200, `role` is "viewer" and `username` is the original user's

#### Scenario: PUT on a membership is not offered
- **WHEN** an owner sends `PUT /memberships/<id>/` with `{"username": "<username>", "role": "viewer"}` for a member
- **THEN** the response is 405 with body `{"detail": "Method \"PUT\" not allowed."}` and the member's role is still `member`

### Requirement: Membership changes write audit rows
Creating, updating and deleting a membership SHALL each write exactly one audit row through `record_event`, in the same transaction as the change. The actions are `membership.created` (from_state null, to_state the role), `membership.updated` (from_state the old role, to_state the new role) and `membership.deleted` (from_state the role, to_state null). For `membership.deleted`, the row's `object_id` and `data` follow the delete rule of "record_event helper": they are the deleted membership's id and its read output as it was just before the delete. A PATCH is an update only when it changes the role from the value of the fresh read; a PATCH whose role, or absence of a role, leaves the role as it is gets 200 and writes no row. Refused requests SHALL write no row. Membership changes made in Django admin write the same rows, as stated in operator-admin.

#### Scenario: Add writes one row
- **WHEN** an admin adds a member
- **THEN** exactly one new `AuditLog` row exists with action `membership.created`, actor the admin, object_type `membership`, object_id the new id, from_state null and to_state `member`

#### Scenario: Role change writes one row
- **WHEN** an owner changes a viewer to member
- **THEN** exactly one new row exists with action `membership.updated`, from_state `viewer` and to_state `member`

#### Scenario: Removal writes one row
- **WHEN** an admin removes a viewer
- **THEN** exactly one new row exists with action `membership.deleted`, object_type `membership`, object_id the removed membership's id, from_state `viewer` and to_state null

#### Scenario: PATCH that leaves the role unchanged writes no row
- **WHEN** an owner sends `PATCH` with `{"role": "viewer"}` for a viewer, and then `PATCH` with only `{"username": "someone-else"}` for the same viewer
- **THEN** each response is 200 with `role` "viewer" and the original `username`
- **AND** the AuditLog row count matches what the test counted before the requests

#### Scenario: Audit failure rolls back the change
- **WHEN** a test patches `record_event` to raise an exception and an admin adds a member
- **THEN** no new Membership row and no new AuditLog row exist afterwards

#### Scenario: Refused change writes nothing
- **WHEN** the last owner's demotion is refused with 400
- **THEN** the AuditLog row count is unchanged
