## Unfixed review findings

Accepted review findings that buildme left unfixed, each with the reason.

- Block 1 (Token login reaches organization settings (walking skeleton)): [Minor] Nothing tests that resolve_tenant runs only once per request; the spec requires that it 'caches the result, so it runs once per request'. The code does it, but a regression would not fail any test. (`tenancy/viewsets.py:30`) — not attempted (raised by the review after the kept fix; one fix pass per block)
