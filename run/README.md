# Running locally

See the [main README](../README.md) for current features and setup, [TODO.md](../TODO.md) for unfinished work, and [ARCHITECTURE.md](../ARCHITECTURE.md) for the application design.

Install Python 3.12+ and uv. Run `uv sync` from the repository. The app binds only to `127.0.0.1`; use one local process, not multiple web-server workers.

**macOS / Linux**

```sh
cp run/.env.example run/.env
./run/local.sh
```

The shell launcher reads `run/.env`, or the path named by `ENV_FILE` (`RUN_ENV_FILE` is also accepted). If neither file exists, it checks the repository root `.env`. It clears `OCI_LIMITS_RESOURCE_PRINCIPAL` so local runs use the OCI profile picker even if the parent shell inherited the container flag. A blank `OCI_CONFIG_FILE` uses `~/.oci/config`. These are trusted shell configuration files; only use a file you control. Repeated launches do not change OCI resources; an occupied port produces a startup error.

**Windows PowerShell**

```powershell
uv sync
./run/local.ps1
```

The PowerShell launcher accepts `-Port 8766` and `-NoBrowser`. It clears `OCI_LIMITS_RESOURCE_PRINCIPAL` and uses the OCI profile picker. Set optional values using PowerShell environment variables; it does not source the POSIX `.env` file.

**Portable command**

`uv run oci-limits` opens the default browser. `uv run oci-limits --no-browser --port 8766` starts just the server. Direct invocation uses the current process environment and does not read `.env`. Stop with Ctrl+C. `uv build` builds the Python package.

## Publish to GHCR

The publisher uses Docker with Buildx to build the current checkout for Linux ARM64 (OCI A1). Use a GitHub personal access token (classic) with `write:packages` and access to the target namespace. Authorize SSO if required. Supply the token as `GHCR_TOKEN` through your shell or secret manager. Docker stores the login using its configured credential helper or configuration file.

```sh
cp run/.env.ghcr-publish.example run/.env.ghcr-publish
# Set GHCR_USERNAME to the account that owns the token.
RUN_ENV_FILE=run/.env.ghcr-publish ./run/publish-ghcr.sh --check-config
RUN_ENV_FILE=run/.env.ghcr-publish ./run/publish-ghcr.sh
```

The publisher pushes the explicit tag and prints its digest. Buildx can replace a tag you reuse, so use a fresh version tag for each release. The build uses the working tree, including uncommitted source changes.

