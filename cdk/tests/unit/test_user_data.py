import re
import subprocess
from pathlib import Path

UD = Path(__file__).resolve().parents[2] / "onyx" / "user_data.sh"

REQUIRED_ENV = [
    "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_REGION_NAME", "INSTANCE_ID", "ASG_APP_LOG_GROUP",
    "ONYX_SEED_BEDROCK_MODEL_ID",
    "AUTH_TYPE", "WEB_DOMAIN", "DOMAIN", "REQUIRE_EMAIL_VERIFICATION",
    "ENCRYPTION_KEY_SECRET", "USER_AUTH_SECRET",
    "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB",
    "DB_READONLY_USER", "DB_READONLY_PASSWORD",
    "REDIS_HOST", "REDIS_PORT",
    "OPENSEARCH_HOST", "OPENSEARCH_REST_API_PORT", "OPENSEARCH_USE_SSL", "OPENSEARCH_VERIFY_CERTS",
    "OPENSEARCH_AUTH_METHOD", "OPENSEARCH_AWS_REGION", "OPENSEARCH_AWS_SERVICE",
    "USING_AWS_MANAGED_OPENSEARCH", "OPENSEARCH_INDEX_NUM_SHARDS", "OPENSEARCH_INDEX_NUM_REPLICAS",
    "FILE_STORE_BACKEND", "S3_FILE_STORE_BUCKET_NAME", "S3_FILE_STORE_PREFIX",
    "SMTP_SERVER", "SMTP_PORT", "SMTP_USER", "SMTP_PASS", "SMTP_STARTTLS", "EMAIL_FROM",
    "MODEL_SERVER_HOST", "MODEL_SERVER_PORT", "INDEXING_MODEL_SERVER_HOST",
    "CODE_INTERPRETER_BASE_URL", "ENABLE_CRAFT",
    "DISABLE_TELEMETRY", "AUTO_LLM_CONFIG_URL", "DISPOSABLE_EMAIL_DOMAINS_URL",
    "LITELLM_LOCAL_MODEL_COST_MAP", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "ONYX_AIRGAPPED",
]


def _env_block():
    s = UD.read_text()
    start = s.index("cat <<EOF > /opt/onyx/.env")
    end = s.index("\nEOF\n", start)
    return s[start:end]


def _env_keys():
    return set(re.findall(r"^([A-Z_][A-Z0-9_]*)=", _env_block(), re.M))


def test_user_data_is_valid_bash_after_substitution():
    s = UD.read_text()
    s = re.sub(r"\$\{[A-Za-z][A-Za-z0-9:.]*\}", "DUMMY", s)
    subprocess.run(["bash", "-n"], input=s, text=True, check=True)


def test_no_braced_bash_variables_that_cloudformation_would_eat():
    # Every ${...} must be a CloudFormation reference (Param, Logical.Attr, or AWS::X),
    # never a bash variable. Bash variables use $NAME.
    for m in re.findall(r"\$\{([^}]*)\}", UD.read_text()):
        assert re.fullmatch(r"[A-Za-z][A-Za-z0-9]*(\.[A-Za-z0-9.]+)?|AWS::[A-Za-z]+", m), m


def test_env_file_contains_every_required_setting():
    missing = set(REQUIRED_ENV) - _env_keys()
    assert not missing, missing


def test_env_file_values_come_from_cloudformation_or_secrets():
    block = _env_block()
    assert "POSTGRES_HOST=${DbCluster.Endpoint.Address}" in block
    assert "REDIS_HOST=$REDIS_HOST" in block
    assert "REDIS_PORT=$REDIS_PORT" in block
    assert "OPENSEARCH_HOST=${OpenSearchServiceDomain.DomainEndpoint}" in block
    assert "S3_FILE_STORE_BUCKET_NAME=${AssetsBucketName}" in block
    assert "WEB_DOMAIN=https://${Hostname}" in block
    assert "POSTGRES_PASSWORD=$DB_PASSWORD" in block
    assert "OPENSEARCH_AUTH_METHOD=iam" in block
    assert "OPENSEARCH_INDEX_NUM_REPLICAS=0" in block


