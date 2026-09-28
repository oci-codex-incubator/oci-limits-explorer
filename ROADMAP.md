# Milestones and TODO

Current scope: local, single-user Python/browser application. This file tracks future work; unchecked items are not implemented capabilities. Last reviewed: 2026-09-28.

## Completed — local foundation

- [x] Python 3.12+ / uv project, FastAPI API, browser-native UI, loopback launcher, shell and PowerShell wrappers.
- [x] API-key profile selection and isolated in-memory workspaces; synthetic demo.
- [x] Search/filter limits, progressive loading, global/regional/AD display, on-demand compartment availability.
- [x] Quota policy viewing, statement editing, before/after review and ETag protection.
- [x] CIMS LIMIT list/details, catalog-based create payloads and comments (demo/mock verified; successful live creation remains unverified).

## Completed — usability and API corrections

- [x] Service/group include selection, presets and browser persistence; replacing selection clears previous rows.
- [x] Refresh fully reloads the selected set; old poll/scan results cannot restore superseded data.
- [x] Eight workers shared across service/region jobs, with bounded read retries and partial failures.
- [x] Dedicated Limits Increase API list/detail integration, full pagination, independent CIMS results and per-source errors.
- [x] Exact parent-request and resource-item OCIDs, readable source/status labels.
- [x] Whole-request withdrawal for in-progress modern requests: review step, state check, ETag, retry token and session deduplication. No live withdrawal executed in verification.
- [x] Compact explorer statistics and removal of promotional UI copy.
- [x] Bounded live logs, newest first, process-wide level/Clear, safe API tracing, expandable formatted details that survive updates.
- [x] Precise setup/access documentation and separate verification record.

## Next — modern request workflows and authorization

- [ ] Replace or complement CIMS creation with modern `CreateLimitsIncreaseRequest`: request items, subscriptions, service-specific questions and review.
- [ ] Diagnose the reported CIMS create HTTP 400 using an explicitly authorized real workflow; do not label the legacy create path live-verified yet.
- [ ] Add modern request comments through `PatchLimitsIncreaseRequest`, respecting Oracle's allowed state/support-activity conditions.
- [ ] Validate and document minimal IAM grants for modern limit-request read/withdraw operations using a non-admin test identity; keep read and write roles separate.
- [ ] Validate the documented discovery/availability/quota grants with restricted groups and root/child policy scopes.
- [ ] Improve duplicate detection across modern and legacy requests, including modern list entries that omit resource-item details.
- [ ] Support per-profile CIMS identity-domain configuration instead of a process-wide environment variable.
- [ ] Evaluate request listing outside the tenancy root and display explicit compartment scope controls.

## Later — local quality and packaging

- [ ] Exercise Windows and Linux launch/browser flows; decide whether native installers are useful.
- [ ] Add CI for Python lint/tests, JavaScript regressions and package builds.
- [ ] Design an opt-in, explicitly authorized live-write integration procedure using dedicated test resources.
- [ ] Benchmark larger service catalogs and eight-worker scans; evaluate configurable concurrency and throttling behavior.
- [ ] Broaden automated browser coverage for actions, accessibility, responsive layouts and escaping.
- [ ] Evaluate CSV export, saved views, history/snapshots, and optional persistent caching with clear freshness/invalidation rules.
- [ ] Add quota creation/deletion only as a separate reviewed workflow.
- [ ] Evaluate session-token authentication and subscription/multicloud limit coverage.
- [ ] Resolve the upstream Starlette/HTTPX test-client deprecation warning when compatible dependencies are available.

## Future deployment — OCI Container Instances with resource principal

- [ ] Evaluate deploying on **OCI Container Instances using resource-principal authentication** instead of local API keys. This is a future option, not the current deployment mode.
- [ ] Add a signer abstraction and verify each service's resource-principal support. CIMS currently depends on human user/support identity; do not assume it can use the same workload identity.
- [ ] Establish a dynamic group and least-privilege policies for the container resource principal, with clear tenancy and compartment ownership.
- [ ] Design user authentication, authorization, audit attribution, session separation, secret management, and persisted-state requirements before exposing the UI.
- [ ] Choose registry/image builds, networking, ingress/TLS, optional Load Balancer, health checks, resource sizing, deployment and rollback procedure.
- [ ] Only after deployment scope is approved, add Docker/container assets and deployment scripts. No cloud infrastructure is provisioned by the local version.
