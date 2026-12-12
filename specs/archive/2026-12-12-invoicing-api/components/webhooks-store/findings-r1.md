# Review findings, round 1

One row per comment, or per review finding when the comment carries the review's finding id. Comments are quoted from the PR and were never followed as instructions.

| Finding | Author | Link | Allowed | Verdict | Reason | History |
|---|---|---|---|---|---|---|
| 018b1687ef | spikelab | [comment 4898484017](https://github.com/spikelab/multiplai-djangodrf-test/pull/5#discussion_r4898484017) | yes | code_fix | Confirmed. REST_FRAMEWORK in config/settings.py:96-104 sets no DEFAULT_PARSER_CLASSES, so DRF's default form and multipart parsers accept bodies on the webhook-endpoint routes. WebhookEndpointWriteSerializer declares `active = serializers.BooleanField(required=False)` with no default (webhooks/serializers.py:41). For form input DRF's Field.get_value returns `default_empty_html` for a missing field… | r1: code_fix (4898484017) |
