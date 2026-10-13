"""
Pytest configuration and shared fixtures for the Onyx pattern integration tests.

Run inside the devenv container via `make test-integration`, `make test-integration-ui`
or `make test-integration-all` (targets from common.mk). AWS credentials are needed only
for the CloudFormation/EC2 checks in test_health.py.
"""

import os
from pathlib import Path

import boto3
import pytest
import requests
import yaml


def pytest_addoption(parser):
    parser.addoption("--base-url", action="store", default=None, help="Base URL of the deployed Onyx site")
    parser.addoption("--stack-name", action="store", default=None, help="CloudFormation stack name")
    parser.addoption("--skip-ui", action="store_true", default=False, help="Skip Playwright UI tests")


@pytest.fixture(scope="session")
def config():
    with open(Path(__file__).parent / "config.yaml") as f:
        return yaml.safe_load(f)


@pytest.fixture(scope="session")
def base_url(request, config):
    url = request.config.getoption("--base-url") or os.environ.get("TEST_BASE_URL") or config["urls"]["base_url"]
    return url.rstrip("/")


@pytest.fixture(scope="session")
def api_url(base_url):
    """nginx routes /api/* to the Onyx backend (the /api prefix is stripped there)."""
    return f"{base_url}/api"


@pytest.fixture(scope="session")
def stack_name(request, config):
    return request.config.getoption("--stack-name") or os.environ.get("TEST_STACK_NAME") or config["aws"]["stack_name"]


@pytest.fixture(scope="session")
def aws_region(config):
    return os.environ.get("AWS_REGION") or config["aws"]["region"]


@pytest.fixture(scope="session")
def cloudformation_client(aws_region):
    return boto3.client("cloudformation", region_name=aws_region)


@pytest.fixture(scope="session")
def ec2_client(aws_region):
    return boto3.client("ec2", region_name=aws_region)


@pytest.fixture(scope="session")
def admin_credentials(config):
    return {
        "email": os.environ.get("TEST_ADMIN_EMAIL") or config["test_admin"]["email"],
        "password": os.environ.get("TEST_ADMIN_PASSWORD") or config["test_admin"]["password"],
    }


def login(api_url, email, password, timeout=30):
    """fastapi-users cookie login. Returns a requests.Session carrying the auth cookie, or None."""
    session = requests.Session()
    session.headers["User-Agent"] = "OE-Patterns-Integration-Test/1.0"
    r = session.post(f"{api_url}/auth/login", data={"username": email, "password": password}, timeout=timeout)
    if r.status_code in (200, 204) and session.cookies:
        return session
    return None


def register(api_url, email, password, timeout=30):
    r = requests.post(f"{api_url}/auth/register", json={"email": email, "password": password}, timeout=timeout)
    return r


@pytest.fixture(scope="session")
def admin_session(api_url, admin_credentials, config):
    """
    A logged-in requests.Session for the test admin.

    First run against a fresh stack: registers the account, which Onyx makes the admin
    because it is the first user. Later runs: the account exists, so log in.
    """
    timeout = config["test"]["request_timeout"]
    email, password = admin_credentials["email"], admin_credentials["password"]
    session = login(api_url, email, password, timeout)
    if session is None:
        r = register(api_url, email, password, timeout)
        assert r.status_code in (200, 201, 400), f"register failed: {r.status_code} {r.text[:300]}"
        session = login(api_url, email, password, timeout)
    assert session is not None, "could not log in as the test admin after registering"
    return session


@pytest.fixture(scope="session")
def skip_ui_tests(request):
    return request.config.getoption("--skip-ui")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--skip-ui"):
        marker = pytest.mark.skip(reason="--skip-ui option provided")
        for item in items:
            if "ui" in item.keywords:
                item.add_marker(marker)
