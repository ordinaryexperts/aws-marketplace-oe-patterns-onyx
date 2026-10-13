"""
Level 1: infrastructure and basic health checks for a deployed Onyx stack.
No login required.
"""

import time

import pytest
import requests


@pytest.mark.smoke
class TestOnyxHealth:

    def test_https_accessible(self, base_url):
        r = requests.get(base_url, timeout=30, allow_redirects=True)
        assert r.status_code == 200, f"GET {base_url} returned {r.status_code}"
        assert r.url.startswith("https://"), "site must be served over HTTPS"

    def test_http_redirects_to_https(self, base_url):
        http_url = base_url.replace("https://", "http://", 1)
        r = requests.get(http_url, timeout=30, allow_redirects=False)
        assert r.status_code in (301, 302, 308), f"expected redirect from HTTP, got {r.status_code}"
        assert r.headers.get("Location", "").startswith("https://")

    def test_api_health(self, api_url):
        # This is also the ALB health check path.
        r = requests.get(f"{api_url}/health", timeout=10)
        assert r.status_code == 200, f"/api/health returned {r.status_code}: {r.text[:200]}"
        assert r.json().get("success") is True

    def test_backend_version_matches_pin(self, api_url, config):
        r = requests.get(f"{api_url}/version", timeout=10)
        assert r.status_code == 200
        version = r.json()["backend_version"]
        assert version == config["application"]["expected_version"], \
            f"backend_version {version} != pinned {config['application']['expected_version']}"

    def test_auth_config_is_password_login_without_forced_verification(self, api_url, config):
        # AUTH_TYPE=basic shows up as password auth enabled and no SSO providers; the stack's
        # RequireEmailVerification default of "false" shows up as requires_verification false.
        r = requests.get(f"{api_url}/auth/type", timeout=10)
        assert r.status_code == 200
        auth = r.json()
        assert auth["password_auth_enabled"] is True
        assert auth["oauth_enabled"] is False
        assert auth["multi_tenant"] is False
        assert auth["requires_verification"] is config["application"]["expected_requires_verification"]

    def test_response_time(self, api_url, config):
        start = time.time()
        r = requests.get(f"{api_url}/health", timeout=config["test"]["request_timeout"])
        elapsed = time.time() - start
        assert r.status_code == 200
        assert elapsed < 10, f"/api/health took {elapsed:.1f}s"

    def test_security_headers_present(self, base_url):
        r = requests.get(base_url, timeout=30)
        # Next.js sets these; HSTS comes from the ALB only if configured, so it is not required.
        assert "X-Content-Type-Options" in r.headers or "x-content-type-options" in {k.lower() for k in r.headers}


class TestOnyxInfrastructure:
    """CloudFormation and EC2 state; needs AWS credentials for the dev account."""

    def test_stack_is_complete(self, cloudformation_client, stack_name):
        stack = cloudformation_client.describe_stacks(StackName=stack_name)["Stacks"][0]
        assert stack["StackStatus"] in ("CREATE_COMPLETE", "UPDATE_COMPLETE"), stack["StackStatus"]

    def test_single_running_instance(self, ec2_client, stack_name):
        r = ec2_client.describe_instances(Filters=[
            {"Name": "tag:aws:cloudformation:stack-name", "Values": [stack_name]},
            {"Name": "instance-state-name", "Values": ["running"]},
        ])
        instances = [i for res in r["Reservations"] for i in res["Instances"]]
        assert len(instances) == 1, f"expected one running instance, found {len(instances)}"
        assert instances[0]["Architecture"] == "arm64"
        assert instances[0]["MetadataOptions"]["HttpTokens"] == "required"
        assert instances[0]["MetadataOptions"]["HttpPutResponseHopLimit"] == 2

    def test_no_data_volume_attached(self, ec2_client, stack_name):
        r = ec2_client.describe_instances(Filters=[
            {"Name": "tag:aws:cloudformation:stack-name", "Values": [stack_name]},
            {"Name": "instance-state-name", "Values": ["running"]},
        ])
        instance = r["Reservations"][0]["Instances"][0]
        assert len(instance["BlockDeviceMappings"]) == 1, "instance should have only its root volume"
