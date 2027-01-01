#!/usr/bin/env python3
"""Seed Amazon Bedrock as Onyx's default LLM provider, with the region's Claude models.

Runs inside the api_server container at the end of user data (see cdk/onyx/user_data.sh):

    docker compose exec -T api_server python /opt/onyx/seed_bedrock.py

Behaviour:
  * No LLM provider in the database (fresh stack): create "Amazon Bedrock" with every Claude
    inference profile the instance role can list in this region (so the model dropdown offers
    a choice right away), make ONYX_SEED_BEDROCK_MODEL_ID the default chat model.
  * The seeded provider already exists (instance replacement, upgrade): add any newly
    discovered models to it, never remove models, never change the admin's default.
  * Any other provider exists but not the seeded one (admin replaced it): do nothing.
No credentials are stored; LiteLLM's Bedrock client uses the boto3 default chain, which
resolves to the EC2 instance role through IMDSv2 (launch template hop limit 2).

Discovery: bedrock:ListInferenceProfiles (SYSTEM_DEFINED) filtered to Anthropic Claude 4+/5+
profiles that share the default model's geography prefix (global., us., eu., jp., au., in., ca.,
apac., ...) and are not in EXCLUDED_MODEL_PATTERNS. Discovery failure falls back to the single default model.

UPSTREAM DEPENDENCIES — re-verify these against the pinned Onyx tag on every upgrade
(see CLAUDE.md "Upgrade Workflow"):
  onyx.db.engine.sql_engine.SqlEngine.set_app_name(name)
  onyx.db.engine.sql_engine.SqlEngine.init_engine(pool_size=..., max_overflow=...)
  onyx.db.engine.sql_engine.get_session_with_current_tenant()
  onyx.db.models.LLMProvider
  onyx.db.llm.upsert_llm_provider(LLMProviderUpsertRequest, Session) -> LLMProviderView
  onyx.db.llm.update_default_provider(provider_id, model_name, db_session)
  onyx.server.manage.llm.models.LLMProviderUpsertRequest
  onyx.server.manage.llm.models.ModelConfigurationUpsertRequest(name, is_visible, display_name)
Verified against Onyx v4.9.9.
"""
import os
import re
import sys
import traceback

from sqlalchemy import select

from onyx.db.engine.sql_engine import SqlEngine, get_session_with_current_tenant
from onyx.db.llm import update_default_provider, upsert_llm_provider
from onyx.db.models import LLMProvider
from onyx.server.manage.llm.models import (
    LLMProviderUpsertRequest,
    ModelConfigurationUpsertRequest,
)

PROVIDER_NAME = "Amazon Bedrock"

# Only current Claude generations; older 3.x profiles are left out of the dropdown.
INCLUDE_MODEL_PATTERN = re.compile(r"anthropic\.claude-(sonnet|opus|haiku)-[45]")
# Regexes for models to keep out of the seeded list (an admin can still add them by hand).
# Empty after the v4.9.0 validation probe: all 14 US Claude 4/5 profiles executed tool calls
# through Onyx (test/integration/probe_models.py; results in
# docs/superpowers/plans/2026-10-09-verification-notes.md). Since v4.9.2 Onyx sends Claude
# Sonnet 5.5 the thinking-off spelling it accepts (between_tools) and Opus 5.5 adaptive
# thinking, so reasoning-off calls are no longer rejected. Extend via ONYX_SEED_BEDROCK_EXCLUDE
# (regex) at seed time if a future Onyx/LiteLLM pairing breaks a model.
EXCLUDED_MODEL_PATTERNS: list[str] = []


# A system-defined inference profile ID is "<geography>.<provider>.<model>"; a foundation model ID
# is "<provider>.<model>". Geographies seen so far: us, eu, apac, jp, au, in, ca, us-gov, global.
_PROFILE_ID = re.compile(r"^([a-z]+(?:-[a-z]+)*)\.anthropic\.")


def geography_prefix(model_id: str) -> str | None:
    """'us.anthropic.claude-...' -> 'us.'; 'global.anthropic...' -> 'global.';
    a plain model ID (no cross-region prefix) -> None."""
    m = _PROFILE_ID.match(model_id)
    return f"{m.group(1)}." if m else None


