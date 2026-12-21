# Verification record

Updated 2026-12-01.

## Automated and mocked checks

- On 2026-12-01, all 85 Python tests passed via `uv run python -m pytest`; all 11 Node browser-state regressions, `uv run ruff check .`, and the local project-contract checker passed. The existing Starlette/HTTPX test-client deprecation warning remains.
- Current synthetic and SDK-mock coverage includes compartment quota listing/create/delete and ETag handling; technical support list/create/comments, profile identity/domain routing, Oracle write-permission aliases, sanitized activity HTML, CSRF/profile-generation checks, uncertain-write deduplication, and late browser-response handling. These checks do not establish live support permissions or successful live writes.
- On 2026-09-28, the Python suite had 39 passing tests; Ruff lint/format checks, the local project-contract checker, Node browser-state regressions, and package builds passed on macOS.
- During the 2026-09-29 regional-routing work, four targeted gateway tests passed. They cover selected-region create, detail, and withdrawal routing; regional listing and partial failures; and the modern request create payload.
- SDK-mock tests do not issue live writes. No automated test creates or withdraws real support/limit requests or changes live quotas.

## Live regional request check

On 2026-09-29, the OCI CLI used the home-region API-key profile with `me-riyadh-1` selected as the command region. A request for `virtual-node-count` (9 to 10) was created in Riyadh, demonstrating that the home-profile credentials could submit through the non-home regional endpoint. The item later reached `SUCCEEDED`. An immediate Limits value read still returned 9, so that read did not yet reflect the request outcome.

Withdrawal was attempted against both the whole request and its item while the item was `ACCEPTED`. OCI rejected both: request cancellation required the item to be `IN_PROGRESS`, and item cancellation explicitly required `IN_PROGRESS`. The request later succeeded before it could be withdrawn. No request identifiers or tenancy-specific details are recorded here.

This live check validates OCI CLI profile/region routing. It is not an end-to-end live write through the browser app; application behavior is covered by SDK-mock tests.

## Still unverified

- Successful live request withdrawal while an item is `IN_PROGRESS`.
- Successful live modern request creation and comments through the browser app.
- A minimal IAM policy set verified with restricted non-admin identities.
- Live quota writes and successful CIMS comments; end-to-end live technical ticket creation and commenting through the browser app.
- Linux and Windows runtime/browser behavior, and any container deployment.

See [TODO.md](../TODO.md) for open work and [README.md](../README.md) for development commands.
