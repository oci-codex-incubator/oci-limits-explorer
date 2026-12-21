#!/usr/bin/env bash
set +x
set -euo pipefail
unset GHCR_TOKEN
umask 077

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
env_file="${ENV_FILE:-${RUN_ENV_FILE:-${project_root}/run/.env}}"
if [[ -z "${RUN_ENV_FILE:-}${ENV_FILE:-}" && ! -f "${env_file}" && -f "${project_root}/.env" ]]; then
  env_file="${project_root}/.env"
fi
if [[ -f "${env_file}" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "${env_file}"
  set +a
  unset GHCR_TOKEN
else
  echo "Deployment env file missing. Copy run/.env.example for OCIR or run/.env.ghcr-deploy.example for GHCR." >&2
  exit 2
fi
container_region="${OCI_CONTAINER_REGION:-}"
container_compartment="${OCI_CONTAINER_COMPARTMENT_OCID:-}"
subnet_id="${OCI_SUBNET_OCID:-}"
instance_name="${OCI_CONTAINER_INSTANCE_NAME:-oci-limits-explorer}"
nsg_id="${OCI_CONTAINER_INSTANCE_NSG_OCID:-}"
image="${OCI_IMAGE_REF:-}"
resource_principal="${OCI_LIMITS_RESOURCE_PRINCIPAL:-true}"
workload_region="${OCI_LIMITS_REGION:-${container_region}}"
cookie_secure="${OCI_LIMITS_COOKIE_SECURE:-true}"
ocpus=1
memory_gb=6
allow_subnet_change=false
check_config=false
for argument in "$@"; do
  case "${argument}" in
    --allow-subnet-change) allow_subnet_change=true ;;
    --check-config) check_config=true ;;
    *) echo "Usage: $0 [--allow-subnet-change] [--check-config]" >&2; exit 2 ;;
  esac
done
case "${OCI_REDEPLOY:-false}" in
  [Tt][Rr][Uu][Ee]) redeploy=true ;;
  [Ff][Aa][Ll][Ss][Ee]) redeploy=false ;;
  *) echo "OCI_REDEPLOY must be true or false." >&2; exit 2 ;;
esac
if [[ "${allow_subnet_change}" == true && "${redeploy}" != true ]]; then
  echo "--allow-subnet-change requires OCI_REDEPLOY=true." >&2
  exit 2
fi

command -v python3 >/dev/null 2>&1 || { echo "Python 3 is required." >&2; exit 2; }
python3 - "${workload_region}" "${resource_principal}" "${cookie_secure}" <<'PY_CONFIG'
import os
import re
import sys


def require(name, pattern, description, value=None):
    if value is None:
        value = os.environ.get(name, "")
    if not re.fullmatch(pattern, value):
        raise SystemExit(f"{name} must be {description}.")


region, principal, secure_cookie = sys.argv[1:]
region_pattern = r"[a-z][a-z0-9-]*-[0-9]+"
require("OCI_CONTAINER_REGION", region_pattern, "an OCI region identifier")
require("OCI_LIMITS_REGION", region_pattern, "an OCI region identifier", region)
require("OCI_CONTAINER_COMPARTMENT_OCID", r"ocid1\.(compartment|tenancy)\.[a-z0-9]+\.\.[a-z0-9]+", "a compartment or tenancy OCID")
require("OCI_AVAILABILITY_DOMAIN", r"[A-Za-z0-9]+:[A-Za-z0-9-]+-AD-[1-9][0-9]*", "a full OCI availability domain name")
require("OCI_SUBNET_OCID", r"ocid1\.subnet\.[a-z0-9]+\.[a-z0-9-]+\.[a-z0-9]+", "a subnet OCID")
require("OCI_CONTAINER_INSTANCE_NSG_OCID", r"ocid1\.networksecuritygroup\.[a-z0-9]+\.[a-z0-9-]+\.[a-z0-9]+", "a network security group OCID")
host = r"(?:\*\.)?[a-zA-Z0-9][a-zA-Z0-9.-]*"
require("OCI_LIMITS_ALLOWED_HOSTS", rf"{host}(?:,{host})*", "comma-separated hostnames or IPv4 addresses without schemes, ports, or spaces")
require("OCI_LIMITS_RESOURCE_PRINCIPAL", r"(?i:true|false)", "true or false", principal)
require("OCI_LIMITS_COOKIE_SECURE", r"(?i:true|false)", "true or false", secure_cookie)

image_ref = os.environ.get("OCI_IMAGE_REF", "")
tag = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
if image_ref:
    require("OCI_IMAGE_REF", rf"ghcr\.io/[a-z0-9][a-z0-9_-]*/[a-z0-9]+(?:[._-][a-z0-9]+)*:{tag}", "a tagged ghcr.io/<owner>/<image>:<tag> reference")
    if image_ref.endswith(":latest"):
        raise SystemExit("OCI_IMAGE_REF must use a fixed release tag.")
else:
    require("OCI_REGISTRY_HOST", r"[a-zA-Z0-9.-]+", "an OCIR hostname without a scheme")
    require("OCI_REGISTRY_COMPARTMENT_ID", r"ocid1\.(compartment|tenancy)\.[a-z0-9]+\.\.[a-z0-9]+", "a compartment or tenancy OCID")
    require("OCI_REGISTRY_REPOSITORY", r"[a-zA-Z0-9._/-]+", "an OCIR repository name")
    require("OCI_IMAGE_TAG", tag, "a valid image tag of at most 128 characters")
    if registry_region := os.environ.get("OCI_REGISTRY_REGION"):
        require("OCI_REGISTRY_REGION", region_pattern, "an OCI region identifier", registry_region)
