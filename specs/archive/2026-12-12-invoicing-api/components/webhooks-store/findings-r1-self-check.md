# Check of round 1's fixes

Commits checked: up to `e1a49a878f587f7a1e264bceb96de22c828f28d8`

- `tests/test_webhook_endpoint_form_input.py:104-123` (`test_put_without_active_keeps_an_inactive_endpoint_inactive`): before the fix, a form PUT without `active` produced `active=False`. The endpoint is already inactive, so `_endpoint_changes` finds nothing to change and writes no audit row. The test passes with or without the fix, so it can't catch the bug it is named after. Only the active-endpoint PUT test does.
- `tests/test_webhook_endpoint_form_input.py:82-101` (the `"patch"` cases of `test_form_update_without_active_keeps_an_active_endpoint_active`): a PATCH is partial, so DRF already returned `empty` for a missing form field (`fields.py:411-412`). These cases passed before the fix and test nothing new. Only the `"put"` cases exercise `OptionalBooleanField`.