def discover_models(region: str, default_model: str) -> list[dict]:
    """Return [{'name': profile id, 'display_name': profile name}, ...] for this region's Claude
    profiles in the same geography as the default model. Empty list on any failure."""
    excludes = list(EXCLUDED_MODEL_PATTERNS)
    extra = os.environ.get("ONYX_SEED_BEDROCK_EXCLUDE")
    if extra:
        excludes.append(extra)
    prefix = geography_prefix(default_model)
    try:
        import boto3

        client = boto3.client("bedrock", region_name=region)
        found = []
        token = None
        while True:
            kwargs = {"typeEquals": "SYSTEM_DEFINED", "maxResults": 100}
            if token:
                kwargs["nextToken"] = token
            page = client.list_inference_profiles(**kwargs)
            for p in page.get("inferenceProfileSummaries", []):
                pid = p.get("inferenceProfileId", "")
                if p.get("status", "ACTIVE") != "ACTIVE":
                    continue
                if not INCLUDE_MODEL_PATTERN.search(pid):
                    continue
                if prefix and not pid.startswith(prefix):
                    continue
                if any(re.search(x, pid) for x in excludes):
                    continue
                found.append({"name": pid, "display_name": p.get("inferenceProfileName") or pid})
            token = page.get("nextToken")
            if not token:
                break
        return sorted(found, key=lambda m: m["name"])
    except Exception as exc:  # noqa: BLE001 - discovery is best effort
        print(f"seed_bedrock: WARNING: model discovery failed ({type(exc).__name__}: {exc}); "
              f"seeding only {default_model}", file=sys.stderr)
        return []


def model_configurations(default_model: str, discovered: list[dict]) -> list[ModelConfigurationUpsertRequest]:
    names = {m["name"]: m for m in discovered}
    names.setdefault(default_model, {"name": default_model, "display_name": None})
    ordered = [default_model] + sorted(n for n in names if n != default_model)
    return [
        ModelConfigurationUpsertRequest(name=n, is_visible=True, display_name=names[n].get("display_name"))
        for n in ordered
    ]


def main() -> int:
    region = os.environ["AWS_REGION_NAME"]
    model_id = os.environ["ONYX_SEED_BEDROCK_MODEL_ID"]

    SqlEngine.set_app_name("seed_bedrock")  # visible in pg_stat_activity if the seed ever hangs
    SqlEngine.init_engine(pool_size=2, max_overflow=0)
    with get_session_with_current_tenant() as db_session:
        providers = list(db_session.scalars(select(LLMProvider)))
        seeded = next((p for p in providers if p.name == PROVIDER_NAME and p.provider == "bedrock"), None)
        if providers and seeded is None:
            print(f"seed_bedrock: {len(providers)} LLM provider(s) configured by an admin; nothing to do")
            return 0

        discovered = discover_models(region, model_id)
        configs = model_configurations(model_id, discovered)

        if seeded is None:
            request = LLMProviderUpsertRequest(
                name=PROVIDER_NAME,
                provider="bedrock",
                api_key=None,
                custom_config={"AWS_REGION_NAME": region},
                is_public=True,
                model_configurations=configs,
            )
            view = upsert_llm_provider(request, db_session)
            update_default_provider(view.id, model_id, db_session)
            print(f"seed_bedrock: created provider '{PROVIDER_NAME}' with {len(configs)} model(s); "
                  f"default {model_id} ({region})")
            return 0

        existing = {mc.name for mc in seeded.model_configurations}
        missing = [c for c in configs if c.name not in existing]
        if not missing:
            print(f"seed_bedrock: provider '{PROVIDER_NAME}' already has all {len(configs)} model(s); nothing to do")
            return 0
        request = LLMProviderUpsertRequest(
            id=seeded.id,
            name=PROVIDER_NAME,
            provider="bedrock",
            api_key=None,
            custom_config={"AWS_REGION_NAME": region},
            is_public=seeded.is_public,
            keep_existing_models=True,
            model_configurations=missing,
        )
        upsert_llm_provider(request, db_session)
        print(f"seed_bedrock: added {len(missing)} model(s) to provider '{PROVIDER_NAME}': "
              f"{', '.join(c.name for c in missing)} (default left unchanged)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - report and let user_data treat it as non-fatal
        # This line is the entire failure story in CloudWatch (user_data treats exit 1 as
        # non-fatal), so keep the exception type and the traceback.
        print(f"seed_bedrock: WARNING: failed to seed Bedrock provider: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)
