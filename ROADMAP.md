# Completed milestones

This file records completed work. Open tasks and future work live in [TODO.md](TODO.md).

## Local application

- [x] Python 3.12+ / uv project with FastAPI API, browser-native UI, and loopback launcher.
- [x] API-key profile selection, isolated in-memory workspaces, and synthetic demo.
- [x] Service-limit discovery, progressive scanning, on-demand availability, and tenancy-root quota viewing/editing.
- [x] CIMS LIMIT incident list/details and comments where writable.
- [x] Technical Support tickets: list/details, reviewed creation, comments on active writable tickets, and isolated synthetic Demo workflows.
- [x] Profile-specific CIMS identity-domain context with a process-wide fallback.
- [x] Quota listing across accessible compartments, creation in a selected compartment, and confirmed deletion with ETag checks.
- [x] Limits Increase API request list/details/create/withdraw flows, OCI questionnaires, idempotency, and request-region routing.
- [x] CSRF/origin protections, bounded/redacted logs, pagination, partial-failure handling, and stale-scan protection.

## Regional request routing correction

- [x] Modern request lists cover subscribed ready regions independently and retain per-region failures.
- [x] Creation, detail, withdrawal, and Console links retain the request's OCI region.
- [x] SDK-mock regression coverage exercises non-home-region create → details → withdrawal routing.
- [x] Live CLI check confirmed a request can be created with the home profile's credentials and the non-home region selected. See [verification record](docs/verification.md) for the outcome and cancellation behavior.
