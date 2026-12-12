# Spec issues: invoicing-api/webhooks-store

Requirements problems buildme found. Fix them with `/multiplai-pm:pm-spec revise invoicing-api`, then run the build again.

## Plan review: specs.md#build-verification: Fresh clone passes every check

[major] The block cannot produce what the spec requires: a report committed on the component branch cannot record a fresh clone of `main` after that branch merges, so the build will deliver a branch-head report.

Suggested change: Either get the requirement changed to verify the branch head that is merged (fast-forward / same SHA), or have the report record the branch-head SHA and state that a post-merge re-run is outside the build. Don't claim a post-merge result the build cannot have produced.

Raised by buildme's plan review.

Decision (Spike, 2026-12-12): change only the requirement "Fresh clone passes every check" in `components/webhooks-store/specs.md` (capability `build-verification`). It SHALL apply to a fresh clone of the head of the webhooks-store branch, the commit that merges, not to a fresh clone of `main` after the merge. The check of `main` from a fresh clone after the merge is done outside this build, by the whole-repo review before the `base-v1` tag. Keep the five commands, the `uv sync` network rule, `UV_OFFLINE=1` and the no-outbound-connection rule exactly as they are. Change nothing else in any specs file.