GitHub creates new packages as private. After publication, make the package public for anonymous pulls. Verify anonymous access using a clean Docker configuration, as the deploy script does with `crane`. Once verified, update the root README with the package link and release digest. [GitHub Container Registry guide](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

## Deploy a public GHCR image

OCI Container Instances pulls the tagged image directly. The deploy script uses the OCI CLI and `crane` for read-only preflight checks. The private subnet needs DNS resolution, a NAT Gateway route, and outbound TCP 443 to GHCR and its layer endpoints. Allow TCP 8000 from the private Load Balancer to the backend. [OCI Container Instance creation guide](https://docs.oracle.com/en-us/iaas/Content/container-instances/creating-a-container-instance.htm)

```sh
cp run/.env.ghcr-deploy.example run/.env.ghcr-deploy
# Fill in the OCI target, CLI profile if needed, and allowed hosts.
RUN_ENV_FILE=run/.env.ghcr-deploy ./run/deploy-oci-container.sh --check-config
RUN_ENV_FILE=run/.env.ghcr-deploy ./run/deploy-oci-container.sh
```

`OCI_IMAGE_REF` selects the public GHCR path. The deploy file sets the app's Resource Principal flag, workload region, allowed hosts, and Secure cookie flag. The workload region defaults to the Container Instance region. The image listens on its default port 8000. For an IP-based HTTP probe, include its backend IP in `OCI_LIMITS_ALLOWED_HOSTS` alongside the application hostname. The probe expects HTTP 200.

To replace the current Container Instance with the GHCR release, set `OCI_REDEPLOY=true` on the same command. A same-subnet replacement requests the current private IP and incurs downtime. After deployment, verify the separately managed private Load Balancer backend on the reported IP and port 8000. For rollback, select the prior release in `OCI_IMAGE_REF` or use the existing OCIR settings file, then run with `OCI_REDEPLOY=true`. The OCI CLI profile needs permission to manage the Container Instance and use its subnet and NSG. The workload's dynamic group needs the application's OCI API permissions.

## Deploy a private OCIR image

The scripts deploy one private `CI.Standard.A1.Flex` Container Instance (1 OCPU, 6 GB) into your existing subnet with its required NSG attached. They do not create or change the separately managed Load Balancer, VCN, subnet, NSG, or IAM resources. The app listens on TCP 8000. Allow TCP 8000 from the Load Balancer backend subnet in the NSG and provide a Service Gateway path from the subnet to OCIR.

Use a local OCI CLI API-key profile with permission to manage the private OCIR repository and Container Instance, plus Docker and an existing private subnet, NSG, and availability domain. The running container uses Resource Principal; its dynamic group needs `read repos` on the repository compartment. Docker login credentials stay in your local credential helper and are not copied into the container.

There is one settings file: copy `run/.env.example` to `run/.env`. Fill only the required deployment fields marked in the file: container region and compartment, availability domain, subnet OCID, NSG OCID, OCIR host, repository compartment and name, image tag, and Load Balancer hostname. The OCI CLI profile is optional and blank uses `DEFAULT`. OCIR region is optional and defaults to the container region. The instance name, shape, and size use built-in defaults. The tenancy registry namespace is queried from OCI. No instance ID or state-file setting is needed; deployment finds the instance by name.

Log in to the regional OCIR host, then build/push and deploy:

```sh
cp run/.env.example run/.env
# Fill in the required values in run/.env
docker login ocir.<region>.oci.oraclecloud.com
./run/build-container.sh
./run/deploy-oci-container.sh
```

Both scripts read `run/.env`. Use `RUN_ENV_FILE=/path/to/trusted-config` to select another settings file. The legacy `ENV_FILE` override takes precedence. The build script creates the private repository if missing, pushes the explicit image tag, and prints its digest. Deployment verifies the configured subnet, NSG, and private image tag in OCI. It creates the instance if missing and otherwise leaves it in place.

Run `OCI_REDEPLOY=true ./run/deploy-oci-container.sh` to replace the instance using the configured image tag. For a replacement in the same subnet, the script requests the previous private IP. OCI releases that IP during replacement, so creation can fail if another resource claims it.

To move to another subnet, set `OCI_SUBNET_OCID` and `OCI_CONTAINER_INSTANCE_NSG_OCID` in `run/.env` and run:

```bash
OCI_REDEPLOY=true ./run/deploy-oci-container.sh --allow-subnet-change
```

The script deletes the existing instance before creating its replacement and prints the OCI-assigned private IP. Update the separately managed Load Balancer backend to the printed IP on port 8000 and verify HTTP `/health`. To roll back, select the prior image tag already in OCIR and explicitly redeploy. For a network rollback, restore the previous subnet and NSG and include `--allow-subnet-change`.

The application uses Resource Principal authentication in the container. The container UI displays its tenancy and omits local profile selection. CIMS incidents require a local API-key user profile and are not included in the Resource Principal request list. The API includes real limit-increase, quota, and support writes; the app has no user authentication, so keep the Load Balancer private and restrict it to authorized operators. TLS-terminated Load Balancer access sets the session cookie Secure. Configure the Load Balancer health check for HTTP `/health` on port 8000 and set `OCI_LIMITS_ALLOWED_HOSTS` to its hostname.

**Connection settings**

| Variable | Purpose |
| --- | --- |
| `OCI_CONFIG_FILE` | Optional local config file; defaults to the normal OCI config location |
| `OCI_LIMITS_PORT` | Local port; default 8765 |
| `OCI_LIMITS_RESOURCE_PRINCIPAL` | Use OCI Resource Principal auth when `true`; enabled by default by the OCI deploy script |
| `OCI_LIMITS_REGION` | OCI region used for Resource Principal clients |
| `OCI_LIMITS_ALLOWED_HOSTS` | Comma-separated additional HTTP host names allowed by FastAPI |
| `OCI_LIMITS_COOKIE_SECURE` | Set `true` when browser access uses HTTPS |
| `OCI_SUPPORT_DOMAIN_ID` | Optional process-wide identity-domain fallback for Support APIs; the selected OCI profile's `domain_id` takes precedence |

Configure local credentials with OCI's normal API-key setup outside this app. The local profile picker shows names only. Private keys, config content, and signing never enter browser responses. Session-token profiles are not supported for local runs. Encrypted keys must already have a working SDK configuration; there is no interactive passphrase prompt in this version.

**First workflow**

1. Start in Demo workspace and search `A1 cores`.
2. Choose Request increase, enter a new total and justification, then create the demo request.
3. Open Increase requests to review the demo request; modern request comments use OCI Console.
4. Try Quota policies → Review policy → Review changes → Apply demo change.
5. Open Support tickets to search/filter sample technical incidents, create a demo ticket after review, and post a demo comment on an active writable ticket.
6. Choose your OCI profile and Connect for live data. Create/comment/apply/delete/withdraw controls perform real OCI writes in live mode; normal browsing is read-only.

Live Support tickets use the connected local API-key user in the home region. Creation accepts a title, description, severity, and optional support user group; include the affected service and region in the description. The group list comes from Oracle user validation; leaving it blank lets Oracle select an authorized group. Comments are available only when Oracle explicitly grants write permission on an active ticket. Resource Principal mode cannot access live technical tickets; its Support tickets view offers the synthetic Demo workspace.

Live discovery first lists service names in the tenancy home region. On the first connection for a profile, choose services before fetching limit definitions and values. Use Services to load to select individual services, entire groups, All, None, or Common infrastructure; enable Scan all subscribed regions there only when you need non-home-region limits. Grouping is a convenience heuristic, not an OCI category. Choices are stored per profile in this browser and applied automatically on later connections. Limit loading uses eight workers shared across selected service/region pairs. Stop scan keeps results already received and discards late responses; Refresh reloads only the selected services. Values arrive service by service. Availability loads when opening a resource and selecting a compartment. Quotas and requests load when their view opens. Full-tree usage scans and persistent caching are deferred.

**Troubleshooting**

No profiles: verify the local OCI config location and format, then restart. Authentication problems: check the API key, SDK profile values, key permissions, and supported auth mode. Missing resources: open Scan details; inaccessible compartments/services are reported separately from empty results. Support access can fail independently of Limits access. For CIMS access, complete Oracle support registration and ask the support administrator to grant the required privileges; modern Limits Increase API access is separate. For modern increase requests, the form loads OCI's required questions and submits to the selected limit's region. If OCI rejects the request, retain the request ID from Application logs for diagnosis.

A quota conflict means someone changed the policy. Copy your draft, close/reopen the policy, and reconcile before saving or deleting again. On an uncertain request/comment submission, refresh the relevant request or ticket list and inspect the outcome before starting another submission. Duplicate protection is in-memory per connection; it does not survive server restart, reconnect, or another browser session.

Reloading the page preserves the current workspace while the server remains running. Reconnecting or restarting the server starts a new workspace and resets demo changes. Live changes remain in OCI. There is no disk cache or persistent app state. Local runs bind only to loopback; container access should go through the private Load Balancer.

**Application logs**

Open Application logs from the sidebar or an error message. It polls once per second while open and places recent events first. INFO (default) records connection, discovery, scan, and operation progress; WARNING records failures. DEBUG is available for additional diagnostic events. The level applies to this app process across profiles and tabs; it does not enable OCI SDK HTTP logging. Clear removes the shared in-memory buffer. Up to 2,000 entries are retained, with no log files written. Restarting resets logs and the logging level. Credentials and submission bodies are omitted/redacted; sanitized Oracle errors include status, explanation, and request ID.

Support views load independently from the limit scan. Explicit rejected submissions (such as OCI 400) can be corrected and retried; uncertain outcomes remain protected from replay. If an SR fails, open logs and retain the error explanation and request ID for diagnosis. No test SR is sent to determine permissions.

**Development and checks**

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run python scripts/check_project.py .
```

The repository includes a structural checker for its local Python project contract. Automated tests use synthetic data and SDK mocks. Real tenancy and Support API verification depends on the account, permissions, and metadata returned by Oracle. No real support request is created by the test suite. With Node.js installed, run `node --test tests/test_scan_browser.cjs` for the browser-state race regressions (no network or browser required).


The requests view includes the dedicated Limits Increase API and CIMS LIMIT incidents, labeled by source. Regular support-account access and limit-request access can differ. An empty CIMS list does not mean the tenancy has no limit requests. Sources are read independently; any failure appears in scan details and logs. Modern requests support viewing details/activity and withdrawing an in-progress request. Review the title, full request OCID and active profile before confirming withdrawal; it applies to every item in the request. Use the Console link for comments. Modern requests list at the tenancy root across subscribed ready regions; CIMS incidents use the home region. Modern create, detail, and withdrawal calls use the selected limit or request region.

Expand Details on a log entry for formatted parameters and response metadata; expanded entries remain open during live updates. API log entries include method, host/path, parameters, item count and Oracle request ID for each actual SDK call, including each page. Identity values and page tokens appear as stable hash references to compare calls without recording raw identifiers. The quota policy page links directly to Oracle's compartment quota documentation.
