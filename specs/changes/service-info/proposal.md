# Proposal: service information

## Why

Support asks "which version are you on?" and nobody can answer from the API. Clients also find the limit on a recurring price's period only when a request is refused.

## What changes

- `GET /api/version/` says the app's name and version.
- `GET /api/price-limits/` says the longest period a recurring price may have, in months and in years.

Both need no login, as `GET /api/health/` does.

## Capabilities

### New Capabilities
- `app-version`
- `price-limits`