def test_env_file_is_root_only():
    s = UD.read_text()
    assert "umask 077" in s
    assert "chmod 600 /opt/onyx/.env" in s


def test_model_servers_must_be_healthy_before_signaling():
    # Search and indexing need the embedding servers; /api/health alone passes before they are up.
    s = UD.read_text()
    for name in ("onyx-inference_model_server-1", "onyx-indexing_model_server-1"):
        assert re.search(rf"wait_healthy {name} \d+", s), name
    assert s.index("wait_healthy onyx-inference_model_server-1") < s.index("exec -T api_server python /opt/onyx/seed_bedrock.py")
    assert "{{.State.Health.Status}}" in s


def test_bedrock_seed_runs_after_health_and_is_non_fatal():
    s = UD.read_text()
    seed = s.index("exec -T api_server python /opt/onyx/seed_bedrock.py")
    assert s.index("/api/health") < seed
    assert "WARNING" in s[seed:seed + 400]
    assert "cfn-signal --exit-code $success --stack ${AWS::StackName} --resource Asg --region ${AWS::Region}" in s


SECRET_VARS = ["DB_SECRET", "INSTANCE_SECRET", "DB_PASSWORD", "SMTP_PASS",
               "ENCRYPTION_KEY_SECRET", "USER_AUTH_SECRET", "DB_READONLY_PASSWORD"]


def test_no_tracing_and_no_secret_echo():
    s = UD.read_text()
    assert "set -x" not in s
    for line in s.splitlines():
        if re.match(r"\s*(echo|printf)\b", line):
            for v in SECRET_VARS:
                assert f"${v}" not in line, f"secret {v} appears on an output line: {line.strip()}"


def test_every_fetched_secret_is_required_before_use():
    s = UD.read_text()
    for v in ["DB_USERNAME", "DB_PASSWORD", "SMTP_USER", "SMTP_PASS",
              "ENCRYPTION_KEY_SECRET", "USER_AUTH_SECRET", "DB_READONLY_PASSWORD"]:
        assert re.search(rf'^require {v} "\${v}"$', s, re.M), v
    assert s.index("require DB_READONLY_PASSWORD") < s.index("cat <<EOF > /opt/onyx/.env")



def test_redis_endpoint_wait_placeholder_precedes_the_env_file():
    s = UD.read_text()
    assert s.count("# REDIS_ENDPOINT_WAIT\n") == 1
    assert s.index("# REDIS_ENDPOINT_WAIT") < s.index("cat <<EOF > /opt/onyx/.env")



def test_onyx_makes_no_outbound_calls_outside_aws_by_default():
    # Each line turns off a fetch Onyx v4.9.9 makes on its own (telemetry, GitHub model
    # config, disposable-email list, LiteLLM price map, Hugging Face Hub checks). Onyx reads
    # ONYX_AIRGAPPED as `.lower() == "true"`; it stops the recommended-models sync and the
    # remote model catalog lookup on raw.githubusercontent.com that v4.9.1 added.
    lines = set(_env_block().splitlines())
    for expected in (
        "DISABLE_TELEMETRY=true",
        "AUTO_LLM_CONFIG_URL=",
        "DISPOSABLE_EMAIL_DOMAINS_URL=",
        "LITELLM_LOCAL_MODEL_COST_MAP=True",
        "HF_HUB_OFFLINE=1",
        "TRANSFORMERS_OFFLINE=1",
        "ONYX_AIRGAPPED=true",
    ):
        assert expected in lines, expected


def test_user_data_curls_only_imds_and_loopback():
    s = UD.read_text()
    for url in re.findall(r"https?://[^\s\"')]+", s):
        if url.startswith(("http://169.254.169.254/", "http://127.0.0.1/", "http://127.0.0.1$path", "http://code-interpreter:")):
            continue
        # The remaining URLs are configuration values, not requests made by user data.
        assert url == "https://${Hostname}", url


