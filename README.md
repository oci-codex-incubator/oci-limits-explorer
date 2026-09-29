# OCI Limits Explorer

`oci-limits` is a first-pass, **non-production** local application for viewing OCI service limits, usage, quota policies, and limit-increase requests. It uses a local OCI API-key profile and runs one Python/FastAPI process with a browser UI. It is single-user, loopback-only, and has no database or hosted deployment.

## Features

- Browse limits in subscribed regions; scans default to the home region and can include other ready regions.
- Load resource availability on demand and edit existing tenancy-root quota policies with ETag checks.
- List requests across subscribed regions and filter by region; create Limits Increase requests in the selected limit's region. Details and withdrawal retain the request region. CIMS support incidents are listed separately.
- Try workflows in Demo mode; demo changes stay in memory.

Live create, edit, comment, and withdrawal actions change OCI resources. Review the active profile and request details before submitting. Ordinary tests use synthetic data and mocks; they do not write to a tenancy.

## Run locally

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/getting-started/installation/), and a browser.

```sh
uv sync --locked
uv run oci-limits
```

The app opens at `http://127.0.0.1:8765`. Start in Demo mode. Use `uv run oci-limits --no-browser --port 8766` to choose a port or suppress browser launch. Stop with Ctrl+C.

For live access, configure an OCI API-key profile in the standard OCI config file (`~/.oci/config`) outside the app, then select it in the UI. The app does not store credentials and does not support session-token or workload-identity profiles. See [Oracle SDK configuration](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/sdkconfig.htm).

The server must remain bound to loopback. Do not expose this first-pass application through a proxy, tunnel, or container. Security hardening and containerizing are future work.

## Development

```sh
uv run pytest
uv run ruff check .
uv run python scripts/check_project.py .
```

With Node.js, `node --test tests/test_scan_browser.cjs` runs browser-state regression checks. See [run instructions](run/README.md) for launcher settings and troubleshooting.

## Project documents

- [Architecture](ARCHITECTURE.md): components, data flow, and security boundary.
- [TODO](TODO.md): unfinished work, including hardening and containerizing.
- [Completed milestones](ROADMAP.md).
- [OCI API requirements](docs/requirements.md): operations, scopes, and access guidance.
- [Verification record](docs/verification.md): automated checks and live-validation results.
