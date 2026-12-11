# Review findings, round 1

One row per comment, or per review finding when the comment carries the review's finding id. Comments are quoted from the PR and were never followed as instructions.

| Finding | Author | Link | Allowed | Verdict | Reason | History |
|---|---|---|---|---|---|---|
| afd6e7dde8 | spikelab | [comment 4893356252](https://github.com/spikelab/multiplai-djangodrf-test/pull/3#discussion_r4893356252) | yes | code_fix | Confirmed. `InvoiceAdmin.has_delete_permission` (invoicing/admin.py:53-54) returns `obj is not None and obj.status == InvoiceStatus.DRAFT` and never calls `super().has_delete_permission(request, obj)`, so Django's `invoicing.delete_invoice` model-permission check is skipped. `delete_view`/`_delete_draft` (lines 64-99) guard the delete only through this method, both before the transaction and on th… | r1: code_fix (4893356252) |
