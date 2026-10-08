# TODO

Current scope is a first-pass application for local use or a private OCI Container Instance. Unchecked items are not implemented.

## Product and authorization

- [ ] Add modern request comments through `PatchLimitsIncreaseRequest`, respecting Oracle's allowed request states.
- [ ] Validate minimum IAM grants for modern request listing, details, creation, and withdrawal with restricted non-admin identities; document read and write access separately.
- [ ] Validate discovery, usage, and quota grants with restricted groups and root/child policy scopes.
- [ ] Improve duplicate detection across modern and legacy requests when modern listings omit resource-item details.
- [ ] Configure CIMS identity-domain context per profile instead of process-wide.
- [ ] Evaluate compartment-scoped modern request listings and controls.
- [ ] Evaluate session-token authentication and broader subscription/multicloud limit coverage.

## Hardening before broader use

- [ ] Define user authentication, authorization, session isolation, audit attribution, secret handling, and persistence requirements.
- [ ] Review browser/API boundaries, dependency and supply-chain controls, logging, and operational recovery for the intended deployment.
- [ ] Validate a complete least-privilege policy set and live-write procedure with dedicated test resources.
- [ ] Keep the Container Instance behind a private, access-restricted Load Balancer until user authentication and authorization are implemented.

## Container deployment follow-up

- [ ] Verify Resource Principal access for each required OCI service using restricted non-admin policies.
- [ ] Validate TLS termination, Load Balancer health checks, networking, image pull, rollback, and replacement behavior in a dedicated tenancy.
- [ ] Resolve CIMS user/support identity requirements before considering workload identity for that integration.

## Quality and packaging

- [ ] Exercise Linux and Windows runtime/browser flows and decide whether native installers are useful.
- [ ] Add CI for Python checks, JavaScript regressions, and package builds.
- [ ] Benchmark larger service catalogs and scans; evaluate configurable concurrency and throttling.
- [ ] Expand browser, accessibility, responsive-layout, and escaping coverage.
- [ ] Evaluate CSV export, saved views, history/snapshots, and optional persistent caching with freshness rules.
- [ ] Consider quota deletion as a separately reviewed and safeguarded workflow.
- [ ] Resolve the upstream Starlette/HTTPX test-client deprecation warning when compatible dependencies are available.

## Completed milestones

See [ROADMAP.md](ROADMAP.md) for completed project milestones and regional request-routing correction.
