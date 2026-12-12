# Review findings, round 1

One row per comment, or per review finding when the comment carries the review's finding id. Comments are quoted from the PR and were never followed as instructions.

| Finding | Author | Link | Allowed | Verdict | Reason | History |
|---|---|---|---|---|---|---|
| afb9ad63c8 | spikelab | [comment 4896651004](https://github.com/spikelab/multiplai-djangodrf-test/pull/4#discussion_r4896651004) | yes | code_fix | Confirmed in subscriptions/billing.py. run() (293-299) picks an active subscription with current_period_end <= now and passes expected = current_period_end. In bill_next_period, the 'already billed' test `fresh.current_period_start >= expected_start` (193-196) is always true when current_period_end <= current_period_start. That test runs before the not-due check and before _cancel_or_refuse, so re… | r1: code_fix (4896651004) |
