# OCI Limits Explorer

`oci-limits` is a **local Python application with a browser UI** for working with Oracle Cloud Infrastructure service limits, quota policies, and limit-increase requests. It uses an existing OCI API-key profile on your computer. Python handles authentication and OCI API calls; no credentials are entered in the browser.

Service limits are controlled by Oracle. Quota policies allocate resources within your tenancy. The app keeps these separate: changing a quota does not raise a service limit, and submitting an increase request does not guarantee approval.

## What the app does today

| Area | Implemented behavior |
| --- | --- |
| Profiles | Select one API-key profile from your local OCI config; switch between live access and a synthetic demo. |
| Limits explorer | Discover service names in subscribed, ready regions; choose services individually, by group, or with all/none/common presets before loading their definitions and values. Search by description/name and filter by service, region, and increase/quota eligibility. |
| Loading | By default, eight workers process selected services in the tenancy home region only. Enable **Scan all subscribed regions** in Services to load when you need other regions. Results appear progressively. Changing the selection replaces previous results; Refresh reloads the full selection. Stop scan retains completed results and rejects late responses. |
| Usage | Open a resource and select a compartment to fetch usage/availability on demand, where OCI supports it. Missing values remain unknown rather than becoming zero. |
| Quota policies | List tenancy-root policies in one API call, view statements, preview edits, and update an existing policy using its ETag. Policies with more than 100 statements are displayed read-only; use OCI Console or automation to update them. No quota creation/deletion UI. |
| Modern limit requests | Create, list, and withdraw requests through the **Limits Increase API**. The form shows the limit's actual global, regional, or availability-domain scope, loads any OCI-required questions, and sends the request to the selected limit's region with an idempotency token. It follows pagination and shows details/activity and exact request/item OCIDs. Withdrawal applies to all items in the request and checks state and ETag. |
| Legacy support requests | Also list CIMS incidents filtered to `LIMIT`; comments use the CIMS update API where writable. |
| Logs | Live, newest-first application/API events with expandable formatted details. Includes operation, method, host/path, selected parameters, response counts, duration, and request IDs. Clear and DEBUG/INFO/WARNING/ERROR levels apply across this local process. |

**Request scope:** request listings use the tenancy root in the home region. A new modern limit-increase request is submitted to the selected limit's region, and includes the limit's OCI scope (global, regional, or availability domain). Sources load independently from the limits scan and report failures separately. Regular support-account access and modern limit-request access can differ; an empty CIMS response is not evidence that no modern limit requests exist.

**Current boundary:** comments on modern Limits Increase API requests are not implemented; use the OCI Console for those. CIMS support incidents remain readable and can be commented on where OCI marks them writable. Live writes are never issued just to test permissions.

## Get started

