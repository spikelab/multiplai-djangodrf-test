# Scenario: price-limits / price-limits / The app says how long a recurring price's period may be / Limits without a login
GET {{base_url}}/api/price-limits/
HTTP 200
[Asserts]
jsonpath "$.max_months" == 1200
jsonpath "$.max_years" == 100
