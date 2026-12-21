#!/usr/bin/env bash
set -euo pipefail
umask 077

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
container_region="${OCI_CONTAINER_REGION:-}"
container_compartment="${OCI_CONTAINER_COMPARTMENT_OCID:-}"
subnet_id="${OCI_SUBNET_OCID:-}"
instance_name="${OCI_CONTAINER_INSTANCE_NAME:-oci-limits-explorer}"
nsg_id="${OCI_CONTAINER_INSTANCE_NSG_OCID:-}"
registry_region="${OCI_REGISTRY_REGION:-${container_region}}"
registry_compartment="${OCI_REGISTRY_COMPARTMENT_ID:-}"
ocpus=1
memory_gb=6
allow_subnet_change=false
case "${1:-}" in
  --allow-subnet-change) allow_subnet_change=true; shift ;;
esac
[[ "$#" -eq 0 ]] || { echo "Usage: $0 [--allow-subnet-change]" >&2; exit 2; }
case "${OCI_REDEPLOY:-false}" in
  [Tt][Rr][Uu][Ee]) redeploy=true ;;
  [Ff][Aa][Ll][Ss][Ee]) redeploy=false ;;
  *) echo "OCI_REDEPLOY must be true or false." >&2; exit 2 ;;
esac
if [[ "${allow_subnet_change}" == true && "${redeploy}" != true ]]; then
  echo "--allow-subnet-change requires OCI_REDEPLOY=true." >&2
  exit 2
fi

: "${container_region:?Set OCI_CONTAINER_REGION in run/.env}"
: "${container_compartment:?Set OCI_CONTAINER_COMPARTMENT_OCID in run/.env}"
: "${registry_region:?Set OCI_REGISTRY_REGION or use OCI_CONTAINER_REGION in run/.env}"
: "${registry_compartment:?Set OCI_REGISTRY_COMPARTMENT_ID in run/.env}"
: "${OCI_REGISTRY_HOST:?Set OCI_REGISTRY_HOST in run/.env}"
: "${OCI_REGISTRY_REPOSITORY:?Set OCI_REGISTRY_REPOSITORY in run/.env}"
: "${OCI_AVAILABILITY_DOMAIN:?Set OCI_AVAILABILITY_DOMAIN in run/.env}"
: "${subnet_id:?Set OCI_SUBNET_OCID in run/.env}"
: "${nsg_id:?Set OCI_CONTAINER_INSTANCE_NSG_OCID in run/.env}"
: "${OCI_IMAGE_TAG:?Set OCI_IMAGE_TAG in run/.env; deploy the exact image tag built earlier}"
: "${OCI_LIMITS_ALLOWED_HOSTS:?Set OCI_LIMITS_ALLOWED_HOSTS to the Load Balancer hostname}"

command -v oci >/dev/null 2>&1 || { echo "OCI CLI is required." >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required." >&2; exit 2; }
python3 - "${OCI_IMAGE_TAG}" "${ocpus}" "${memory_gb}" <<'PY'
import re
import sys

tag, ocpus, memory = sys.argv[1:]
if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag):
    raise SystemExit("OCI_IMAGE_TAG must be a valid OCI image tag (max 128 characters).")
try:
    if float(ocpus) <= 0 or float(memory) <= 0:
        raise ValueError
except ValueError:
    raise SystemExit("Container OCPU and memory settings must be positive numbers.") from None
PY

oci_args=()
if [[ -n "${OCI_CONFIG_FILE:-}" ]]; then
  oci_args+=(--config-file "${OCI_CONFIG_FILE}")
fi
if [[ -n "${OCI_CLI_PROFILE:-}" && "${OCI_CLI_PROFILE}" != "DEFAULT" ]]; then
  oci_args+=(--profile "${OCI_CLI_PROFILE}")
fi
oci_cli() { oci "${oci_args[@]}" "$@"; }

namespace="$(oci_cli os ns get --region "${registry_region}" --query data --raw-output)"
image="${OCI_REGISTRY_HOST}/${namespace}/${OCI_REGISTRY_REPOSITORY}:${OCI_IMAGE_TAG}"
echo "Deploying container image ${image}"

