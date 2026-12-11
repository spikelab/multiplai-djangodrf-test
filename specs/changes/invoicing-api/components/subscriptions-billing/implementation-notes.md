# Implementation Notes

Surprises reported by the build's agents in their `SURPRISES:` / `SPEC_IMPACT:`
slots, appended as they happened. `contradicts` means the block could only be
built by doing something the spec/design does not say (or says otherwise).
These notes are the input to the end-of-build respec proposal (`respec.md`);
no spec file is edited from them automatically.

## Block 1 — Subscriptions app and calendar-month period arithmetic (test_writer)
- SPEC_IMPACT: none
- SURPRISES:
  The project has no property-testing library (Hypothesis is not installed), so the pure functions in `periods.py` have example tests only. I also put the `INSTALLED_APPS` order check in the new test file rather than in `tests/test_settings.py`, because that existing file already passes with `subscriptions` appended after `payments`, and leaving it alone avoids changing another pre-existing test file. Concern: the layering change touches an existing test file whose topic matches no `### Requirement:` heading. The block itself asks for that change. The declaration below cites "Component leaves main green", the closest heading.
