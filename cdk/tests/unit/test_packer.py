import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "packer" / "ubuntu_2404_appinstall.sh"
AMI_JSON = ROOT / "packer" / "ami.json"


def test_packer_script_is_valid_bash():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


def test_packer_script_pins_versions_for_the_dashboard():
    s = SCRIPT.read_text()
    assert re.search(r"^ONYX_VERSION=v\d+\.\d+\.\d+$", s, re.M)
    assert re.search(r"^CODE_INTERPRETER_VERSION=\d+\.\d+\.\d+$", s, re.M)


def test_packer_uploads_files_before_running_the_script():
    doc = json.loads(AMI_JSON.read_text())
    provisioners = doc["provisioners"]
    # Packer's file provisioner needs the destination directory to exist already.
    assert provisioners[0]["type"] == "shell"
    assert provisioners[0]["inline"] == ["mkdir -p /tmp/onyx-files"]
    assert provisioners[1]["type"] == "file"
    assert provisioners[1]["source"] == "./packer/files/"
    assert provisioners[1]["destination"] == "/tmp/onyx-files"
    assert provisioners[2]["type"] == "shell"
    assert provisioners[2]["script"] == "./packer/ubuntu_2404_appinstall.sh"


def test_packer_builds_arm64_noble():
    builder = json.loads(AMI_JSON.read_text())["builders"][0]
    assert "ubuntu-noble-24.04-arm64" in builder["source_ami_filter"]["filters"]["name"]
    assert builder["instance_type"].startswith("m7g.")


def test_preinstall_runs_in_graviton_mode():
    # Without --use-graviton the shared preinstall installs amd64 AWS CLI and CloudWatch agent.
    assert re.search(r"^\./\$SCRIPT_PREINSTALL --use-graviton$", SCRIPT.read_text(), re.M)


def test_every_runtime_file_the_script_copies_exists():
    for rel in re.findall(r"cp /tmp/onyx-files/(\S+) ", SCRIPT.read_text()):
        assert (ROOT / "packer" / "files" / rel).is_file(), rel


def test_placeholders_in_sed_exist_in_compose_file():
    compose = (ROOT / "packer" / "files" / "docker-compose.yml").read_text()
    for name in re.findall(r"s/([A-Z_]+_PLACEHOLDER)/", SCRIPT.read_text()):
        assert name in compose, name


def test_placeholder_guard_passes_after_substitution():
    # Simulate the AMI build's sed and apply the script's own guard regex to the result.
    # (The first AMI build failed because a bare `grep PLACEHOLDER` matched a header comment.)
    s = SCRIPT.read_text()
    compose = (ROOT / "packer" / "files" / "docker-compose.yml").read_text()
    substituted = compose.replace("ONYX_VERSION_PLACEHOLDER", "v0.0.0").replace("CODE_INTERPRETER_VERSION_PLACEHOLDER", "0.0.0")
    m = re.search(r'grep -qE "([^"]+)" /opt/onyx/docker-compose.yml', s)
    assert m, "placeholder guard not found"
    assert re.search(m.group(1), compose), "guard must match the unsubstituted file"
    assert not re.search(m.group(1), substituted), "guard must not match after substitution"


def test_executor_prepull_fails_the_build_on_timeout():
    s = SCRIPT.read_text()
    guard = s.index('if [ "$ready" != true ]')
    assert "exit 1" in s[guard:guard + 300]
    assert guard < s.index("# post install steps")


def test_executor_image_pinned_consistently():
    compose = (ROOT / "packer" / "files" / "docker-compose.yml").read_text()
    assert "PYTHON_EXECUTOR_DOCKER_IMAGE=onyxdotapp/python-executor-sci:CODE_INTERPRETER_VERSION_PLACEHOLDER" in compose
    assert 'PYTHON_EXECUTOR_DOCKER_IMAGE=onyxdotapp/python-executor-sci:$CODE_INTERPRETER_VERSION' in SCRIPT.read_text()
