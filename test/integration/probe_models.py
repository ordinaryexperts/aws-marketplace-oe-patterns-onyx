"""One-off: find which Bedrock Claude profiles Onyx v4.9.0 can drive WITH tools.

For each candidate: add it to the seeded provider, make it the default, send a chat that
requires the Python tool, then look in the api_server CloudWatch stream for
"Provider rejected request" during that window. Run inside the devenv from test/integration
with AWS creds and TEST_BASE_URL/TEST_STACK_NAME set.
"""
import hashlib
import os
import sys
import time
from urllib.parse import urlparse

import boto3
import yaml
from playwright.sync_api import sync_playwright, expect

from conftest import login

cfg = yaml.safe_load(open("config.yaml"))
base = (os.environ.get("TEST_BASE_URL") or cfg["urls"]["base_url"]).rstrip("/")
api = f"{base}/api"
stack = os.environ.get("TEST_STACK_NAME") or cfg["aws"]["stack_name"]
region = os.environ.get("AWS_REGION") or cfg["aws"]["region"]
s = login(api, cfg["test_admin"]["email"], cfg["test_admin"]["password"])
assert s, "login failed"

CANDIDATES = sys.argv[1:] or [
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "us.anthropic.claude-sonnet-4-6",
    "us.anthropic.claude-sonnet-5",
    "us.anthropic.claude-sonnet-5-5",
]
DIGEST = hashlib.sha256(b"onyx-pattern-check").hexdigest()
PROMPT = ("Use your Python code execution tool to compute the SHA-256 hex digest of the string "
          "'onyx-pattern-check' and show me the result.")

cfn = boto3.client("cloudformation", region_name=region)
logs = boto3.client("logs", region_name=region)
ec2 = boto3.client("ec2", region_name=region)
app_lg = next(r["PhysicalResourceId"] for r in cfn.describe_stack_resources(StackName=stack)["StackResources"]
              if r["LogicalResourceId"] == "AsgAppLogGroup")
iid = ec2.describe_instances(Filters=[{"Name": "tag:aws:cloudformation:stack-name", "Values": [stack]},
                                      {"Name": "instance-state-name", "Values": ["running"]}]
                             )["Reservations"][0]["Instances"][0]["InstanceId"]
stream = f"{iid}-onyx-api_server-1"
ci_stream = f"{iid}-onyx-code-interpreter-1"

provider = s.get(f"{api}/admin/llm/provider").json()["providers"][0]
pid = provider["id"]
existing = {m["name"] for m in provider["model_configurations"]}


def executions_between(t0, t1):
    ev = logs.filter_log_events(logGroupName=app_lg, logStreamNames=[ci_stream],
                                startTime=int(t0 * 1000), endTime=int(t1 * 1000) + 60000,
                                filterPattern='"/v1/execute"')["events"]
    return len(ev)


def rejected_between(t0, t1):
    ev = logs.filter_log_events(logGroupName=app_lg, logStreamNames=[stream],
                                startTime=int(t0 * 1000), endTime=int(t1 * 1000) + 60000,
                                filterPattern='"Provider rejected request"')["events"]
    return [e["message"][:400] for e in ev]


results = {}
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    for model in CANDIDATES:
        if model not in existing:
            r = s.put(f"{api}/admin/llm/provider", json={
                "id": pid, "name": provider["name"], "provider": "bedrock", "api_key": None,
                "custom_config": provider["custom_config"], "is_public": True,
                "api_key_changed": False, "custom_config_changed": False, "keep_existing_models": True,
                "model_configurations": [{"name": model, "is_visible": True}],
            })
            print(f"add {model}: {r.status_code} {r.text[:120] if r.status_code != 200 else ''}", flush=True)
            existing.add(model)
        r = s.post(f"{api}/admin/llm/default", json={"provider_id": pid, "model_name": model})
        print(f"default {model}: {r.status_code} {r.text[:120] if r.status_code != 200 else ''}")
        t0 = time.time()
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx.add_cookies([{"name": c.name, "value": c.value, "domain": urlparse(base).hostname, "path": "/",
                          "secure": True, "httpOnly": True} for c in s.cookies])
        page = ctx.new_page()
        page.goto(f"{base}/app", wait_until="domcontentloaded", timeout=60000)
        box = page.get_by_role("textbox", name="Message input")
        expect(box).to_be_visible(timeout=60000)
        box.click(); box.type(PROMPT); box.press("Enter")
        got = False
        try:
            expect(page.get_by_text(DIGEST[:16], exact=False).first).to_be_visible(timeout=240000)
            got = True
        except AssertionError:
            pass
        ctx.close()
        time.sleep(45)  # let the logs ship
        rej = rejected_between(t0, time.time())
        execs = executions_between(t0, time.time())
        results[model] = {"digest_shown": got, "rejections": len(rej), "executions": execs,
                          "first_rejection": rej[0] if rej else ""}
        print(f"{model}: digest_shown={got} executions={execs} rejections={len(rej)}", flush=True)
        if rej:
            print("   ", rej[0][:300])
    browser.close()

# restore the seeded default
s.post(f"{api}/admin/llm/default", json={"provider_id": pid, "model_name": cfg["application"]["expected_default_model"]})
print("\nSUMMARY")
for m, r in results.items():
    print(f"  {m}: tools_ok={'YES' if r['executions'] and not r['rejections'] else 'NO'} "
          f"executions={r['executions']} digest={r['digest_shown']} rejections={r['rejections']}", flush=True)
