# OCI Limits Explorer

- Python/FastAPI boundary: `src/oci_limits/app.py`. SDK boundary: `services/oci_gateway.py`. Synthetic adapter: `services/demo.py`. UI: `static/` and `templates/`.
- Use `uv sync`, `uv run pytest`, `uv run ruff check .`, and `uv run python scripts/check_project.py .`.
- Run locally with `uv run oci-limits --no-browser` (loopback only). OCI Container Instance deployment is configured through `run/`; keep it private behind the separately managed Load Balancer and account for Resource Principal permissions and the app's lack of user authentication.
- Keep credentials/configs/private keys out of source, tests, logs, and browser responses. Use synthetic fixtures. Browser text from OCI is untrusted.
- Normal scans are read-only. Do not create live support requests or quota changes as automated tests. Use demo or mocks.
- Preserve profile generation checks, CSRF checks, uncertain-write deduplication, unknown values, and quota ETags.