# Validate the selected existing network and private image repository before any create/delete.
subnet_vcn="$(oci_cli network subnet get --region "${container_region}" --subnet-id "${subnet_id}" --query 'data."vcn-id"' --raw-output)"
nsg_vcn="$(oci_cli network nsg get --region "${container_region}" --nsg-id "${nsg_id}" --query 'data."vcn-id"' --raw-output)"
if [[ "${subnet_vcn}" != ocid1.vcn.* || "${subnet_vcn}" != "${nsg_vcn}" ]]; then
  echo "OCI_SUBNET_OCID and OCI_CONTAINER_INSTANCE_NSG_OCID must belong to the same VCN." >&2
  exit 2
fi
repositories="$(oci_cli artifacts container repository list \
  --region "${registry_region}" \
  --compartment-id "${registry_compartment}" \
  --display-name "${OCI_REGISTRY_REPOSITORY}" \
  --all)"
repo_state="$(python3 "${project_root}/scripts/oci_cli_json.py" repository "${OCI_REGISTRY_REPOSITORY}" <<<"${repositories}")"
repo_id="${repo_state%%|*}"
[[ -n "${repo_id}" ]] || { echo "Private OCIR repository not found; run ./run/build-container.sh first." >&2; exit 2; }
[[ "${repo_state#*|}" != "true" ]] || { echo "The configured OCIR repository is public; use a private repository." >&2; exit 2; }
images="$(oci_cli artifacts container image list \
  --region "${registry_region}" --compartment-id "${registry_compartment}" \
  --repository-id "${repo_id}" --image-version "${OCI_IMAGE_TAG}" --all)"
image_count="$(python3 "${project_root}/scripts/oci_cli_json.py" count <<<"${images}")"
[[ "${image_count}" -gt 0 ]] || { echo "Image tag ${OCI_IMAGE_TAG} was not found in the private repository; build and push it first." >&2; exit 2; }

instances="$(oci_cli container-instances container-instance list \
  --region "${container_region}" --compartment-id "${container_compartment}" \
  --display-name "${instance_name}" --all)"
existing_id="$(python3 "${project_root}/scripts/oci_cli_json.py" instance "${instance_name}" <<<"${instances}")"

private_ip=""
if [[ -n "${existing_id}" ]]; then
  if [[ "${redeploy}" != "true" ]]; then
    echo "Container Instance ${existing_id} already exists for ${instance_name}."
    echo "Set OCI_REDEPLOY=true to replace it. The script preserves its private IP for the separately managed Load Balancer backend."
    exit 0
  fi
  instance_details="$(oci_cli container-instances container-instance get --region "${container_region}" --container-instance-id "${existing_id}" --output json)"
  vnic_id="$(python3 - "${instance_details}" "${instance_name}" "${container_compartment}" <<'PY'
import json
import sys

data = json.loads(sys.argv[1]).get("data", {})
if data.get("displayName", data.get("display-name")) != sys.argv[2]:
    raise SystemExit("Existing Container Instance name does not match; refusing to replace it.")
if data.get("compartmentId", data.get("compartment-id")) != sys.argv[3]:
    raise SystemExit("Existing Container Instance compartment does not match; refusing to replace it.")
for vnic in data.get("vnics", []):
    if isinstance(vnic, dict):
        value = vnic.get("vnicId") or vnic.get("vnic-id") or vnic.get("vnic_id")
        if value:
            print(value)
            break
else:
    raise SystemExit("No VNIC is present on the existing Container Instance.")
PY
  )"
  [[ -n "${vnic_id}" ]] || { echo "Could not read the existing VNIC; refusing to delete the instance." >&2; exit 1; }
  vnic_details="$(oci_cli network vnic get --region "${container_region}" --vnic-id "${vnic_id}" --output json)"
  vnic_state="$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]).get("data",{}); print((d.get("privateIp") or d.get("private-ip") or d.get("private_ip") or "")+"|"+(d.get("subnetId") or d.get("subnet-id") or d.get("subnet_id") or ""))' "${vnic_details}")"
  private_ip="${vnic_state%%|*}"
  existing_subnet="${vnic_state#*|}"
  [[ -n "${private_ip}" && -n "${existing_subnet}" ]] || {
    echo "Could not confirm the existing VNIC's subnet and private IP." >&2
    exit 1
  }
  if [[ "${existing_subnet}" == "${subnet_id}" ]]; then
    echo "Reusing Container Instance private IP ${private_ip}"
  elif [[ "${allow_subnet_change}" == true ]]; then
    private_ip=""
    echo "Moving Container Instance to the configured subnet with an OCI-assigned private IP."
  else
    echo "The configured subnet differs from the existing subnet. Use --allow-subnet-change to replace the instance and allocate a new private IP." >&2
    exit 1
  fi
  oci_cli container-instances container-instance delete \
    --region "${container_region}" --container-instance-id "${existing_id}" --force --wait-for-state SUCCEEDED
