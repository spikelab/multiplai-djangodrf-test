## Unfixed review findings

Accepted review findings that buildme left unfixed, each with the reason.

- Block 3 (Subscription list, retrieve and create with a finalized first invoice): [Minor] The audit test for `subscription.created` checks only `row.data["id"]` and `row.data["status"]`. It does not check that `data` equals the full `SubscriptionSerializer` output the spec names in step 11. If the service passed a hand-built partial dict, the test would not catch it. A fix is to compare `row.data` with the read-form body from the create response (`response.json()`). (`tests/test_subscription_create.py:452`) — not attempted (raised by the review after the kept fix; one fix pass per block)
