# Scenario: app-version / app-version / The app says its version / Only reading is allowed
POST {{base_url}}/api/version/
HTTP 405
