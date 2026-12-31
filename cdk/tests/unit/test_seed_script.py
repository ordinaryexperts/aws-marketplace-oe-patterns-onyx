import importlib.util
import py_compile
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "packer" / "files" / "seed_bedrock.py"


def test_seed_script_compiles(tmp_path):
    py_compile.compile(str(SEED), cfile=str(tmp_path / "seed.pyc"), doraise=True)


def test_seed_script_reads_region_and_model_from_env():
    s = SEED.read_text()
    assert 'os.environ["AWS_REGION_NAME"]' in s
    assert 'os.environ["ONYX_SEED_BEDROCK_MODEL_ID"]' in s


def test_seed_script_documents_its_upstream_dependencies():
    s = SEED.read_text()
    for name in ("upsert_llm_provider", "update_default_provider",
                 "LLMProviderUpsertRequest", "ModelConfigurationUpsertRequest",
                 "get_session_with_current_tenant", "SqlEngine.init_engine", "SqlEngine.set_app_name"):
        assert name in s, name


# --- Behaviour tests. Onyx is not installable in the devenv, so stand-in modules stub the
# upstream imports and boto3; the script's own logic (idempotency, discovery filtering,
# request fields, call order) is exercised for real.

class _Provider:
    def __init__(self, id, name, provider, models):
        self.id, self.name, self.provider, self.is_public = id, name, provider, True
        self.model_configurations = [types.SimpleNamespace(name=m) for m in models]


class _FakeSession:
    def __init__(self, providers):
        self.providers = providers

    def scalars(self, _stmt):
        return iter(self.providers)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class _Req:
    def __init__(self, **kw):
        self.__dict__.update(kw)


US_PROFILES = [
    {"inferenceProfileId": "us.anthropic.claude-sonnet-5-5", "inferenceProfileName": "US Anthropic Claude Sonnet 5.5", "status": "ACTIVE"},
    {"inferenceProfileId": "us.anthropic.claude-opus-5-5", "inferenceProfileName": "US Anthropic Claude Opus 5.5", "status": "ACTIVE"},
    {"inferenceProfileId": "us.anthropic.claude-haiku-4-5-20251001-v1:0", "inferenceProfileName": "US Claude Haiku 4.5", "status": "ACTIVE"},
    {"inferenceProfileId": "us.anthropic.claude-3-5-sonnet-20241022-v2:0", "inferenceProfileName": "US Claude 3.5 Sonnet", "status": "ACTIVE"},  # old generation
    {"inferenceProfileId": "eu.anthropic.claude-sonnet-5-5", "inferenceProfileName": "EU Anthropic Claude Sonnet 5.5", "status": "ACTIVE"},   # other geography
    {"inferenceProfileId": "global.anthropic.claude-sonnet-5-5", "inferenceProfileName": "Global Claude Sonnet 5.5", "status": "ACTIVE"},     # other geography
    {"inferenceProfileId": "us.meta.llama4-maverick-17b-instruct-v1:0", "inferenceProfileName": "US Llama 4", "status": "ACTIVE"},           # not Claude
    {"inferenceProfileId": "us.anthropic.claude-sonnet-4-6", "inferenceProfileName": "US Anthropic Claude Sonnet 4.6", "status": "INACTIVE"}, # inactive
]


