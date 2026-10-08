"""Local checker for the documented OCI Python skill contract."""

import sys
import tomllib
from pathlib import Path

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
required = [
    ".gitignore",
    ".oci-project.yml",
    "AGENTS.md",
    "README.md",
    "pyproject.toml",
    "uv.lock",
    "run/.env.example",
    "run/README.md",
    "run/local.sh",
    "docs/architecture.md",
    "docs/requirements.md",
    "src/oci_limits/app.py",
    "src/oci_limits/static/app.js",
    "tests/test_app.py",
]
errors = [f"Missing {p}" for p in required if not (root / p).is_file()]
config = tomllib.loads((root / "pyproject.toml").read_text())
if "dev" not in config.get("dependency-groups", {}):
    errors.append("Missing dev dependency group")
manifest = (root / ".oci-project.yml").read_text()
for entry in ["standard_version: 1", "format: fastapi-js"]:
    if entry not in manifest:
        errors.append(f"Manifest requires {entry}")
if "deployment: local" not in manifest and "deployment: container" not in manifest:
    errors.append("Manifest requires deployment: local or deployment: container")
if "deployment: container" in manifest:
    container_paths = [
        "Dockerfile",
        ".dockerignore",
        "run/.env.example",
        "run/build-container.sh",
        "run/deploy-oci-container.sh",
    ]
    errors.extend(f"Missing {p}" for p in container_paths if not (root / p).is_file())
for p in required:
    file = root / p
    if file.is_file() and "__PROJECT_" in file.read_text():
        errors.append(f"Unreplaced template placeholder in {p}")
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
print("OCI project contract: passed")
