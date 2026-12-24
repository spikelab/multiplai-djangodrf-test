# Scenario: price-limits / price-limits / The app says how long a recurring price's period may be / Only reading is allowed
DELETE {{base_url}}/api/price-limits/
HTTP 405