def test_every_curl_and_wget_target_is_a_literal_imds_or_loopback_url():
    # The Marketplace scan flags a curl/wget whose target it cannot confirm is local
    # (for example `curl "$url"`), so every request must spell out its host.
    allowed = ("http://169.254.169.254/", "http://127.0.0.1/", "http://127.0.0.1$")
    for line in UD.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith(("#", "echo ")):
            continue
        if not re.search(r"(?<![\w-])(curl|wget)\s", line):
            continue
        urls = re.findall(r"https?://[^\s\"')]+", line)
        assert urls, f"curl/wget without a literal URL: {line!r}"
        for url in urls:
            assert url.startswith(allowed), f"non-local curl/wget target {url!r} in {line!r}"


# --- LLM Environment Variable Injection. Onyx streams every LitellmLLM.invoke call while
# injection is on, which takes a provider's rejection of a reasoning parameter past Onyx's
# retry ladder (on v4.9.0, thinking={"type": "disabled"} on Claude Sonnet 5.5 failed
# POST /api/search with HTTP 400). User data turns it off unless an admin set it.

ENV_INJECTION_EXEC = "exec -T api_server python - <<'PY'"


def _env_injection_script():
    s = UD.read_text()
    start = s.index(ENV_INJECTION_EXEC) + len(ENV_INJECTION_EXEC) + 1
    return s[start:s.index("\nPY\n", start)]


def test_env_injection_step_runs_after_the_seed_and_before_signaling():
    s = UD.read_text()
    step = s.index(ENV_INJECTION_EXEC)
    assert s.index("exec -T api_server python /opt/onyx/seed_bedrock.py") < step
    assert step < s.index("cfn-signal --exit-code $success")
    # Only once the stack is healthy, and non-fatal like the seed.
    assert s.rindex("if [ $success -eq 0 ]; then", 0, step) > s.index("seed_bedrock.py")
    assert "WARNING: could not turn off LLM Environment Variable Injection" in s[step:]


def test_env_injection_script_compiles_and_has_no_cloudformation_references():
    script = _env_injection_script()
    compile(script, "llm_env_injection", "exec")
    assert "${" not in script


def _run_env_injection_script(monkeypatch, stored):
    """Run the embedded script against stand-in onyx modules; return apply_patch calls."""
    import sys
    import types
    from contextlib import contextmanager

    calls = []

    class Overrides:
        def __init__(self, **kw):
            self.llm_custom_config_env_injection = kw.get("llm_custom_config_env_injection")

    @contextmanager
    def session():
        yield object()

    modules = {
        "onyx": {},
        "onyx.db": {},
        "onyx.db.engine": {},
        "onyx.db.engine.sql_engine": {
            "SqlEngine": types.SimpleNamespace(set_app_name=lambda n: None, init_engine=lambda **kw: None),
            "get_session_with_current_tenant": session,
        },
        "onyx.db.security_settings": {"load_overrides": lambda db: Overrides(llm_custom_config_env_injection=stored)},
        "onyx.server": {},
        "onyx.server.security": {},
        "onyx.server.security.models": {"SecuritySettingsOverrides": Overrides},
        "onyx.server.security.store": {"apply_patch": lambda patch, keys: calls.append((patch, keys))},
    }
    for name, attrs in modules.items():
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, m)
    exec(compile(_env_injection_script(), "llm_env_injection", "exec"), {"__name__": "__main__"})
    return calls


def test_env_injection_is_turned_off_when_no_admin_has_set_it(monkeypatch):
    calls = _run_env_injection_script(monkeypatch, stored=None)
    assert len(calls) == 1
    patch, keys = calls[0]
    assert patch.llm_custom_config_env_injection is False
    assert keys == {"llm_custom_config_env_injection"}


def test_env_injection_choice_made_by_an_admin_is_left_alone(monkeypatch):
    # user data runs on every instance replacement; an admin's explicit choice must survive it.
    assert _run_env_injection_script(monkeypatch, stored=True) == []
    assert _run_env_injection_script(monkeypatch, stored=False) == []
