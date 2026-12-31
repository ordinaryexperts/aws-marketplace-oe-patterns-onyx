import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "packer" / "debian_13_appinstall.sh"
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
    assert provisioners[2]["script"] == "./packer/debian_13_appinstall.sh"


def test_packer_builds_arm64_debian_13():
    builder = json.loads(AMI_JSON.read_text())["builders"][0]
    assert builder["source_ami_filter"]["owners"] == ["136693071363"]
    assert builder["source_ami_filter"]["filters"]["name"] == "debian-13-arm64-*"
    assert builder["ssh_username"] == "admin"
    assert [m["device_name"] for m in builder["launch_block_device_mappings"]] == ["/dev/xvda"]
    assert builder["instance_type"].startswith("m7g.")


def test_packer_script_uses_the_shared_debian_13_scripts():
    s = SCRIPT.read_text()
    assert re.search(r"^set -euxo pipefail$", s, re.M)
    assert re.search(r"^SCRIPT_VERSION=1\.15\.0$", s, re.M)
    assert re.search(r"^SCRIPT_PREINSTALL=debian_13_preinstall\.sh$", s, re.M)
    assert re.search(r"^SCRIPT_POSTINSTALL=debian_13_postinstall\.sh$", s, re.M)
    assert "download.docker.com/linux/debian" in s
    assert "ubuntu" not in s.lower()
    # every download of a script that gets executed must fail on HTTP errors
    for line in re.findall(r"^curl .*SCRIPT_(?:PRE|POST)INSTALL.*$", s, re.M):
        assert re.match(r"curl -f", line), line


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


def test_qemu_is_purged_but_root_growth_tooling_stays():
    s = SCRIPT.read_text()
    m = re.search(r"^apt-get -y purge (.+)$", s, re.M)
    assert m, "qemu purge not found"
    purged = m.group(1).split()
    assert "qemu-utils" in purged
    for keep in ("cloud-init", "cloud-guest-utils"):
        assert keep not in purged, keep
    assert s.index(m.group(0)) < s.index("# post install steps")


def test_packer_pulls_every_compose_image_explicitly():
    # Every compose service is pull_policy: never, which `docker compose pull` skips, so the
    # build pulls each image named in the compose file and checks it is present.
    s = SCRIPT.read_text()
    assert "awk '$1 == \"image:\" {print $2}' /opt/onyx/docker-compose.yml" in s
    assert 'docker pull "$image"' in s
    assert 'docker image inspect "$image"' in s
    assert "docker-compose.yml pull" not in s


def test_packer_image_count_matches_compose_file():
    # The build fails unless it finds exactly this many distinct images; keep the two in step.
    import yaml
    doc = yaml.safe_load((ROOT / "packer" / "files" / "docker-compose.yml").read_text())
    images = {svc["image"] for svc in doc["services"].values()}
    assert re.search(rf'-ne {len(images)} \]', SCRIPT.read_text())
