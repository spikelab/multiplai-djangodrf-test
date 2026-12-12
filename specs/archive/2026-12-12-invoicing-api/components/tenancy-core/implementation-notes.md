# Implementation Notes

Surprises reported by the build's agents in their `SURPRISES:` / `SPEC_IMPACT:`
slots, appended as they happened. `contradicts` means the block could only be
built by doing something the spec/design does not say (or says otherwise).
These notes are the input to the end-of-build respec proposal (`respec.md`);
no spec file is edited from them automatically.

## Block 1 — Token login reaches organization settings (walking skeleton) (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  I chose two `write_min_role` behaviours the spec leaves open. First, for a viewset with no unsafe actions, the read fallback looks at `list` and `retrieve` only, so an extra GET action does not change the result; my test defines both. Second, a POST extra action counts as unsafe, and an undeclared `update`/`partial_update` defaults to owner. I also assumed `required_role()` reads the HTTP method from `self.request.method`. The session-cookie and Basic-auth tests also check `WWW-Authenticate: Token`; the spec asks for that header only on the session-cookie case, but the design's settings produce it on both.

## Block 1 — Token login reaches organization settings (walking skeleton) (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  (1) Django 5.2's `shell` prints an auto-import banner on stdout, which broke the migrate test's exact-output check; fixed in the test with `--no-imports`. (2) `makemigrations` waits at an interactive prompt when a nullable field becomes required, so 0004 is hand-written; `makemigrations --check` confirms it matches the models. (3) `write_min_role()` falls back to reads only among the `list`/`retrieve` actions the class actually defines, defaulting to viewer when it defines neither. The spec text says "over list and retrieve", which would let an undefined `list` pull the minimum down to viewer. (4) The 404 for an unknown slug or a non-member comes from one membership query joined to the organization by slug, not two lookups; the result is the same. (5) The backfill trims slugs to the field's 50-character limit before adding a suffix; the spec does not cover names longer than that.

## Block 2 — Owner changes organization settings under the write lock, with an audit row (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  Three tests pass before the build because they check behaviour block 1 already delivered: `test_owner_delete_and_put_are_not_offered` and both tests in `tests/test_role_defaults.py`. They are left out of RED_EXPECTED. The settings-PATCH lock-order test is my own: the spec writes that scenario for membership PATCH, but the "Only the owner changes settings" requirement states the same ordering for settings PATCH. It slices the captured SQL inline because `tests.sql.block_statements` does not exist yet.

## Block 2 — Owner changes organization settings under the write lock, with an audit row (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  The test-writing pass had already written all five test-support modules (the role-defaults URLconf and the four concurrency-harness files), so this block added only production code. `PatchUpdateMixin` depends on each viewset defining `perform_update`; it is not inherited from DRF's `UpdateModelMixin`.

## Block 3 — Admins add members by username (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The acceptance criterion "`{"role": "boss"}` gets 400 `{"role": [...]}`" leaves out `username`. Sent as written, the body would also contain a username required error. I followed the spec scenario instead: an existing username with role `boss`, expecting a body with only the `role` key. In the rollback test, a `record_event` that raises a plain `RuntimeError` propagates through APIClient as an exception rather than a 500 response, so the test asserts the raise and then checks the database state.

## Block 3 — Admins add members by username (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The interface gives `audit_membership_created` a return type of `-> AuditLog`, but the design's layering forbids `tenancy` importing `audit.models`. I left the annotation out and described the return value in the docstring.

## Block 3 — Admins add members by username (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec gives `audit_membership_created` the return type `-> AuditLog`, but importing `AuditLog` from `audit.models` into `tenancy` would break the documented layering (`tenancy` may import only `audit.services`). The annotation is left out.

## Block 4 — Membership role changes and removals keep at least one owner (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The three passing tests (member deleting a viewer, member or viewer changing their own role) already get 403 under the current create-only minimum, so they pin behaviour that already holds. Running ruff format on the scenarios file rewrapped two existing lines; I restored them so the diff only adds lines.

## Block 4 — Membership role changes and removals keep at least one owner (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The shared race helper turned an empty 204 into a 500, because `response.json()` raises TypeError when the response has no Content-Type and `_body` caught only ValueError. I fixed this by adding lines only. Separately, `PatchUpdateMixin`'s generic `partial_update` cannot return `id` and `username` when the update serializer has only `role`, so `MembershipViewSet` overrides `partial_update`.

## Block 5 — Members create, edit and list customers (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec scenario "Clash caught only by the database" says to patch "the serializer's email clash check", but the block says it lives in `customers.services.email_taken`. I patched `customers.services.email_taken`, so the service must call it as a module-level name. The null-name test expects DRF's default message "This field may not be null.", which the spec does not state. The hook tests assume the services call `before_transaction` exactly once per request, with the points `customers.create_customer` and `customers.update_customer`.

## Block 5 — Members create, edit and list customers (implementer)
- SPEC_IMPACT: none
- SURPRISES:
  none — the spec's "serializer's email clash check" is `customers.services.email_taken`, as the test-writer noted, and I implemented it there as a module-level function.

