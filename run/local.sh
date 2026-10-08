#!/usr/bin/env sh
set -eu
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root_dir=$(CDPATH= cd -- "$script_dir/.." && pwd)
env_file=${ENV_FILE:-${RUN_ENV_FILE:-"$script_dir/.env"}}
[ -f "$env_file" ] || env_file="$root_dir/.env"
fail() { printf '%s\n' "Configuration error: $*" >&2; exit 2; }
[ -f "$env_file" ] || fail "missing $env_file; copy run/.env.example to run/.env"
command -v uv >/dev/null 2>&1 || fail "uv is required"
# shellcheck disable=SC1090
set -a
. "$env_file"
set +a
# Resource Principal is configured by the OCI container image/deployment only.
unset OCI_LIMITS_RESOURCE_PRINCIPAL
cd "$root_dir"
exec uv run oci-limits "$@"
