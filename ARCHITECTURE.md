# Architecture

`oci-limits` is a first-pass, local Python application with a browser UI. One FastAPI process serves the static interface and API on loopback. There is no database, hosted service, container image, or persistent resource cache.

```text
Browser UI (static JavaScript/CSS)
          │ same-origin API + session cookie + CSRF token
          ▼
FastAPI app ── per-session workspace and in-memory state
          │
          ▼
OCI gateway ── local API-key profile ── OCI service APIs
    ├── Identity: subscriptions and compartments
    ├── Limits: catalogs, values, and availability
    ├── Quotas: tenancy-root policies
    ├── Limits Increase: regional request operations
    └── CIMS: home-region support incidents
```

## Boundaries and data flow

- Python reads the selected profile from the local OCI config and signs OCI calls. Credentials and private keys never enter browser responses. Only API-key profiles are supported.
- A browser session owns an in-memory workspace, selected profile, scan generation, and uncertain-write ledger. Restarting the process clears these. The app is single-user and does not isolate users of the same operating-system account.
- Limit discovery uses subscribed ready regions. It loads service catalogs before selected definitions and values; scans default to the home region and can include all ready regions. Up to eight workers share regional service jobs. Usage/availability loads on demand.
- Quota policies are read at the tenancy root through the home-region endpoint. Edits preserve statement order and use the original ETag.
- Modern Limits Increase requests are separate from CIMS incidents. Modern requests list across ready regions; create, detail, and withdrawal use the selected limit or request's region. Creation loads OCI questions, carries the limit scope, and uses an idempotency token. Whole-request withdrawal checks current state and ETag. Modern comments are not implemented.
- CIMS support operations use the home region and the configured OCI user; support-account permissions are separate from OCI IAM permissions.
- Logs and scan state remain in bounded process memory. API traces omit credentials and request bodies and hash selected identifiers.

## Security boundary

The server binds to loopback and uses session cookies, origin/host checks, CSRF protection, fetch-metadata checks, CSP, and escaped browser content. OCI-provided text is untrusted. The app is a first-pass non-production tool: do not expose it through a proxy, tunnel, or hosted deployment. Hardening and containerizing are tracked in [TODO.md](TODO.md).

See [docs/requirements.md](docs/requirements.md) for API scopes, [docs/verification.md](docs/verification.md) for verified behavior, and [TODO.md](TODO.md) for remaining work.
