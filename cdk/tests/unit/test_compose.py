import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "packer" / "files" / "docker-compose.yml"
USER_DATA = ROOT / "cdk" / "onyx" / "user_data.sh"

EXPECTED_SERVICES = {
    "api_server", "background", "web_server",
    "inference_model_server", "indexing_model_server",
    "nginx", "code-interpreter",
}


def _doc():
    return yaml.safe_load(COMPOSE.read_text())


def test_exactly_the_seven_onyx_app_services():
    assert set(_doc()["services"]) == EXPECTED_SERVICES


def test_image_tags_are_build_time_placeholders():
    s = _doc()["services"]
    assert s["api_server"]["image"] == "onyxdotapp/onyx-backend:ONYX_VERSION_PLACEHOLDER"
    assert s["background"]["image"] == "onyxdotapp/onyx-backend:ONYX_VERSION_PLACEHOLDER"
    assert s["web_server"]["image"] == "onyxdotapp/onyx-web-server:ONYX_VERSION_PLACEHOLDER"
    assert s["inference_model_server"]["image"] == "onyxdotapp/onyx-model-server:ONYX_VERSION_PLACEHOLDER"
    assert s["indexing_model_server"]["image"] == "onyxdotapp/onyx-model-server:ONYX_VERSION_PLACEHOLDER"
    assert s["code-interpreter"]["image"] == "onyxdotapp/code-interpreter:CODE_INTERPRETER_VERSION_PLACEHOLDER"
    assert "latest" not in COMPOSE.read_text()


def test_every_service_ships_logs_to_cloudwatch():
    for name, svc in _doc()["services"].items():
        assert svc["logging"]["driver"] == "awslogs", name
        opts = svc["logging"]["options"]
        assert opts["awslogs-group"] == "${ASG_APP_LOG_GROUP}", name
        assert opts["tag"] == "${INSTANCE_ID}-{{.Name}}", name
        assert opts["awslogs-create-group"] == "false", name
        assert opts["mode"] == "non-blocking", name


def test_every_service_reads_the_generated_env_file():
    for name, svc in _doc()["services"].items():
        assert svc["env_file"] == ["/opt/onyx/.env"], name


def test_nginx_is_the_only_published_port():
    s = _doc()["services"]
    assert s["nginx"]["ports"] == ["80:80"]
    for name, svc in s.items():
        if name != "nginx":
            assert "ports" not in svc, name


def test_seed_script_is_mounted_read_only_into_api_server():
    assert "/opt/onyx/seed_bedrock.py:/opt/onyx/seed_bedrock.py:ro" in _doc()["services"]["api_server"]["volumes"]


def test_indexing_model_server_is_indexing_only():
    assert "INDEXING_ONLY=True" in _doc()["services"]["indexing_model_server"]["environment"]


def _env_heredoc():
    s = USER_DATA.read_text()
    start = s.index("cat <<EOF > /opt/onyx/.env")
    end = s.index("\nEOF\n", start)
    return s[start:end]


def test_compose_interpolation_variables_are_written_by_user_data():
    referenced = set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)(?::?[-?+][^}]*)?\}", COMPOSE.read_text()))
    written = set(re.findall(r"^([A-Z_][A-Z0-9_]*)=", _env_heredoc(), re.M))
    assert referenced, "compose file should interpolate at least AWS_REGION"
    assert referenced <= written, referenced - written



NGINX_TEMPLATE = ROOT / "packer" / "files" / "nginx" / "app.conf.template"
NGINX_RUN = ROOT / "packer" / "files" / "nginx" / "run-nginx.sh"


def test_nginx_template_variables_match_envsubst_allowlist():
    # envsubst only substitutes the names in run-nginx.sh's quoted list; any other ${VAR}
    # in the template would reach nginx literally and fail config parsing.
    in_template = set(re.findall(r"\$\{([A-Z_][A-Z0-9_]*)\}", NGINX_TEMPLATE.read_text()))
    m = re.search(r"envsubst '([^']*)'", NGINX_RUN.read_text())
    assert m, "envsubst allowlist not found in run-nginx.sh"
    allowed = set(re.findall(r"\$([A-Z_][A-Z0-9_]*)", m.group(1)))
    assert in_template == allowed, (in_template ^ allowed)
    for name in allowed:
        assert f'export {name}="${{{name}:-' in NGINX_RUN.read_text(), f"{name} has no default in run-nginx.sh"


def test_no_service_pulls_images_at_boot():
    # Images are baked into the AMI; a pull at boot would contact a registry outside AWS.
    for name, svc in _doc()["services"].items():
        assert svc.get("pull_policy") == "never", name


def test_release_notes_host_resolves_to_loopback_in_api_server():
    # Onyx v4.9.9 has no setting for the release-notes fetch from raw.githubusercontent.com.
    assert _doc()["services"]["api_server"]["extra_hosts"] == ["raw.githubusercontent.com:127.0.0.1"]
