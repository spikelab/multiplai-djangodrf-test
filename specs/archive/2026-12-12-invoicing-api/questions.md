# Questions before the proposal

pm-spec asks these before it writes the proposal: one per `open` row of
`today-inventory.md`, and one per answer the interview assumed. Write each
answer after `Answer:`, push, and run `resume invoicing-api`. A question **expensive
to undo** must be answered first; a **cheap** one left blank goes ahead on
its default. Each answer is applied to every row of the inventory, so an
answer may raise new questions before the proposal is written.

## Answered and applied

### Q4 · R16 · expensive to undo

Which organization settings exist (e.g. name, payment terms for due_at, default currency or tax), who may read them, and may anyone change the slug?

- About: R16 `GET/PATCH /api/orgs/<slug>/ organization settings (does not exist today)` at `config/urls.py:6` (now `changes`)
- Default: changes: 
- Expensive to undo: payment_terms_days feeds due_at on every finalized invoice, so changing the rule later changes invoices already issued or forces a migration.
- Answer: default. changes: Per I3: name and payment_terms_days (int ≥ 0, default 30) at GET/PATCH /api/orgs/<slug>/; any member reads, only owner patches; slug is read-only. (Spike, 2026-12-11)

<!-- pm-spec Q4 key=R16 digest=6b3944f2c60c status=applied -->

### Q5 · R17 · expensive to undo

How is a membership created (existing username, email, pending invite), who may list memberships, and may admins or owners remove or demote themselves?

- About: R17 `/api/orgs/<slug>/memberships/ (does not exist today)` at `config/urls.py:6` (now `changes`)
- Default: changes: 
- Expensive to undo: check 2: R1, R11 all reach it; Adding a pending-invite step later needs a new model, states and audit/webhook event types.
- Answer: default. changes: Per I2 and I1: POST with an existing username and role, effective at once; any member (including viewers) lists memberships; admins manage members/viewers, owners manage all; self-leave and owner self-demote allowed unless it leaves no owner (400); admins cannot raise their own role. (Spike, 2026-12-11)

<!-- pm-spec Q5 key=R17 digest=b551a5325459 status=applied -->

### Q8 · I1 · expensive to undo

The role table says a viewer can 'read everything in the organization', but the audit log is limited to admins and owners. Which other resources should be hidden from members and viewers? For example: webhook endpoints, webhook delivery payloads and errors, the membership list, and the organization's settings. The interview assumed: Only admins and owners can see webhook endpoints and webhook deliveries, including their payloads and last_error. A delivery payload repeats the data of an audited event, so letting viewers read it would undo the audit-log restriction. Webhooks are also admin-managed configuration. Every member, including viewers, can read the membership list (user, role) and the organization's settings. Nobody can read an endpoint's signing secret after the create response. Everything else follows 'viewer reads everything'.

- About: the interview's assumption I1 (rows R18, R17, R16)
- Default: Only admins and owners can see webhook endpoints and webhook deliveries, including their payloads and last_error. A delivery payload repeats the data of an audited event, so letting viewers read it would undo the audit-log restriction. Webhooks are also admin-managed configuration. Every member, including viewers, can read the membership list (user, role) and the organization's settings. Nobody can read an endpoint's signing secret after the create response. Everything else follows 'viewer reads everything'.
- Expensive to undo: R17: check 2: R1, R11 all reach it; R17: Adding a pending-invite step later needs a new model, states and audit/webhook event types.; R16: payment_terms_days feeds due_at on every finalized invoice, so changing the rule later changes invoices already issued or forces a migration.
- Answer: default. Only admins and owners can see webhook endpoints and webhook deliveries, including their payloads and last_error. A delivery payload repeats the data of an audited event, so letting viewers read it would undo the audit-log restriction. Webhooks are also admin-managed configuration. Every member, including viewers, can read the membership list (user, role) and the organization's settings. Nobody can read an endpoint's signing secret after the create response. Everything else follows 'viewer reads everything'. (Spike, 2026-12-11)

<!-- pm-spec Q8 key=I1 digest=1213d22ba5ea status=applied -->

### Q9 · I2 · expensive to undo

Users join organizations through invites, but there is no endpoint for signing up or creating users. How does a membership get created? Does an admin add an existing user by username or email, is there a pending-invite step, or are users made only through Django admin? Can an admin remove or demote themselves? The interview assumed: User accounts are created only through Django admin or createsuperuser. There is no signup endpoint. A membership is created by POST /api/orgs/<slug>/memberships/ with an existing user's username and a role. It takes effect at once, with no pending-invite step, since the app sends no email. Admins can add, remove or change the role of members and viewers only. Owners can also do this for admins and owners. Anyone can remove their own membership (leave the organization), and an owner can demote themselves. Both are refused with 400 if that would leave the organization with no owner. An admin cannot raise their own role.

- About: the interview's assumption I2 (rows R17, R12, R21)
- Default: User accounts are created only through Django admin or createsuperuser. There is no signup endpoint. A membership is created by POST /api/orgs/<slug>/memberships/ with an existing user's username and a role. It takes effect at once, with no pending-invite step, since the app sends no email. Admins can add, remove or change the role of members and viewers only. Owners can also do this for admins and owners. Anyone can remove their own membership (leave the organization), and an owner can demote themselves. Both are refused with 400 if that would leave the organization with no owner. An admin cannot raise their own role.
- Expensive to undo: R17: check 2: R1, R11 all reach it; R17: Adding a pending-invite step later needs a new model, states and audit/webhook event types.; R21: check 2: R12, R15, R17 all reach it; Adding a pending-invite step later needs a new model, new states and new audit and webhook event types.
- Answer: default. User accounts are created only through Django admin or createsuperuser. There is no signup endpoint. A membership is created by POST /api/orgs/<slug>/memberships/ with an existing user's username and a role. It takes effect at once, with no pending-invite step, since the app sends no email. Admins can add, remove or change the role of members and viewers only. Owners can also do this for admins and owners. Anyone can remove their own membership (leave the organization), and an owner can demote themselves. Both are refused with 400 if that would leave the organization with no owner. An admin cannot raise their own role. (Spike, 2026-12-11)

