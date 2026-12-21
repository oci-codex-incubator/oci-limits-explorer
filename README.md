# OCI Limits Explorer

`oci-limits` is a first-pass OCI application for viewing service limits, usage, quota policies, and limit-increase requests. It runs as a single-process FastAPI web app locally or in an OCI Container Instance. Local runs use an OCI API-key profile; container runs can use Resource Principal authentication.

## Features

- Browse limits in subscribed regions; scans default to the home region and can include other ready regions.
- Load resource availability on demand. List quota policies at the tenancy root or across accessible compartments, create policies in a selected compartment through the home region, and edit or delete existing policies with ETag checks and statement guidance. Editing supports up to 100 statements per policy.
- List requests across subscribed regions and filter by region; create Limits Increase requests in the selected limit's region. Details and withdrawal retain the request region. CIMS support incidents are listed separately.
- Use **Support tickets** with the connected local OCI API-key profile to browse technical incidents, review and create requests, and post comments where Oracle grants write permission. Oracle support registration and user-group privileges are required. Demo mode retains synthetic tickets and simulated writes.
- Live technical ticket creation accepts title, description, severity, and an optional support user group (Oracle selects an authorized group when omitted). Include the affected service and region in the description. For users in a non-default identity domain, set `domain_id` in the OCI profile or configure `OCI_SUPPORT_DOMAIN_ID` locally; profile-specific `domain_id` takes precedence. Resource Principal authentication cannot act as a support user.
- Try workflows in Demo mode; demo changes stay in memory.

Live create, edit, delete, comment, and withdrawal actions change OCI resources. Review the active profile and request details before submitting. Ordinary tests use synthetic data and mocks; they do not write to a tenancy.

## Run locally

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/getting-started/installation/), and a browser.

```sh
uv sync --locked
uv run oci-limits
```

The app opens at `http://127.0.0.1:8765`. Start in Demo mode. Use `uv run oci-limits --no-browser --port 8766` to choose a port or suppress browser launch. Stop with Ctrl+C.

For live local access, configure an OCI API-key profile in `~/.oci/config` outside the app, then select it in the UI. Container deployment and Resource Principal setup are described in [run instructions](run/README.md).

## Run the published image

The planned release is `ghcr.io/oci-codex-incubator/oci-limits-explorer:v1.0.0`. Publication and anonymous access verification are pending. Once the release is public, run it locally and open `http://127.0.0.1:8000` to try Demo mode.

```sh
docker run --rm --platform linux/arm64 -p 127.0.0.1:8000:8000 ghcr.io/oci-codex-incubator/oci-limits-explorer:v1.0.0
```

In OCI Console, open **Container Instances → Create container instance**. Choose `CI.Standard.A1.Flex`, an existing private subnet with NAT egress, and an NSG that permits port 8000 from your private Load Balancer. Choose **External registry**, enter the image reference above, and select **None** for registry credentials. Set `OCI_LIMITS_RESOURCE_PRINCIPAL=true`, `OCI_LIMITS_REGION` to your workload region, `OCI_LIMITS_ALLOWED_HOSTS` to the allowed hostnames, and `OCI_LIMITS_COOKIE_SECURE=true` for TLS. Verify HTTP `/health` on port 8000 from the private network. [GHCR publishing and scripted deployment](run/README.md#deploy-a-public-ghcr-image)

## Development

```sh
uv run pytest
uv run ruff check .
uv run python scripts/check_project.py .
```

With Node.js, `node --test tests/test_scan_browser.cjs` runs browser-state regression checks. See [run instructions](run/README.md) for launcher settings and troubleshooting.

## Project documents

- [Architecture](ARCHITECTURE.md): components, data flow, and security boundary.
- [Deployment architecture](docs/architecture.md): container networking and runtime configuration.
- [Planning index](PLAN.md): links to the current project documents.
- [TODO](TODO.md): remaining authorization, hardening, and deployment validation.
- [Completed milestones](ROADMAP.md).
- [OCI API requirements](docs/requirements.md): operations, scopes, and access guidance.
- [Verification record](docs/verification.md): automated checks and live-validation results.