fi

temp_dir="$(mktemp -d)"
trap 'rm -f "${temp_dir}/containers.json" "${temp_dir}/vnics.json" "${temp_dir}/shape-config.json" "${temp_dir}/create-response.json"; rmdir "${temp_dir}"' EXIT
python3 - "${temp_dir}/containers.json" "${image}" "${instance_name}" "${container_region}" "${OCI_LIMITS_ALLOWED_HOSTS}" <<'PY'
import json
import sys

path, image, name, region, allowed_hosts = sys.argv[1:]
environment = {
    "OCI_LIMITS_RESOURCE_PRINCIPAL": "true",
    "OCI_LIMITS_REGION": region,
    "OCI_LIMITS_ALLOWED_HOSTS": allowed_hosts,
    "OCI_LIMITS_COOKIE_SECURE": "true",
    "OCI_LIMITS_PORT": "8000",
}
with open(path, "w", encoding="utf-8") as output:
    json.dump([{"displayName": name, "imageUrl": image, "environmentVariables": environment}], output)
PY
python3 - "${temp_dir}/vnics.json" "${subnet_id}" "${nsg_id}" "${private_ip}" <<'PY'
import json
import sys

path, subnet, nsg, private_ip = sys.argv[1:]
vnic = {"subnetId": subnet, "nsgIds": [nsg], "isPublicIpAssigned": False}
if private_ip:
    vnic["privateIp"] = private_ip
with open(path, "w", encoding="utf-8") as output:
    json.dump([vnic], output)
PY
printf '{"ocpus":%s,"memoryInGBs":%s}' "${ocpus}" "${memory_gb}" > "${temp_dir}/shape-config.json"

oci_cli container-instances container-instance create \
  --region "${container_region}" \
  --compartment-id "${container_compartment}" \
  --availability-domain "${OCI_AVAILABILITY_DOMAIN}" \
  --display-name "${instance_name}" \
  --shape CI.Standard.A1.Flex \
  --shape-config "file://${temp_dir}/shape-config.json" \
  --containers "file://${temp_dir}/containers.json" \
  --vnics "file://${temp_dir}/vnics.json" \
  --wait-for-state SUCCEEDED > "${temp_dir}/create-response.json"
create_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8"))["data"]["id"])' "${temp_dir}/create-response.json")"
instance_id="${create_id}"
if [[ "${create_id}" == ocid1.computecontainerworkrequest.* ]]; then
  instance_id="$(oci_cli container-instances work-request get --region "${container_region}" --work-request-id "${create_id}" --query 'data.resources[0].identifier' --raw-output 2>/dev/null || true)"
fi
[[ -n "${instance_id}" && "${instance_id}" != "None" ]] || { echo "Could not resolve the new Container Instance OCID." >&2; exit 1; }
echo "Container Instance ID: ${instance_id}"
vnic_id="$(oci_cli container-instances container-instance get --region "${container_region}" \
  --container-instance-id "${instance_id}" --query 'data.vnics[0]."vnic-id"' --raw-output)"
private_ip="$(oci_cli network vnic get --region "${container_region}" --vnic-id "${vnic_id}" \
  --query 'data."private-ip"' --raw-output)"
[[ -n "${private_ip}" && "${private_ip}" != "None" ]] || { echo "OCI did not return the new VNIC's private IP." >&2; exit 1; }
echo "Container Instance private IP: ${private_ip}"
echo "The Container Instance has no public IP. Configure or verify the separately managed Load Balancer backend on TCP 8000."
