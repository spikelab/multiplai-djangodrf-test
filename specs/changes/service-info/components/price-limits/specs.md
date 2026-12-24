# Capability: price-limits

## ADDED Requirements

### Requirement: The app says how long a recurring price's period may be
`GET /api/price-limits/` SHALL answer 200 with the JSON object `{"max_months": 1200, "max_years": 100}`: the longest period of a recurring price, as an interval of months and as an interval of years. The numbers SHALL be the limits the app enforces on a price. It SHALL need no login. Any other method SHALL get 405.

#### Scenario: Limits without a login
- **WHEN** someone with no login sends `GET /api/price-limits/`
- **THEN** the response is 200 with `max_months` 1200 and `max_years` 100

#### Scenario: Only reading is allowed
- **WHEN** someone sends `DELETE /api/price-limits/`
- **THEN** the response is 405
