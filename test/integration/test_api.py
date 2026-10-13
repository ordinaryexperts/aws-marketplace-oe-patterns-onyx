"""
Level 2: authenticated API checks. Verifies the first-boot seed and admin bootstrap.
"""

import pytest


class TestOnyxAdminApi:

    def test_test_admin_is_logged_in(self, admin_session, api_url, admin_credentials):
        r = admin_session.get(f"{api_url}/me", timeout=30)
        assert r.status_code == 200, f"/api/me returned {r.status_code}: {r.text[:200]}"
        me = r.json()
        assert me["email"].lower() == admin_credentials["email"].lower()
        assert me["is_active"] is True

    def test_test_admin_has_admin_access(self, admin_session, api_url):
        # The first registered user is the admin. /admin/llm/provider requires MANAGE_LLMS,
        # so a 200 here proves the role without depending on how /me names it.
        r = admin_session.get(f"{api_url}/admin/llm/provider", timeout=30)
        assert r.status_code == 200, \
            f"admin endpoint returned {r.status_code}; the test account is not the first (admin) user: {r.text[:200]}"

    def test_bedrock_is_the_seeded_default_provider(self, admin_session, api_url, config):
        r = admin_session.get(f"{api_url}/admin/llm/provider", timeout=30)
        assert r.status_code == 200, f"/api/admin/llm/provider returned {r.status_code}: {r.text[:200]}"
        body = r.json()
        providers = body if isinstance(body, list) else body.get("items") or body.get("providers") or []
        names = [p.get("name") for p in providers]
        expected_name = config["application"]["expected_provider_name"]
        assert expected_name in names, f"seeded provider missing; providers: {names}"
        bedrock = next(p for p in providers if p.get("name") == expected_name)
        assert bedrock.get("provider") == "bedrock"
        assert not bedrock.get("api_key"), "Bedrock provider must not carry an API key (instance role is used)"
        model_names = [m.get("name") for m in bedrock.get("model_configurations", [])]
        assert config["application"]["expected_default_model"] in model_names, model_names

    def test_default_chat_model_is_the_seeded_model(self, admin_session, api_url, config):
        """The seed also marks the model as default; the admin test endpoint exercises it."""
        r = admin_session.post(f"{api_url}/admin/llm/test/default", timeout=120)
        assert r.status_code == 200, \
            f"default-provider test failed ({r.status_code}): {r.text[:400]}. " \
            "If this is AccessDenied, enable model access for the default model in Bedrock."

    def test_seeded_provider_offers_more_than_one_model(self, admin_session, api_url, config):
        """The seed registers the region's other current Claude models alongside the default."""
        r = admin_session.get(f"{api_url}/admin/llm/provider", timeout=30)
        providers = r.json().get("providers", [])
        bedrock = next(p for p in providers if p.get("name") == config["application"]["expected_provider_name"])
        model_names = [m.get("name") for m in bedrock.get("model_configurations", [])]
        assert len(model_names) > 1, f"expected several seeded models, got {model_names}"
        prefix = config["application"]["expected_default_model"].split(".", 1)[0] + "."
        assert all(n.startswith(prefix) for n in model_names), model_names