<!-- pm-spec Q9 key=I2 digest=44c448fc0be1 status=applied -->

### Q10 · I3 · expensive to undo

The plan says only the owner can change 'the organization's settings' but never lists any. Which settings does an organization have, if any? For example: default payment terms for due_at, default tax rate, default currency, or a rename or slug change. What should the settings endpoint look like? The interview assumed: Keep it small. An Organization has two editable settings: `name` and `payment_terms_days` (an integer ≥ 0, default 30, used to set due_at). Both are exposed at GET/PATCH /api/orgs/<slug>/. Any member can GET it; only an owner can PATCH it. The slug cannot be changed through the API because it is the tenant URL key. There is no default currency or default tax rate.

- About: the interview's assumption I3 (rows R16)
- Default: Keep it small. An Organization has two editable settings: `name` and `payment_terms_days` (an integer ≥ 0, default 30, used to set due_at). Both are exposed at GET/PATCH /api/orgs/<slug>/. Any member can GET it; only an owner can PATCH it. The slug cannot be changed through the API because it is the tenant URL key. There is no default currency or default tax rate.
- Expensive to undo: R16: payment_terms_days feeds due_at on every finalized invoice, so changing the rule later changes invoices already issued or forces a migration.; payment_terms_days decides due_at on every finalized invoice, so changing the rule later means a migration or invoices that disagree with each other.
- Answer: default. Keep it small. An Organization has two editable settings: `name` and `payment_terms_days` (an integer ≥ 0, default 30, used to set due_at). Both are exposed at GET/PATCH /api/orgs/<slug>/. Any member can GET it; only an owner can PATCH it. The slug cannot be changed through the API because it is the tenant URL key. There is no default currency or default tax rate. (Spike, 2026-12-11)

<!-- pm-spec Q10 key=I3 digest=f5b034be4a30 status=applied -->

## Taken on their default

### Q1 · R6 · cheap to undo

Should the API keep accepting HTTP Basic username/password on every request, or accept only tokens (password used only at POST /api/auth/token/)?

- About: R6 `DEFAULT_AUTHENTICATION_CLASSES (unset, so DRF default BasicAuthentication)` at `config/settings.py:87` (now `changes`)
- Default: changes: Set DEFAULT_AUTHENTICATION_CLASSES to TokenAuthentication only; Basic auth is turned off for the API.
- Cheap to undo: it goes ahead on its default if left blank.
- Answer:

<!-- pm-spec Q1 key=R6 digest=dcc416bf7b41 status=default -->

### Q2 · R7 · cheap to undo

Does 'no HTML views beyond Django admin' mean the DRF browsable API must be turned off, leaving the API JSON-only?

- About: R7 `DEFAULT_RENDERER_CLASSES (unset, so DRF default JSON + BrowsableAPIRenderer)` at `config/settings.py:87` (now `changes`)
- Default: changes: Set renderers to JSONRenderer only, so the API serves no HTML.
- Cheap to undo: it goes ahead on its default if left blank.
- Answer:

<!-- pm-spec Q2 key=R7 digest=215f77b72d7d status=default -->

### Q7 · R25 · cheap to undo

Should CI also run `migrate` on an empty SQLite file and `makemigrations --check --dry-run`, given that each PR must pass both before it merges?

- About: R25 `CI test job steps (ruff, check, pytest)` at `.github/workflows/ci.yml:19` (now `unchanged`)
- Default: unchanged: Leave CI as is; cover migrate and makemigrations --check with a pytest test, so CI enforces them through `pytest -q`.
- Cheap to undo: it goes ahead on its default if left blank.
- Answer:

<!-- pm-spec Q7 key=R25 digest=5dd0137050c0 status=default -->

### Q11 · R12 · cheap to undo

Django admin will register every model across all organizations and is not limited to one organization; which accounts may use it (superusers only, or staff too), and is unscoped access across organizations acceptable there?

- About: R12 `/admin/ (Django admin site)` at `config/urls.py:7` (now `changes`)
- Default: changes: Register every model; admin stays a superuser/staff tool that sees all organizations, with no tenant scoping, and is where user accounts are created (Q9); only the platform operator gets is_staff.
- Cheap to undo: it goes ahead on its default if left blank.
- Answer:

<!-- pm-spec Q11 key=R12 digest=3b2729637903 status=default -->

### Q12 · R18 · cheap to undo

The answers to Q4, Q5, Q8, Q9, Q10 make R18 `changes` (was `open`): Q8: "Only admins and owners can see webhook endpoints and webhook deliveries, including their payloads and last_error. ... Nobody can read an endpoint's signing secret after the create response." Plan role table, admin: "webhook endpoints"; plan item 7: "An admin can redeliver a failed delivery" Is that right?

- About: R18 `/api/orgs/<slug>/webhook-endpoints/ and /webhook-deliveries/ (does not exist today)` at `config/urls.py:6` (now `changes`)
- Default: changes: Q8: "Only admins and owners can see webhook endpoints and webhook deliveries, including their payloads and last_error. ... Nobody can read an endpoint's signing secret after the create response." Plan role table, admin: "webhook endpoints"; plan item 7: "An admin can redeliver a failed delivery"
- Cheap to undo: it goes ahead on its default if left blank.
- Answer:

<!-- pm-spec Q12 key=R18 digest=1a1b1a464d34 status=default -->