PY_CONFIG

if [[ "${check_config}" == true ]]; then
  echo "OCI deployment configuration is valid."
  exit 0
fi

command -v oci >/dev/null 2>&1 || { echo "OCI CLI is required." >&2; exit 2; }

oci_args=()
if [[ -n "${OCI_CONFIG_FILE:-}" ]]; then
  oci_args+=(--config-file "${OCI_CONFIG_FILE}")
fi
if [[ -n "${OCI_CLI_PROFILE:-}" && "${OCI_CLI_PROFILE}" != "DEFAULT" ]]; then
  oci_args+=(--profile "${OCI_CLI_PROFILE}")
fi
oci_cli() { oci "${oci_args[@]}" "$@"; }

# Validate the selected network before any create/delete.
subnet_vcn="$(oci_cli network subnet get --region "${container_region}" --subnet-id "${subnet_id}" --query 'data."vcn-id"' --raw-output)"
nsg_vcn="$(oci_cli network nsg get --region "${container_region}" --nsg-id "${nsg_id}" --query 'data."vcn-id"' --raw-output)"
if [[ "${subnet_vcn}" != ocid1.vcn.* || "${subnet_vcn}" != "${nsg_vcn}" ]]; then
  echo "OCI_SUBNET_OCID and OCI_CONTAINER_INSTANCE_NSG_OCID must belong to the same VCN." >&2
  exit 2
fi
if [[ -n "${image}" ]]; then
  command -v crane >/dev/null 2>&1 || { echo "crane is required to verify the public GHCR image." >&2; exit 2; }
  if ! (
    clean_config="$(mktemp -d)"
    trap 'rm -f "${clean_config}/config.json"; rmdir "${clean_config}"' EXIT
    printf '{"auths":{}}\n' > "${clean_config}/config.json"
    export DOCKER_CONFIG="${clean_config}"
    config="$(crane config --platform linux/arm64 "${image}")" || exit 1
    python3 -c 'import json, sys; config = json.load(sys.stdin); sys.exit((config.get("os"), config.get("architecture")) != ("linux", "arm64"))' <<<"${config}"
  ); then
    echo "OCI_IMAGE_REF must be anonymously pullable from GHCR and contain a linux/arm64 image." >&2
    exit 2
  fi
else
  registry_region="${OCI_REGISTRY_REGION:-${container_region}}"
  registry_compartment="${OCI_REGISTRY_COMPARTMENT_ID}"
  namespace="$(oci_cli os ns get --region "${registry_region}" --query data --raw-output)"
  image="${OCI_REGISTRY_HOST}/${namespace}/${OCI_REGISTRY_REPOSITORY}:${OCI_IMAGE_TAG}"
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
fi
echo "Deploying container image ${image}"

instances="$(oci_cli container-instances container-instance list \
  --region "${container_region}" --compartment-id "${container_compartment}" \
  --display-name "${instance_name}" --all)"
existing_id="$(python3 "${project_root}/scripts/oci_cli_json.py" instance "${instance_name}" <<<"${instances}")"

private_ip=""
if [[ -n "${existing_id}" ]]; then
  if [[ "${redeploy}" != "true" ]]; then
    echo "Container Instance ${existing_id} already exists for ${instance_name}."
    if [[ -n "${OCI_IMAGE_REF:-}" ]]; then
      existing_container="$(oci_cli container-instances container-instance get --region "${container_region}" \
        --container-instance-id "${existing_id}" --query 'data.containers[0]."container-id"' --raw-output)"
      existing_image="$(oci_cli container-instances container get --region "${container_region}" \
        --container-id "${existing_container}" --query 'data."image-url"' --raw-output)"
      if [[ "${existing_image}" != "${image}" ]]; then
        echo "The existing instance uses a different image."
      fi
    fi
    echo "Set OCI_REDEPLOY=true to replace it. A same-subnet replacement requests its current private IP."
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
fi

temp_dir="$(mktemp -d)"
trap 'rm -f "${temp_dir}/containers.json" "${temp_dir}/vnics.json" "${temp_dir}/shape-config.json" "${temp_dir}/create-response.json"; rmdir "${temp_dir}"' EXIT
python3 - "${temp_dir}/containers.json" "${image}" "${instance_name}" "${workload_region}" \
  "${OCI_LIMITS_ALLOWED_HOSTS}" "${resource_principal}" "${cookie_secure}" <<'PY'
import json
import sys

path, image, name, region, allowed_hosts, resource_principal, cookie_secure = sys.argv[1:]
environment = {
    "OCI_LIMITS_RESOURCE_PRINCIPAL": resource_principal.lower(),
    "OCI_LIMITS_REGION": region,
    "OCI_LIMITS_ALLOWED_HOSTS": allowed_hosts,
    "OCI_LIMITS_COOKIE_SECURE": cookie_secure.lower(),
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

if [[ -n "${existing_id}" ]]; then
  oci_cli container-instances container-instance delete \
    --region "${container_region}" --container-instance-id "${existing_id}" --force --wait-for-state SUCCEEDED
fi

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
