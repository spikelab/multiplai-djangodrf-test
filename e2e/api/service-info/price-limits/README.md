# Acceptance tests: service-info/price-limits

These Hurl tests check `service-info/price-limits` against its specs, not against its code. The
expected results were fixed from the specs at commit `23e1f5d2121c30cf2d258ae25e58bcb88c63a4cb` before anyone
read the code, by `/multiplai-dev:scenario-tests`.

## What is here

- `EXPECTATIONS.md`: what each scenario must do and where that comes from.
  Generated; do not edit it.
- `expectations.json`: the same list, as the scenario-tests skill reads it.
  The skill refuses a copy that was edited.
- One `.hurl` file per scenario an HTTP request can check. Its first line,
  `# Scenario: <id>`, names the scenario in `EXPECTATIONS.md`.

Scenarios marked `ui-only`, `unreachable`, `provisional` or `conflict` have
no test here. `EXPECTATIONS.md` says why.

## Run the tests

Start the app against a disposable database and load its test data, then:

```bash
hurl --test --variable base_url=<the app's URL> e2e/api/service-info/price-limits/*.hurl
```

The app's start, seed and URL settings are in the `app:` section of
`specs/config.yaml`, if the repo has one.

## Add a test

Write a `.hurl` file in this folder.

- To check a scenario more closely, make line 1 `# Scenario: <id>`, with an
  id copied from `EXPECTATIONS.md`. The scenario then passes only when all of
  its tests pass.
- To check anything else, leave out the `# Scenario:` line. The skill reports
  the test on its own, with its result, and never rewrites it.

## Change what a scenario expects

Do not edit the expected results here. Change the spec with
`/multiplai-pm:pm-spec`, then run `/multiplai-dev:scenario-tests` again. It
fixes new expected results and rewrites `EXPECTATIONS.md` and
`expectations.json`. Tests without a `# Scenario:` line stay as they are.
