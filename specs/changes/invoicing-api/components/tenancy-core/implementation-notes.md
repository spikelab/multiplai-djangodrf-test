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
