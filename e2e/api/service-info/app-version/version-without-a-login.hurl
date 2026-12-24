# Scenario: app-version / app-version / The app says its version / Version without a login
GET {{base_url}}/api/version/
HTTP 200
[Asserts]
jsonpath "$.name" == "multiplai-djangodrf-test"
jsonpath "$.version" isString
jsonpath "$.version" != ""
