"""Run the GHCR entrypoints against synthetic registry and OCI responses."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "ghcr.io/example/limits:v1.0.0"
PUBLISH_ENV = """GHCR_IMAGE=ghcr.io/example/limits
GHCR_TAG=v1.0.0
GHCR_USERNAME=test-user
"""
DEPLOY_ENV = f"""OCI_IMAGE_REF={IMAGE}
OCI_CONTAINER_REGION=us-ashburn-1
OCI_CONTAINER_COMPARTMENT_OCID=ocid1.compartment.oc1..example
OCI_AVAILABILITY_DOMAIN=TEST:US-ASHBURN-AD-1
OCI_SUBNET_OCID=ocid1.subnet.oc1.iad.example
OCI_CONTAINER_INSTANCE_NSG_OCID=ocid1.networksecuritygroup.oc1.iad.example
OCI_LIMITS_ALLOWED_HOSTS=limits.example.test
OCI_LIMITS_REGION=us-phoenix-1
"""


@pytest.fixture
def commands(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("ENV_FILE", raising=False)
    monkeypatch.setenv("RUN_ENV_FILE", str(tmp_path / "settings"))
    monkeypatch.setenv("GHCR_TOKEN", "synthetic-token")
    monkeypatch.setenv("OCI_REDEPLOY", "false")

    def stub(name, body):
        path = tmp_path / name
        path.write_text("#!/usr/bin/env python3\n" + body)
        path.chmod(0o700)

    return tmp_path, stub


@pytest.mark.parametrize("failure", ["missing-token", "login", "push", None])
def test_publisher(commands, monkeypatch, failure):
    tmp, stub = commands
    (tmp / "settings").write_text(PUBLISH_ENV)
    monkeypatch.setenv("STUB_FAILURE", failure or "")
    monkeypatch.setenv("STUB_BUILD_MARKER", str(tmp / "build"))
    if failure == "missing-token":
        monkeypatch.delenv("GHCR_TOKEN")
    stub("docker", r"""
from pathlib import Path
import json
import os
import sys

args = sys.argv[1:]
assert "GHCR_TOKEN" not in os.environ
assert "synthetic-token" not in os.environ.values()
assert "synthetic-token" not in args
if args[0] == "login":
    assert args == ["login", "ghcr.io", "--username", "test-user", "--password-stdin"]
    assert sys.stdin.read() == "synthetic-token\n"
    sys.exit(os.environ["STUB_FAILURE"] == "login")
if args[:2] == ["buildx", "build"]:
    Path(os.environ["STUB_BUILD_MARKER"]).touch()
    assert args[args.index("--platform") + 1] == "linux/arm64"
    assert args[args.index("--tag") + 1] == "ghcr.io/example/limits:v1.0.0"
    assert args[args.index("--build-arg") + 1] == "OCI_LIMITS_BUILD_VERSION=v1.0.0"
    assert "--push" in args
    if os.environ["STUB_FAILURE"] == "push":
        sys.exit(1)
    Path(args[args.index("--metadata-file") + 1]).write_text(
        json.dumps({"containerimage.digest": "sha256:" + "a" * 64})
    )
""")
    result = subprocess.run(["run/publish-ghcr.sh"], capture_output=True, text=True, check=False)
    assert "synthetic-token" not in result.stdout + result.stderr
    assert (tmp / "build").exists() == (failure in {"push", None})
    assert (result.returncode == 0) == (failure is None)
    assert ("Published " + IMAGE in result.stdout) == (failure is None)
    if failure is None:
        assert "sha256:" + "a" * 64 in result.stdout


@pytest.mark.parametrize("failure", ["invalid-settings", "platform", None])
def test_public_deploy(commands, monkeypatch, failure):
    tmp, stub = commands
    (tmp / "settings").write_text(
        DEPLOY_ENV.replace(IMAGE, IMAGE.split(":")[0]) if failure == "invalid-settings" else DEPLOY_ENV
    )
    monkeypatch.setenv("STUB_ARCH", "amd64" if failure == "platform" else "arm64")
    monkeypatch.setenv("STUB_OCI_LOG", str(tmp / "oci-log"))
    stub("crane", """
from pathlib import Path
import json
import os
import sys

assert sys.argv[1:] == ["config", "--platform", "linux/arm64", "ghcr.io/example/limits:v1.0.0"]
assert "GHCR_TOKEN" not in os.environ
assert json.loads((Path(os.environ["DOCKER_CONFIG"]) / "config.json").read_text()) == {"auths": {}}
print(json.dumps({"os": "linux", "architecture": os.environ["STUB_ARCH"]}))
""")
    stub("oci", """
from pathlib import Path
import json
import os
import sys

args = sys.argv[1:]
assert "GHCR_TOKEN" not in os.environ
with Path(os.environ["STUB_OCI_LOG"]).open("a") as log:
    print(" ".join(args[:3]), file=log)
if args[:3] in (["network", "subnet", "get"], ["network", "nsg", "get"]):
    print("ocid1.vcn.oc1.iad.example")
elif args[:3] == ["container-instances", "container-instance", "list"]:
    print('{"data":{"items":[]}}')
elif args[:3] == ["container-instances", "container-instance", "create"]:
    container = json.loads(Path(args[args.index("--containers") + 1][7:]).read_text())[0]
    assert container["imageUrl"] == "ghcr.io/example/limits:v1.0.0"
    assert container["environmentVariables"] == {
        "OCI_LIMITS_ALLOWED_HOSTS": "limits.example.test",
        "OCI_LIMITS_REGION": "us-phoenix-1",
        "OCI_LIMITS_RESOURCE_PRINCIPAL": "true",
        "OCI_LIMITS_COOKIE_SECURE": "true",
    }
    vnic = json.loads(Path(args[args.index("--vnics") + 1][7:]).read_text())[0]
    assert vnic["isPublicIpAssigned"] is False
    print('{"data":{"id":"ocid1.computecontainerinstance.oc1.iad.example"}}')
elif args[:3] == ["container-instances", "container-instance", "get"]:
    print("ocid1.vnic.oc1.iad.example")
elif args[:3] == ["network", "vnic", "get"]:
    print("10.0.0.2")
else:
    raise SystemExit("Unexpected OCI command")
""")
    result = subprocess.run(
        ["run/deploy-oci-container.sh"], capture_output=True, text=True, check=False
    )
    assert (result.returncode == 0) == (failure is None), result.stderr
    log = tmp / "oci-log"
    if failure == "invalid-settings":
        assert not log.exists()
    else:
        assert ("container-instance create" in log.read_text()) == (failure is None)
    assert ("private IP: 10.0.0.2" in result.stdout) == (failure is None)
