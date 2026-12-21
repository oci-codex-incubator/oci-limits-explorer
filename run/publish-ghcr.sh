#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
env_file="${RUN_ENV_FILE:-${project_root}/run/.env.ghcr-publish}"
fail() { printf 'GHCR publish: %s\n' "$*" >&2; exit 2; }

# Capture the invoking shell's PAT without exporting it to any child process.
publish_token="${GHCR_TOKEN:-}"
export -n publish_token
unset GHCR_TOKEN
[[ -f "${env_file}" ]] || fail "copy run/.env.ghcr-publish.example to run/.env.ghcr-publish and configure it"
# shellcheck disable=SC1090
source "${env_file}"
unset GHCR_TOKEN

check_config=false
if [[ "${1:-}" == --check-config ]]; then
  check_config=true
  shift
fi
[[ "$#" -eq 0 ]] || fail "usage: $0 [--check-config]"
[[ "${GHCR_IMAGE:-}" =~ ^ghcr\.io/[a-z0-9][a-z0-9_-]*/[a-z0-9]+([._-][a-z0-9]+)*$ ]] ||
  fail "GHCR_IMAGE must be an untagged ghcr.io/<owner>/<image> reference"
[[ "${GHCR_TAG:-}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
  fail "GHCR_TAG must be an explicit version such as v1.0.0"
[[ "${GHCR_USERNAME:-}" =~ ^[a-zA-Z0-9]+(-[a-zA-Z0-9]+)*$ ]] ||
  fail "GHCR_USERNAME must be the GitHub account that owns the publishing PAT"

if [[ "${check_config}" == true ]]; then
  echo "GHCR publish configuration is valid."
  exit 0
fi

[[ -n "${publish_token}" ]] || fail "export GHCR_TOKEN with a GitHub classic PAT with write:packages"
command -v docker >/dev/null || fail "Docker is required"
command -v python3 >/dev/null || fail "Python 3 is required"
docker info >/dev/null || fail "start the Docker engine"
docker buildx inspect --bootstrap >/dev/null || fail "configure a working Docker Buildx builder"
printf '%s\n' "${publish_token}" |
  docker login ghcr.io --username "${GHCR_USERNAME}" --password-stdin ||
  fail "GitHub Container Registry rejected the login"
unset publish_token

metadata="$(mktemp)"
trap 'rm -f "${metadata}"' EXIT
image="${GHCR_IMAGE}:${GHCR_TAG}"
labels=(--label "org.opencontainers.image.source=https://github.com/oci-codex-incubator/oci-limits-explorer")
if command -v git >/dev/null && revision="$(git -C "${project_root}" rev-parse HEAD 2>/dev/null)" &&
    [[ -z "$(git -C "${project_root}" status --porcelain)" ]]; then
  labels+=(--label "org.opencontainers.image.revision=${revision}")
fi
docker buildx build --platform linux/arm64 \
  --build-arg "OCI_LIMITS_BUILD_VERSION=${GHCR_TAG}" "${labels[@]}" \
  --tag "${image}" --metadata-file "${metadata}" --push "${project_root}"
digest="$(python3 - "${metadata}" <<'PY'
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    digest = json.load(stream).get("containerimage.digest", "")
if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
    raise SystemExit("Buildx did not report the pushed image digest.")
print(digest)
PY
)"
printf 'Published %s\nDigest %s\n' "${image}" "${digest}"