@pytest.fixture
def seed_module(monkeypatch):
    """Load seed_bedrock.py against fake onyx/sqlalchemy/boto3 modules; restore sys.modules after."""
    saved = dict(sys.modules)
    calls = []

    def install(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        sys.modules[name] = m

    def load(providers, profiles=US_PROFILES, boto_error=None):
        for pkg in ("onyx", "onyx.db", "onyx.db.engine", "onyx.server", "onyx.server.manage", "onyx.server.manage.llm"):
            sys.modules[pkg] = types.ModuleType(pkg)
        install("sqlalchemy", select=lambda *_: "stmt")
        install("onyx.db.engine.sql_engine",
                SqlEngine=types.SimpleNamespace(
                    set_app_name=lambda name: calls.append(("set_app_name", name)),
                    init_engine=lambda **kw: calls.append(("init_engine", kw))),
                get_session_with_current_tenant=lambda: _FakeSession(providers))
        install("onyx.db.llm",
                upsert_llm_provider=lambda req, _s: (calls.append(("upsert", req)), types.SimpleNamespace(id=42))[1],
                update_default_provider=lambda pid, model, _s: calls.append(("default", pid, model)))
        install("onyx.db.models", LLMProvider=object)
        install("onyx.server.manage.llm.models", LLMProviderUpsertRequest=_Req, ModelConfigurationUpsertRequest=_Req)

        class _Bedrock:
            def list_inference_profiles(self, **kw):
                calls.append(("list_inference_profiles", kw))
                if boto_error:
                    raise boto_error
                return {"inferenceProfileSummaries": profiles}

        install("boto3", client=lambda service, region_name=None: _Bedrock())
        spec = importlib.util.spec_from_file_location("seed_bedrock_under_test", SEED)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, calls

    monkeypatch.setenv("AWS_REGION_NAME", "us-east-1")
    monkeypatch.setenv("ONYX_SEED_BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-5-5")
    monkeypatch.delenv("ONYX_SEED_BEDROCK_EXCLUDE", raising=False)
    yield load
    sys.modules.clear()
    sys.modules.update(saved)


def _model_names(req):
    return [mc.name for mc in req.model_configurations]


def test_fresh_stack_seeds_provider_with_discovered_claude_models(seed_module):
    module, calls = seed_module(providers=[])
    assert module.main() == 0
    assert [c[0] for c in calls] == ["set_app_name", "init_engine", "list_inference_profiles", "upsert", "default"]
    assert calls[1][1] == {"pool_size": 2, "max_overflow": 0}
    req = calls[3][1]
    assert req.provider == "bedrock" and req.api_key is None and req.is_public is True
    assert req.custom_config == {"AWS_REGION_NAME": "us-east-1"}
    # default first, then the other same-geography Claude 4+/5+ ACTIVE profiles; 3.x, eu., global.,
    # non-Claude and INACTIVE ones excluded
    assert _model_names(req) == [
        "us.anthropic.claude-sonnet-5-5",
        "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        "us.anthropic.claude-opus-5-5",
    ]
    assert all(mc.is_visible for mc in req.model_configurations)
    assert req.model_configurations[0].display_name == "US Anthropic Claude Sonnet 5.5"
    assert calls[4][1:] == (42, "us.anthropic.claude-sonnet-5-5")


def test_discovery_failure_falls_back_to_the_default_model_only(seed_module):
    module, calls = seed_module(providers=[], boto_error=RuntimeError("AccessDenied"))
    assert module.main() == 0
    req = next(c[1] for c in calls if c[0] == "upsert")
    assert _model_names(req) == ["us.anthropic.claude-sonnet-5-5"]
    assert ("default", 42, "us.anthropic.claude-sonnet-5-5") in calls


def test_exclude_regex_from_env_removes_models(seed_module, monkeypatch):
    monkeypatch.setenv("ONYX_SEED_BEDROCK_EXCLUDE", r"opus")
    module, calls = seed_module(providers=[])
    module.main()
    req = next(c[1] for c in calls if c[0] == "upsert")
    assert "us.anthropic.claude-opus-5-5" not in _model_names(req)


def test_existing_seeded_provider_gains_missing_models_without_changing_default(seed_module):
    existing = _Provider(7, "Amazon Bedrock", "bedrock", ["us.anthropic.claude-sonnet-5-5"])
    module, calls = seed_module(providers=[existing])
    assert module.main() == 0
    kinds = [c[0] for c in calls]
    assert "upsert" in kinds and "default" not in kinds
    req = next(c[1] for c in calls if c[0] == "upsert")
    assert req.id == 7 and req.keep_existing_models is True
    assert _model_names(req) == ["us.anthropic.claude-haiku-4-5-20251001-v1:0", "us.anthropic.claude-opus-5-5"]


def test_existing_seeded_provider_with_all_models_is_left_alone(seed_module):
    existing = _Provider(7, "Amazon Bedrock", "bedrock",
                         ["us.anthropic.claude-sonnet-5-5", "us.anthropic.claude-haiku-4-5-20251001-v1:0",
                          "us.anthropic.claude-opus-5-5"])
    module, calls = seed_module(providers=[existing])
    assert module.main() == 0
    assert not any(c[0] in ("upsert", "default") for c in calls)


def test_admin_replaced_provider_is_never_touched(seed_module):
    module, calls = seed_module(providers=[_Provider(3, "My OpenAI", "openai", ["gpt-5"])])
    assert module.main() == 0
    assert not any(c[0] in ("upsert", "default", "list_inference_profiles") for c in calls)


def test_seed_requires_model_id_env(seed_module, monkeypatch):
    monkeypatch.delenv("ONYX_SEED_BEDROCK_MODEL_ID")
    module, _calls = seed_module(providers=[])
    with pytest.raises(KeyError):
        module.main()


def test_plain_model_id_without_geography_prefix_keeps_all_regional_profiles(seed_module, monkeypatch):
    monkeypatch.setenv("ONYX_SEED_BEDROCK_MODEL_ID", "anthropic.claude-sonnet-5-5")
    module, calls = seed_module(providers=[])
    module.main()
    names = _model_names(next(c[1] for c in calls if c[0] == "upsert"))
    assert names[0] == "anthropic.claude-sonnet-5-5"
    assert "eu.anthropic.claude-sonnet-5-5" in names and "us.anthropic.claude-opus-5-5" in names


@pytest.mark.parametrize("model_id,prefix", [
    ("global.anthropic.claude-sonnet-5-5", "global."),
    ("us.anthropic.claude-sonnet-5-5", "us."),
    ("eu.anthropic.claude-sonnet-5-5", "eu."),
    ("jp.anthropic.claude-sonnet-5-5", "jp."),
    ("au.anthropic.claude-sonnet-5-5", "au."),
    ("in.anthropic.claude-sonnet-5-5", "in."),
    ("ca.anthropic.claude-sonnet-5-5", "ca."),
    ("apac.anthropic.claude-sonnet-4-5-20250929-v1:0", "apac."),
    ("us-gov.anthropic.claude-sonnet-4-5-20250929-v1:0", "us-gov."),
    ("anthropic.claude-sonnet-5-5", None),
    ("anthropic.claude-haiku-4-5-20251001-v1:0", None),
])
def test_geography_prefix_recognises_every_profile_prefix(seed_module, model_id, prefix):
    module, _calls = seed_module(providers=[])
    assert module.geography_prefix(model_id) == prefix


MIXED_PROFILES = US_PROFILES + [
    {"inferenceProfileId": "global.anthropic.claude-opus-5-5", "inferenceProfileName": "Global Claude Opus 5.5", "status": "ACTIVE"},
    {"inferenceProfileId": "jp.anthropic.claude-sonnet-5-5", "inferenceProfileName": "JP Claude Sonnet 5.5", "status": "ACTIVE"},
    {"inferenceProfileId": "jp.anthropic.claude-haiku-4-5-20251001-v1:0", "inferenceProfileName": "JP Claude Haiku 4.5", "status": "ACTIVE"},
]


def test_global_default_seeds_only_global_profiles(seed_module, monkeypatch):
    monkeypatch.setenv("ONYX_SEED_BEDROCK_MODEL_ID", "global.anthropic.claude-sonnet-5-5")
    module, calls = seed_module(providers=[], profiles=MIXED_PROFILES)
    assert module.main() == 0
    names = _model_names(next(c[1] for c in calls if c[0] == "upsert"))
    assert names == ["global.anthropic.claude-sonnet-5-5", "global.anthropic.claude-opus-5-5"]


def test_regional_prefix_outside_us_eu_seeds_only_that_geography(seed_module, monkeypatch):
    monkeypatch.setenv("AWS_REGION_NAME", "ap-northeast-1")
    monkeypatch.setenv("ONYX_SEED_BEDROCK_MODEL_ID", "jp.anthropic.claude-sonnet-5-5")
    module, calls = seed_module(providers=[], profiles=MIXED_PROFILES)
    assert module.main() == 0
    names = _model_names(next(c[1] for c in calls if c[0] == "upsert"))
    assert names == ["jp.anthropic.claude-sonnet-5-5", "jp.anthropic.claude-haiku-4-5-20251001-v1:0"]