Prerequisites: Python **3.12+**, [uv](https://docs.astral.sh/uv/getting-started/installation/), Git to clone, and a current browser. The app is designed for macOS, Linux, and Windows; local runtime/browser verification has been performed on macOS. Node.js is only needed for the optional JavaScript regression tests.

```sh
git clone https://github.com/agregory999/oci-limits.git
cd oci-limits
uv sync --locked
uv run oci-limits
```

The launcher opens **http://127.0.0.1:8765**. Start in Demo workspace: search for **A1 cores**, inspect a resource, or try a demo request/withdrawal or quota edit. Demo operations change only in-memory sample data. Stop the server with Ctrl+C.

If a browser does not open, visit the address manually. To suppress browser launch or choose a different port:

```sh
uv run oci-limits --no-browser --port 8766
```

For shell/PowerShell launchers, environment files, package builds, and troubleshooting, see [run/README.md](run/README.md). The portable `uv run` command does **not** load `run/.env`; copying that file is required only for the shell wrapper.

### Connect to OCI

1. Configure an OCI user API key outside the app using [Oracle's API-key setup](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/apisigningkey.htm). Keep the private key on this computer and upload only the public key to OCI.
2. Add a working profile to the standard `~/.oci/config` file (on Windows, under your user home). The SDK profile requires `user`, `tenancy`, `fingerprint`, `key_file`, and `region`; an encrypted key needs a working SDK passphrase configuration. See [SDK configuration](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/sdkconfig.htm). This repository supplies no credentials.
3. Ensure the user has the access described below and outbound HTTPS connectivity to OCI Identity, Limits, Quotas, Limits Increase, and CIMS endpoints for the applicable regions.
4. Select the profile and **Connect**. On the first connection, choose **Services to load**, then load the selected services. The default scan covers only the tenancy home region; enable **Scan all subscribed regions** there when needed. Choices are remembered per profile in this browser. Later connections automatically apply saved choices.
5. Browse limits, open Quota policies, or open Increase requests. Confirm the active profile before submitting any live change.

API-key authentication is the only implemented live mode. Session-token profiles, instance principals, and resource principals are not currently supported.

| Environment variable | Meaning |
| --- | --- |
| `OCI_CONFIG_FILE` | Optional config path; defaults to `~/.oci/config`. |
| `OCI_LIMITS_PORT` | Launcher default port, `8765`; `--port` overrides it. Allowed range: 1024–65535. |
| `OCI_SUPPORT_DOMAIN_ID` | Optional CIMS identity-domain context; Oracle requires it for non-default identity-domain users. It is process-wide, so take care when switching profiles across domains. |

## Tenancy permissions

An administrator must grant access to the **user behind the selected API key**, not merely the user currently signed into a Console browser. No tenancy-wide administrator grant is required just to browse limits. The app does not provision policies, groups, compartments, or other infrastructure.

### Limits and compartment discovery

Example read-only group policies, to be created by your tenancy administrator. Replace the group name and use your identity-domain-qualified group name where required:

```text
Allow group OCILimitsReaders to inspect tenancies in tenancy
Allow group OCILimitsReaders to inspect compartments in tenancy
Allow group OCILimitsReaders to inspect resource-availability in tenancy
```

For the `LimitsUsers` group in the `Default` identity domain, the limit-inspection grant is:

```text
Allow group 'Default'/'LimitsUsers' to inspect limits in tenancy
```

The first two cover region subscriptions (`TENANCY_INSPECT`) and compartment discovery (`COMPARTMENT_INSPECT`). The third covers service names, limit definitions, and limit values at tenancy scope. For on-demand usage, additionally grant `read resource-availability` in the compartment(s) the user will inspect, or in tenancy if tenancy-wide usage visibility is intended. The catalog grant alone does not cover usage. Sources: [IAM operation permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/policyreference/iampolicyreference.htm) and [service-limit permissions](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/overview.htm).

### Quotas: grant viewing and editing separately

Quota listing requires `QUOTA_INSPECT`; opening a policy requires `QUOTA_READ`; updating it requires `QUOTA_UPDATE`. This app lists policies at the tenancy root, so authorize the tenancy root rather than only a compartment named inside a statement.

For a tenancy-root quota editor, use:

```text
Allow group OCILimitsQuotaEditors to {QUOTA_INSPECT, QUOTA_READ, QUOTA_UPDATE} in tenancy
```

For viewers, omit `QUOTA_UPDATE`. Creation and deletion permissions are unnecessary for the app's implemented quota editor. Sources: [quota authorization](https://docs.oracle.com/en-us/iaas/Content/Quotas/Concepts/resourcequotas_authentication_and_authorization.htm) and [quota permission reference](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/quotaspolicyreference.htm).

### Limit requests and CIMS support access

- **Limits Increase API:** the selected identity must be authorized for `ListLimitsIncreaseRequests` and `GetLimitsIncreaseRequest` at the tenancy-root scope used by this app. Withdrawal additionally requires authorization for `CancelLimitsIncreaseRequest`; seeing a request is not proof of write permission. The published references checked for this version did not establish a verified minimal IAM policy recipe for these operations, and testing used an already-authorized identity. Have the administrator confirm this access for the target user. Do not assume the catalog policies above authorize request management. See [listing](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/list-requests.htm) and [withdrawal](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/withdraw-request.htm).
- **CIMS:** requires the applicable Oracle Support account registration and support-user-group privileges. Visibility, creation, and commenting can be authorized separately from OCI resource access. A `SUPPORT_ACCOUNT_NOT_FOUND` error for regular support can coexist with working modern limit requests. Non-default domain users need the domain context noted above. See [CIMS API prerequisites](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/cims/client/oci.cims.IncidentClient.html) and [support-user validation](https://docs.oracle.com/en-us/iaas/Content/GSG/support/validate-user.htm).

These examples are a documented starting point, not a live-verified least-privilege deployment recipe. [docs/requirements.md](docs/requirements.md) maps each app operation to its API and scope; unverified authorization work is tracked in [ROADMAP.md](ROADMAP.md).

## Local state and operational behavior

- The server binds only to loopback. Run one process, not multiple server workers. It is a single-user local program, not a hosted/multi-user service; do not expose it through a proxy or tunnel.
- Credentials and request signing stay in Python. The browser receives OCI resource data and identifiers needed for the UI, but never private keys or config contents.
- There is **no local database or persistent resource cache**. Workspaces, scan results, demo edits, and submission tracking are in memory. Reloading preserves the current browser session while the process runs; reconnecting/restarting resets the workspace. Service selections persist in browser localStorage.
- Logs retain at most 2,000 entries in memory. Identifiers/page tokens use stable hash references in API trace fields; credentials and private submission text are excluded/redacted. Review diagnostic output before sharing it. Restart resets logs and the level to INFO.
- Partial failures appear in scan details/logs. A completed scan covers selected services, not necessarily every OCI resource. Availability is fetched on demand, not continuously monitored. Subscription-specific/multicloud limit variants are not fully enumerated.
- Quota changes and withdrawal use ETags. Uncertain submissions are blocked from automatic replay within a session; reconnecting or restarting loses that local ledger. After a timeout, inspect the request in OCI before starting another submission. Withdrawal also sends an OCI idempotency token.

## Development and project status

```sh
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_project.py .
node --test tests/test_scan_browser.cjs
uv build
```

The Node command is optional and runs isolated state-machine tests without a browser or network. Tests use synthetic fixtures/mocks and do not create real support requests, change live quotas, or withdraw live requests.

- [ROADMAP.md](ROADMAP.md): completed milestones, open TODOs, and future Container Instances/resource-principal work.
- [Verification](docs/verification.md): checks performed and what remains unverified.
- [Architecture](docs/architecture.md): session isolation, adapters, scanning, write controls, and logging.
