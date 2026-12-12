# Plan: Tenancy, token auth, customers, catalogue and audit log

> File: tenancy-core.md · Date: 2026-12-11

**Objective** — Deliver the tenant foundation that every later component builds on: organizations, memberships and roles, a token-only JSON API, customers, products and prices, and the audit log with its write helper and read endpoint.

## Context

- `main` holds only the bootstrap (PR #1, merge `5a430c1`):
  - Django 5.2.20, DRF 3.18.3, django-filter 26.2 and SQLite.
  - `GET /api/health/` and smoke tests.
  - CI that runs `ruff`, `manage.py check` and `pytest`.
- This is component A of four. It covers plan items 1, 2 and 6, plus its share of items 8–10.
- `invoices-payments`, `subscriptions-billing` and `webhooks-store` depend on this component. They cite the rules it owns rather than restating them.
- Rows owned here: R1–R9, R11–R17, R19–R21 and R23–R28.

## Outcome

**Settings and routing**

- R1: `INSTALLED_APPS` gains `rest_framework.authtoken`, `tenancy`, `customers`, `catalog` and `audit`. Later components add their own apps to this list under this rule.
- R2: `REST_FRAMEWORK` gains page-number pagination at 50 per page.
- R5 and R6 (default of Q1): `DEFAULT_AUTHENTICATION_CLASSES` is `TokenAuthentication` only. Session and Basic auth no longer authenticate API requests.
- R7 (default of Q2): `DEFAULT_RENDERER_CLASSES` is `JSONRenderer` only. The browsable API is gone.
- Unchanged:
  - R3: `IsAuthenticated` stays the default permission.
  - R4: `DjangoFilterBackend` stays the default filter backend.
  - R8: `MIDDLEWARE` is unchanged; admin still needs sessions and CSRF.
  - R9: SQLite stays the database.
- R11: `config/urls.py` gains `POST /api/auth/token/` and a tenant router under `/api/orgs/<org_slug>/`. Later components register their viewsets on this router.
- R13 and R14: `GET /api/health/` is unchanged and still anonymous, so R24 keeps passing.
- R15: `POST /api/auth/token/` takes a username and password and returns that user's token. Bad credentials get 400.

**Tenancy and access** (a shared rule for every tenant endpoint)

- Models:
  - `Organization`: name, slug (unique), `payment_terms_days` (integer ≥ 0, default 30), created_at.
  - `Membership`: user, organization, role; unique per user and organization.
  - Roles rank owner > admin > member > viewer.
- R20, the shared rule for all tenant viewsets in every component:
  - One base viewset or mixin resolves the organization and the membership once per request from `<org_slug>`.
  - Every tenant queryset is filtered by that organization.
  - A non-member, or a request for an unknown slug, gets 404, never 403.
  - Role permissions implement the role table:
    - viewer reads everything, except the audit log (here) and webhooks (`webhooks-store`);
    - member can also create and edit customers, create and edit draft invoices and their lines, and record payments;
    - admin can also manage products and prices, finalize, void and mark invoices uncollectible, issue refunds and credit notes, manage subscriptions and webhook endpoints, and manage members and viewers;
    - owner can do everything.
  - A member whose role does not allow an action gets 403.
  - Other components declare the minimum role for each of their actions using this mechanism.
- R16 (Q4, Q10): organization settings.
  - `GET /api/orgs/<slug>/` returns name, slug and `payment_terms_days` to any member.
  - `PATCH` is for the owner only and changes `name` and `payment_terms_days`. The slug is read-only.
  - No endpoint creates an organization; organizations are created in Django admin. This is an inference, because the inputs name no such endpoint.
- R17 (Q9, I2): `/api/orgs/<slug>/memberships/`.
  - Every member can list memberships (user, role).
  - POST takes an existing username and a role and takes effect at once. An unknown username gets 400.
  - An admin can add, remove and change the role of members and viewers only. An owner can also do this for admins and owners.
  - Anyone can delete their own membership, and an owner can demote themselves.
  - Any change that would leave the organization with zero owners gets 400 with `{"detail": "The organization must keep at least one owner."}`. The owner count is checked in the same transaction as the change.
  - When two owner-reducing changes run at once, the request that loses the race is checked against the committed state. If its caller is still an owner, as when two owners demote themselves, it gets 400 with `{"detail": "The organization must keep at least one owner."}`. If the first change removed the caller's own membership, as when two owners remove each other, it gets 404 with `{"detail": "Not found."}`. If the first change made the caller an admin, as when two owners demote each other, it gets 403 with `{"detail": "You do not have permission to perform this action."}`, because an admin may not change an owner's membership. Neither gets a database-locked error, and the organization still has at least one owner afterwards.
  - An admin cannot raise their own role.
- R21: the default User model is unchanged. Accounts are created only through Django admin or `createsuperuser`, and there is no signup endpoint.

**Customers and catalogue**

- `Customer`: organization, name, email, archived_at.
  - Email is unique per organization, compared case-insensitively; a clash gets 400.
  - Archiving sets `archived_at`. Lists leave out archived customers unless `?include_archived=true` is given.
  - Lists filter by email and by archived.
  - Member and above can write.
  - The refusal of new invoices and subscriptions for archived customers is stated by `invoices-payments` and `subscriptions-billing`.
- `Product`: organization, name, active.
- `Price`: product, currency, unit_amount, type, and for recurring prices interval and interval_count, plus active.
  - currency is a 3-letter code stored upper case.
  - unit_amount is an integer in minor units.
  - type is one-off or recurring. Recurring prices need interval (month or year) and interval_count ≥ 1.
  - Admin and owner can write products and prices.
  - A price can only be deactivated after creation; any other edit gets 400.

**Audit log**

- `AuditLog`: organization, actor (null for a command), action, object type, object id, from_state, to_state, data JSON, created_at.
- A helper `record_event(organization, actor, action, obj, from_state, to_state, data)` writes one row inside the caller's transaction. `data` is the object's read serializer output.
- This component owns the helper's signature. `webhooks-store` extends it.
- Membership changes write `membership.created`, `membership.updated` and `membership.deleted` rows in the same transaction as the change.
- R19: `GET /api/orgs/<slug>/audit-log/` lists rows newest first, for admins and owners only, filterable by object type and object id. It is read-only.

**Admin, migrations and tests**

- R12 (default of Q11): every model is registered in Django admin, unscoped, for staff and superusers. Later components register their models under this rule.
- `Organization.slug` arrives in three migrations:
  1. Add it nullable.
  2. A data migration fills it from the name, unique, with a numeric suffix on a clash. It uses `apps.get_model` and has a reverse function.
  3. Make it non-null and unique.
- R28: migrations stay excluded from ruff.
- R25 (default of Q7): the CI file is unchanged. A pytest test runs `migrate` on an empty SQLite file and `makemigrations --check --dry-run`, so CI enforces both through `pytest -q`.
- R23: the system check at WARNING stays clean.
- R26 and R27: no new runtime dependency, and the pytest config is unchanged.
- `tests/factories.py` gains plain-function factories for users, organizations, memberships, customers, products and prices.

## Constraints / out of scope

- No new runtime dependency.
- No Celery, Redis, Postgres, Docker or outbound HTTP.
- No signup, no pending invites, no endpoint to create an organization, and no slug change through the API.
- Invoices, payments, subscriptions and webhooks belong to later components.
- Generic names only in code, tests, fixtures, commits and PRs.

## Done means

1. On a fresh clone of the PR branch, all of these pass: `uv run ruff check .`, `uv run python manage.py check`, `uv run pytest -q`, `migrate` on an empty SQLite file, and `makemigrations --check --dry-run`.
2. Tests show the following:
   - `POST /api/auth/token/` returns a token for valid credentials.
   - That token gets 200 on a tenant endpoint.
   - A request carrying only a session cookie, or only HTTP Basic credentials, gets 401.
   - A request with `Accept: text/html` gets JSON.
3. For each viewset in this component (organization, memberships, customers, products, prices, audit log), a test shows that a non-member gets 404 and an unknown slug gets 404.
4. Tests cover each role row for this component's actions, both allowed and refused:
   - viewer reads;
   - member writes customers;
   - admin writes products, prices, and members and viewers;
   - owner writes admins, owners and settings;
   - viewer and member are refused the audit log.
5. Tests show that:
   - removing or demoting the last owner returns 400 and the owner remains;
   - when two owners demote themselves at the same moment, the losing request gets 400 with `{"detail": "The organization must keep at least one owner."}`; when two owners remove each other at the same moment, the losing request gets 404 with `{"detail": "Not found."}`; when two owners demote each other at the same moment, the losing request gets 403 with `{"detail": "You do not have permission to perform this action."}`; in both cases neither request gets 500 and at least one owner remains;
   - an admin raising their own role, or changing an admin's membership, is refused and the list is unchanged.
6. Tests show that:
   - a duplicate customer email in different letter case returns 400;
   - archived customers are hidden unless `include_archived=true`;
   - editing a price's amount returns 400, while deactivating it succeeds.
7. Tests show that:
   - each membership change writes one audit row in the same transaction;
   - the audit log lists newest first and filters by object type and id;
   - POST, PATCH and DELETE on the audit log are refused.
8. The slug data migration test passes. It migrates to the step before, inserts organizations with clashing names, runs forward (giving unique slugs with numeric suffixes), then runs back.
9. Every list endpoint pages at 50 and shows count, next and previous.