## Block 6 — Members archive customers (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The hook test expects the context to be exactly `{"customer_id": <pk>}`, as build step 1 states. The lock-conflict test expects `lock_row` to be called exactly once, with `(Customer, pk)`. The 200 response is expected to render `archived_at` as `"2026-03-01T12:30:00Z"`, which is DRF's UTC format.

## Block 7 — Admins manage products (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec doesn't say what a create with `active: false` does; I assumed it is honored and writes no audit row. The layering rules don't mention the later app names; I treated them as forbidden, so webhooks-store's planned `audit` → `webhooks` import will need this test updated.

## Block 8 — Admins create prices that can only be deactivated (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The design's Component section says the price PATCH compares `unit_amount` with Python `int()`. The block's Build section says to use the serializer's field objects and never `int()`. The tests follow the Build section: `1999.5` and `true` count as changes, and `"1999.0"` counts as equal. I also decided that `make_price` sets `organization` from `product.organization`, and that a deleted product at create time gets the `Invalid pk` body.

## Block 8 — Admins create prices that can only be deactivated (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec's check constraint `Q(type="recurring", interval__isnull=False, interval_count__gte=1)` lets a recurring row with a null `interval_count` through, because SQL evaluates `NULL >= 1` as NULL and a CHECK accepts NULL. I implemented the constraint as written, except that the recurring branch also has `interval__in=["month", "year"]`, which the spec does not have, so the database refuses a blank or unknown `interval`. A recurring row with a null `interval_count` still passes the constraint; the serializer and the service refuse such a price, but the database alone does not. Also, unknown keys in a price PATCH are ignored rather than counted as a change; the spec only names `id` and `organization`.

## Block 9 — Admins read the audit log (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The design's component section says `object_id → NumberFilter`, but the block's build list overrides that with `CharFilter(method=...)`. My tests follow the block. They also pin two edge cases the specs don't name: 2**63 (`9223372036854775808`) and `1e3` must give an empty page, which matches the block's regex-plus-range check, and 2**63 - 1 must still filter.

## Block 9 — Admins read the audit log (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The design's component section says `object_id → NumberFilter`, but the block's build list says `CharFilter(method=...)`. I followed the block, because a `NumberFilter` would answer 400 for a non-numeric value, which the spec forbids.

## Block 9 — Admins read the audit log (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The design document's "Lists and filters" section says `object_id` → `NumberFilter`, but the block's Build section and the spec require a `CharFilter` with a method, so that junk values get an empty 200 instead of a 400. The code follows the block and the spec.

## Block 10 — Operators create organizations and manage memberships in Django admin (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The spec says the Organization add form is posted with only name and slug. `payment_terms_days` is a required form field, so a post with only those two values would be refused. The tests post the form's shown default (30), as a browser does. `test_non_staff_user_is_kept_out_of_admin` passes already because this is Django's built-in behaviour, so it is not in RED_EXPECTED.

## Block 10 — Operators create organizations and manage memberships in Django admin (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  `tenancy.services.audit_membership_deleted` deletes the membership itself after capturing its id and data, so `delete_model` and `delete_queryset` call only the recorder and not Django's delete. `save_formset` handles inline deletes first, then role changes, then new rows (the order Django's own formset save uses), so removing and re-adding the same user in one save can't hit the unique (user, organization) constraint. I also gave `MembershipAdmin` a `list_display` and `list_select_related`, which the spec doesn't specify.

## Block 10 — Operators create organizations and manage memberships in Django admin (refactorer)
- SPEC_IMPACT: clarify
- SURPRISES:
  `audit_membership_deleted` deletes the membership row itself after capturing its id and data, so `delete_model` and `delete_queryset` never call `obj.delete()` directly. The spec's wording ("`delete_model` calls `audit_membership_deleted`") fits this, but it doesn't say that the recorder does the delete.

## Block 11 — Operators view customers, catalogue and audit rows in Django admin; prices stay immutable (test_writer)
- SPEC_IMPACT: clarify
- SURPRISES:
  A 4-letter currency such as `USDX` on the Price add page is refused by the model's `max_length=3` with Django's "Ensure this value has at most 3 characters (it has 4)." before `clean_currency` runs. The spec requires the API message "Currency must be a 3-letter code.", so the form's currency field must not apply its own max-length check first. The block's build list doesn't mention this. The fresh-clone and "git diff main" criteria are left to the reviewer and the existing test_migrations.py and test_smoke.py; no new test covers them.

## Block 11 — Operators view customers, catalogue and audit rows in Django admin; prices stay immutable (implementer)
- SPEC_IMPACT: clarify
- SURPRISES:
  The model's `max_length=3` on `currency` runs before `clean_currency`, so the add form's `currency` field has no length limit and the shared check produces the API's message. The build list doesn't mention this. The spec doesn't say what message a blank currency on the add page should get; Django's "This field is required." is kept.
