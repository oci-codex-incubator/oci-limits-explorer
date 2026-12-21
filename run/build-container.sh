#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
env_file="${ENV_FILE:-${RUN_ENV_FILE:-${project_root}/run/.env}}"
if [[ ! -f "${env_file}" && -f "${project_root}/.env" ]]; then
  env_file="${project_root}/.env"
fi
if [[ -f "${env_file}" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "${env_file}"
  set +a
else
  echo "No env file found; copy run/.env.example to run/.env." >&2
  exit 2
fi

: "${OCI_CONTAINER_REGION:?Set OCI_CONTAINER_REGION in run/.env}"
: "${OCI_REGISTRY_HOST:?Set OCI_REGISTRY_HOST in run/.env}"
: "${OCI_REGISTRY_COMPARTMENT_ID:?Set OCI_REGISTRY_COMPARTMENT_ID in run/.env}"
: "${OCI_REGISTRY_REPOSITORY:?Set OCI_REGISTRY_REPOSITORY in run/.env}"
: "${OCI_IMAGE_TAG:?Set OCI_IMAGE_TAG in run/.env; use an explicit release tag}"

command -v oci >/dev/null 2>&1 || { echo "OCI CLI is required." >&2; exit 2; }
command -v docker >/dev/null 2>&1 || { echo "Docker CLI is required." >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required." >&2; exit 2; }
python3 - "${OCI_IMAGE_TAG}" <<'PY'
import re
import sys

if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", sys.argv[1]):
    raise SystemExit("OCI_IMAGE_TAG must be a valid OCI image tag (max 128 characters).")
PY

oci_args=()
if [[ -n "${OCI_CONFIG_FILE:-}" ]]; then
  oci_args+=(--config-file "${OCI_CONFIG_FILE}")
fi
if [[ -n "${OCI_CLI_PROFILE:-}" && "${OCI_CLI_PROFILE}" != "DEFAULT" ]]; then
  oci_args+=(--profile "${OCI_CLI_PROFILE}")
fi

registry_region="${OCI_REGISTRY_REGION:-${OCI_CONTAINER_REGION}}"
namespace="$(oci "${oci_args[@]}" os ns get --region "${registry_region}" --query data --raw-output)"
image="${OCI_REGISTRY_HOST}/${namespace}/${OCI_REGISTRY_REPOSITORY}:${OCI_IMAGE_TAG}"
repositories="$(oci "${oci_args[@]}" artifacts container repository list \
  --region "${registry_region}" \
  --compartment-id "${OCI_REGISTRY_COMPARTMENT_ID}" \
  --display-name "${OCI_REGISTRY_REPOSITORY}" \
  --all)"
repo_state="$(python3 "${project_root}/scripts/oci_cli_json.py" repository "${OCI_REGISTRY_REPOSITORY}" <<<"${repositories}")"
repo_id="${repo_state%%|*}"
repo_public="${repo_state#*|}"
if [[ -z "${repo_id}" ]]; then
  oci "${oci_args[@]}" artifacts container repository create \
    --region "${registry_region}" \
    --compartment-id "${OCI_REGISTRY_COMPARTMENT_ID}" \
    --display-name "${OCI_REGISTRY_REPOSITORY}" \
    --wait-for-state AVAILABLE >/dev/null
elif [[ "${repo_public}" == "true" ]]; then
  echo "The existing repository is public; use a private OCIR repository." >&2
  exit 2
fi

echo "Building ${image}"
docker build --build-arg "OCI_LIMITS_BUILD_VERSION=${OCI_IMAGE_TAG}" --tag "${image}" "${project_root}"
echo "Pushing ${image}"
docker push "${image}"
digest="$(docker image inspect --format '{{index .RepoDigests 0}}' "${image}" 2>/dev/null || true)"
echo "OCI_CONTAINER_IMAGE=${image}"
if [[ -n "${digest}" ]]; then
  echo "Pushed image digest: ${digest}"
fi
