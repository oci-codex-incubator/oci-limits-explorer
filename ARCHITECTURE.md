# Architecture

`oci-limits` is a first-pass Python application with a browser UI. One FastAPI process serves the static interface and API. Local execution binds to loopback; container execution listens on port 8000 in a private OCI Container Instance.

```text
Browser UI (static JavaScript/CSS)
          │ same-origin API + session cookie + CSRF token
          ▼
FastAPI app ── per-session workspace and in-memory state
          │
          ▼
OCI gateway ── local API-key profile or Resource Principal ── OCI service APIs
    ├── Identity: subscriptions and compartments
    ├── Limits: catalogs, values, and availability
    ├── Quotas: root and child-compartment policies
    ├── Limits Increase: regional request operations
    └── CIMS: home-region support incidents
```

## Boundaries and data flow

- Python reads the selected local profile or obtains an OCI Resource Principal signer at runtime. Credentials and private keys never enter browser responses or the container image. The container UI displays its connected tenancy and hides the local profile selector.
- A browser session owns an in-memory workspace, selected profile, scan generation, and uncertain-write ledger. Restarting the process clears these. The app is single-user and does not isolate users of the same operating-system account.
- Limit discovery uses subscribed ready regions. It loads service catalogs before selected definitions and values; scans default to the home region and can include all ready regions. Up to eight workers share regional service jobs. Usage/availability loads on demand.
- Quota operations use the home-region endpoint. Listing defaults to the tenancy root and can include all accessible compartments, with partial failures reported separately. Creation stores a policy in the selected compartment; statements can govern the tenancy or child compartments. Edits preserve statement order, and edits and deletes use the original ETag. The UI supports editing up to 100 statements and provides general syntax explanations and a Compute-family statement builder, while OCI performs authoritative policy validation.
- Modern Limits Increase requests are separate from CIMS incidents. Modern requests list across ready regions; create, detail, and withdrawal use the selected limit or request's region. Creation loads OCI questions, carries the limit scope, and uses an idempotency token. Whole-request withdrawal checks current state and ETag. Modern comments are not implemented.
- CIMS support operations use the home region and the configured OCI user; support-account permissions are separate from OCI IAM permissions. The Support tickets view lists, opens, and creates TECH incidents, and permits comments only on active tickets with explicit Oracle write permission. Profile `domain_id` takes precedence over the process-wide `OCI_SUPPORT_DOMAIN_ID` fallback. Activity formatting is sanitized server-side with `nh3` before rendering.
- Logs and scan state remain in bounded process memory. API traces omit credentials and request bodies and hash selected identifiers.

## Security boundary

The local server binds to loopback. The container listens on port 8000 and uses host/origin checks, CSRF protection, fetch-metadata checks, CSP, Secure cookies, and escaped browser content. OCI-provided text is untrusted. Browser sessions are in-memory and are not user authentication. Keep the separately managed Load Balancer private and restrict it to authorized operators. The container uses an existing subnet and NSG; its ingress rule should allow TCP 8000 only from the Load Balancer backend network.

See [docs/requirements.md](docs/requirements.md) for API scopes, [docs/verification.md](docs/verification.md) for verified behavior, and [TODO.md](TODO.md) for remaining work.
