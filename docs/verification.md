# Verification record

As of 2026-09-28, on macOS:

- 39 Python tests pass: API session/origin/CSRF checks; pagination and both request sources; quota ETags; modern-create question and selected-region routing; submission replay handling; stale scan results; selection replacement; bounded/redacted logging; withdrawal eligibility, ETag and retry-token payloads; home-region and all-region scan selection; eight-worker concurrency.
- Two Node state-machine regressions pass: a prior browser poll cannot restore replaced data, and refresh loads the full selected set.
- Ruff lint/format checks and the local project-contract checker pass.
- Python wheel and source distribution build successfully.
- Browser verification includes demo connect/search/filter/details, quota review/update, service and region selection, modern live request listing/details, compact layout, demo withdrawal, log expansion and preservation across live updates.

## Live read-only observations

An authorized API-key profile authenticated; service catalog discovery, modern request pagination and details were exercised. CIMS LIMIT listing and support catalog access were checked. The separate Limits Increase API returned requests when CIMS LIMIT listing returned an empty list. Regular support-account validation can fail independently of modern limit-request access. Open-request ETag availability was confirmed without executing withdrawal.

No account names, real identifiers, private request text, or credentials are included in this record.

## Not verified

- Successful live comment creation through CIMS and successful live modern request creation; these write paths are covered by demo data and mocked SDK responses only.
- Live quota writes or live request withdrawal. These were tested with demo data and mocked SDK responses only.
- A complete least-privilege policy set exercised by a restricted non-admin identity, particularly modern Limits Increase authorization.
- Windows/Linux runtime behavior or native installers.
- Container deployment/resource-principal authentication; neither is implemented.

The Python suite emits an upstream Starlette warning about HTTPX test-client integration. That warning does not fail the tests. See [ROADMAP.md](../ROADMAP.md) for remaining work and [README.md](../README.md#development-and-project-status) for commands.
