# Onyx Pattern — Plan 2 of 2: Pattern Repository

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `aws-marketplace-oe-patterns-onyx`: a CloudFormation template (from CDK) plus a Graviton AMI that deploys Onyx v4.9.0 behind an ALB with Aurora PostgreSQL, ElastiCache Redis, S3, an Amazon OpenSearch Service domain, SES mail, and Amazon Bedrock as the pre-wired LLM.

**Architecture:** One singleton EC2 instance runs seven Onyx containers from a pattern-owned `docker-compose.yml` baked into the AMI. User data writes `/opt/onyx/.env` from CloudFormation values and Secrets Manager, starts a systemd unit that runs `docker compose up -d`, waits for health, seeds Bedrock as the default LLM provider through Onyx's own DB functions, and signals CloudFormation. All state lives in managed services; the instance is replaceable.

**Tech Stack:** CDK Python (aws-cdk-lib 2.225.0, oe-patterns-cdk-common 4.6.0 at release; the local checkout during development), Packer (amazon-ebs, Ubuntu 24.04 arm64), Docker Compose, pytest, taskcat. All commands run through `make` targets that wrap the devenv container.

**Spec:** `docs/superpowers/specs/2026-10-09-onyx-pattern-design.md` (this repo).

**Prerequisite:** Plan 1 implemented in the sibling `aws-marketplace-oe-patterns-cdk-common` working tree (committed or not). During development the devenv imports that checkout through a gitignored compose override (Task 1 Step 4b), so the `4.6.0` tag is only needed at release time (Task 8 Step 7b).

**House rules that override the usual plan template:**
- Never run `git commit`. At each "Checkpoint" step, list changed files and stop so Dylan can commit.
- Do not edit `common.mk` (it is downloaded, gitignored, and owned by `aws-marketplace-utilities`). Pattern-specific targets go in `Makefile`.
- Never run `cdk`, `packer`, `pytest`, or `taskcat` directly on the host; use the `make` targets.
- AWS credentials for `make deploy`, `make ami-ec2-build`, and `make test-main` must be exported as static env vars first (the container does not receive `AWS_PROFILE`):
  ```bash
  eval "$(aws configure export-credentials --profile oe-patterns-dev --format env)"
  export AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1
  ```

**Deliberate deviations from the spec:**
1. *Model cache (Section 2, step 8).* The spec said to pre-download the embedding model into `/opt/onyx/model_cache/` at AMI build time. Upstream's `Dockerfile.model_server` already bakes `nomic-ai/nomic-embed-text-v1` into the image and copies it into the HF cache volume at container start, so pulling the image is the pre-download. The compose file therefore keeps upstream's named volumes for the cache. The outcome the spec wanted (no model download on boot) holds, and Task 8 verifies it.
2. *Container logs (Section 2, steps 2 and 9).* The spec said to rotate `json-file` logs and tail them with the CloudWatch agent. The plan uses Docker's `awslogs` driver instead: every container's stdout and stderr lands in the application log group as its own stream, with no file globbing and no agent config to keep in sync with Onyx's log file names. The instance role already has the needed `logs:*` actions. Docker's dual logging keeps `docker compose logs` working on the instance.
3. *DB master username.* The spec table says `dbadmin`; the stack passes `username="onyx"` to `DbSecret`, which is what Discourse does with its own name. Cosmetic.
4. *`NotificationTopic`.* The spec's resource table lists it; Discourse and Open WebUI do not use it and neither does this stack. Nothing consumes the topic in this pattern. Add it later if alarms are added.

---

## File structure

```
aws-marketplace-oe-patterns-onyx/
├── .gitignore                         copied from Open WebUI
├── Dockerfile                         devenv image + CDK deps + pytest
├── docker-compose.yml                 devenv + ami services (family standard)
├── docker-compose.override.yml        gitignored; mounts the local cdk-common checkout for development
├── Makefile                           help, update-common, deploy, test-unit
├── supported_regions.txt              Zulip's family list, trimmed to Bedrock + OpenSearch 3.x regions
├── marketplace_config.yaml            Marketplace Catalog API config
├── README.md, CHANGELOG.md, CLAUDE.md
├── cdk/
│   ├── app.py, cdk.json, setup.py, requirements.txt, requirements-dev.txt, source.bat
│   ├── onyx/__init__.py
│   ├── onyx/onyx_stack.py             the stack
│   ├── onyx/user_data.sh              first-boot script (Fn::Sub template)
│   └── tests/unit/
│       ├── test_compose.py            compose file shape + env coverage
│       ├── test_packer.py             packer script/ami.json sanity
│       ├── test_seed_script.py        seed script compiles, reads expected env
│       ├── test_user_data.py          user data parses, env file complete
│       └── test_onyx_stack.py         synthesized template assertions
├── packer/
│   ├── ami.json                       arm64 Noble builder + file provisioner
│   ├── Dockerfile                     family standard (unused by ami-ec2-build)
│   ├── ubuntu_2404_appinstall.sh      AMI provisioning
│   └── files/                         uploaded to the AMI by the file provisioner
│       ├── docker-compose.yml         the Onyx runtime stack
│       ├── nginx/app.conf.template
│       ├── nginx/run-nginx.sh
│       ├── onyx.service
│       └── seed_bedrock.py
└── test/main-test/.taskcat.yml
```

Why `packer/files/`: the family's packer scripts embed config in heredocs. Onyx needs a 150-line compose file, an nginx template, and a Python script. Keeping them as real files makes them unit-testable (`test_compose.py` parses the YAML) and diffable against upstream on upgrades. `ami.json` uploads the directory with a `file` provisioner before the shell provisioner runs.

---

### Task 1: Repository skeleton and dev environment

**Files:** `.gitignore`, `Dockerfile`, `docker-compose.yml`, `docker-compose.override.yml`, `Makefile`, `supported_regions.txt`, `cdk/app.py`, `cdk/cdk.json`, `cdk/setup.py`, `cdk/requirements.txt`, `cdk/requirements-dev.txt`, `cdk/source.bat`, `cdk/onyx/__init__.py`, `cdk/tests/__init__.py`, `cdk/tests/unit/__init__.py`, `packer/Dockerfile`

- [ ] **Step 1: Copy family-standard files from Open WebUI**

```bash
cd /home/dylan/src/oe/patterns
SRC=aws-marketplace-oe-patterns-open-webui
DST=aws-marketplace-oe-patterns-onyx
cp $SRC/.gitignore $SRC/docker-compose.yml $DST/
# Region list: start from the family's non-GPU list (Zulip, PeerTube and Pixelfed carry
# identical copies; Open WebUI's is shaped by GPU availability; Discourse has none).
cp aws-marketplace-oe-patterns-zulip/supported_regions.txt $DST/
mkdir -p $DST/cdk/onyx $DST/cdk/tests/unit $DST/packer/files/nginx $DST/test/main-test
cp $SRC/cdk/cdk.json $SRC/cdk/source.bat $DST/cdk/
cp $SRC/packer/Dockerfile $DST/packer/
touch $DST/cdk/onyx/__init__.py $DST/cdk/tests/__init__.py $DST/cdk/tests/unit/__init__.py
```

- [ ] **Step 1b: Trim `supported_regions.txt` to regions where Onyx can actually run**

Onyx needs Amazon Bedrock and OpenSearch Service in the stack region. Ten regions in the family list are opt-in regions that the dev account has not enabled, so a per-region API probe cannot be used as the availability test: a call into a non-enabled region fails with an auth error, not with "service not offered". Use the SSM global-infrastructure parameters instead; they are authoritative and queryable from us-east-1.

```bash
cd /home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-onyx
P=oe-patterns-dev
svc_regions() {
  aws ssm get-parameters-by-path --path "/aws/service/global-infrastructure/services/$1/regions" \
    --region us-east-1 --profile $P --query 'Parameters[].Value' --output text | tr '\t' '\n' | sort
}
svc_regions bedrock > /tmp/bedrock-regions.txt
svc_regions es      > /tmp/es-regions.txt
sort supported_regions.txt > /tmp/family-regions.txt
comm -12 /tmp/bedrock-regions.txt /tmp/es-regions.txt | comm -12 - /tmp/family-regions.txt > /tmp/onyx-regions.txt
echo "dropped (no Bedrock or no OpenSearch Service):"; comm -23 /tmp/family-regions.txt /tmp/onyx-regions.txt

# Second check, only where the account can call the API: confirm the engine version and
# at least one inference profile exist. Regions the account has not enabled are kept on
# the strength of the SSM check alone.
ENABLED=$(aws ec2 describe-regions --region us-east-1 --profile $P --query 'Regions[].RegionName' --output text | tr '\t' '\n' | sort)
for r in $(cat /tmp/onyx-regions.txt); do
  if ! grep -qx "$r" <<<"$ENABLED"; then echo "$r: not enabled in dev account; kept on SSM check"; continue; fi
  profiles=$(aws bedrock list-inference-profiles --region $r --profile $P --query 'length(inferenceProfileSummaries)' --output text 2>&1 || echo ERR)
  engine=$(aws opensearch list-versions --region $r --profile $P --output text 2>&1 | grep -c OpenSearch_3.5 || echo ERR)
  echo "$r: inference_profiles=$profiles opensearch_3.5=$engine"
done
cp /tmp/onyx-regions.txt supported_regions.txt
```

Drop any enabled region whose second check prints `0` or `ERR` for either value. Write the final sorted list to `supported_regions.txt`. Keep the "dropped" output: Task 7 Step 2 records it in the CHANGELOG. If `OPENSEARCH_ENGINE_VERSION` is changed in Task 6, re-run the loop with the new version string.

- [ ] **Step 2: Write `Dockerfile`**

```dockerfile
FROM ordinaryexperts/aws-marketplace-patterns-devenv:2.8.6
# FROM devenv:latest

# install dependencies
RUN mkdir -p /tmp/code/cdk/onyx
COPY ./cdk/requirements.txt ./cdk/requirements-dev.txt ./cdk/setup.py /tmp/code/cdk/
RUN touch /tmp/code/cdk/README.md
WORKDIR /tmp/code/cdk
RUN pip3 install --break-system-packages -r requirements.txt -r requirements-dev.txt
RUN rm -rf /tmp/code
```

- [ ] **Step 3: Write `cdk/setup.py`, `cdk/requirements.txt` and `cdk/requirements-dev.txt`**

This follows Mastodon's layout: versions live as constants in `setup.py`, and `requirements.txt` installs the package in editable mode.

`cdk/setup.py`:
```python
import setuptools

CDK_VERSION="2.225.0"
# Bump to 4.6.0 at release (Task 8 Step 7b). During development the local cdk-common
# checkout is mounted over this via docker-compose.override.yml.
OE_PATTERNS_CDK_COMMON_VERSION="4.5.2"

setuptools.setup(
    name="onyx",
    package_dir={"": "onyx"},
    packages=setuptools.find_packages(where="onyx"),
    install_requires=[
        f"aws-cdk-lib=={CDK_VERSION}",
        f"constructs>=10.0.0,<11.0.0",
        f"oe-patterns-cdk-common@git+https://github.com/ordinaryexperts/aws-marketplace-oe-patterns-cdk-common@{OE_PATTERNS_CDK_COMMON_VERSION}"
    ],
)
```

`cdk/requirements.txt` (copy Mastodon's; the pins below it exist to satisfy taskcat):
```
-e .

# Pin versions to satisfy taskcat requirements
jsonschema>=3.0,<4.0
pathspec==0.10.3
urllib3<2
attrs>=25.3.0,<25.5
typing-extensions>=4.13.2,<5.0
```

`cdk/requirements-dev.txt` (not the family's `pytest==6.2.5`: the devenv 2.8.6 image ships pytest 7 with `pytest-asyncio`, and downgrading breaks plugin import; Onyx is the first pattern whose Dockerfile installs this file):
```
pytest>=7,<8
PyYAML>=6.0
```

- [ ] **Step 4: Write `cdk/app.py`**

```python
#!/usr/bin/env python3
import os

import aws_cdk as cdk

from onyx.onyx_stack import OnyxStack

# OE AWS Marketplace Patterns Dev account 992593896645 (profile oe-patterns-dev)
env_oe_patterns_dev_us_east_1 = cdk.Environment(account="992593896645", region="us-east-1")

app = cdk.App()
OnyxStack(
    app,
    "oe-patterns-onyx-{}".format(os.environ['USER']),
    env=env_oe_patterns_dev_us_east_1,
    synthesizer=cdk.DefaultStackSynthesizer(
        generate_bootstrap_version_rule=False
    )
)
app.synth()
```

- [ ] **Step 5: Write `Makefile`**

```makefile
.DEFAULT_GOAL := help

.PHONY: help update-common test-unit deploy
help:
	@echo "Available targets:"
	@echo "  update-common           - Download common.mk from utilities repository"
	@echo "  test-unit               - Run CDK/user-data/compose unit tests (pytest)"
	@echo "  deploy                  - Deploy the CDK stack to the dev account"
	@echo ""
	@echo "Targets from common.mk:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' common.mk 2>/dev/null | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-23s - %s\n", $$1, $$2}' || echo "  (run 'make update-common' first to see common targets)"

-include common.mk

update-common:
	wget -O common.mk https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/main/common.mk

test-unit: build
	docker compose run -w /code/cdk --rm devenv pytest tests/unit -v

deploy: build clean-cdk
	docker compose run -w /code/cdk --rm devenv cdk deploy \
	--require-approval never \
	--parameters AlbCertificateArn=arn:aws:acm:us-east-1:992593896645:certificate/943928d7-bfce-469c-b1bf-11561024580e \
	--parameters AlbIngressCidr=0.0.0.0/0 \
	--parameters AsgReprovisionString=20261009.1 \
	--parameters DnsHostname=onyx-${USER}.dev.patterns.ordinaryexperts.com \
	--parameters DnsRoute53HostedZoneName=dev.patterns.ordinaryexperts.com \
	--parameters OpenSearchServiceCreateServiceLinkedRole="false" \
	--parameters SesCreateDomainIdentity="false"
```

The two `"false"` parameters match Mastodon's taskcat config: the dev account already has the OpenSearch service-linked role and the SES domain identity for `dev.patterns.ordinaryexperts.com`, and creating either twice fails.

**Corrected during Task 8:** the `deploy` target must pass `--parameters AsgAmiIdv100=<dev AMI>` (as Open WebUI and Mastodon do). CloudFormation keeps a parameter's previous value on stack updates, so relying on the template default only works for a fresh stack; the first redeploy with a new AMI kept the old one. Keep this line in sync with `AMI_ID` in the stack. Makefile recipes must be indented with a tab.

- [ ] **Step 4b: Write the development override for the local cdk-common checkout**

`docker-compose.override.yml` (Compose loads it automatically next to `docker-compose.yml`; every `make` target therefore uses it):

```yaml
# Development only: import the sibling cdk-common working tree instead of the pip-installed
# release. PYTHONPATH wins over site-packages, so Plan 1's uncommitted changes are visible.
# Delete this file before synthesizing a template for publishing (Task 8 Step 7b).
services:
  devenv:
    volumes:
      - ../aws-marketplace-oe-patterns-cdk-common/oe_patterns_cdk_common:/cdk-common/oe_patterns_cdk_common:ro
    environment:
      - PYTHONPATH=/cdk-common
```

Append `docker-compose.override.yml` to `.gitignore` under a `# local development overrides` comment.

- [ ] **Step 6: Fetch common.mk and build the devenv**

Run: `cd /home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-onyx && make update-common && make build`
Expected: `common.mk` downloaded (gitignored); Docker build finishes with cdk-common 4.5.2 installed (the released tag; the override shadows it at run time).

Then confirm the override is in effect:

```bash
docker compose run --rm devenv python3 -c "import oe_patterns_cdk_common, inspect; print(oe_patterns_cdk_common.__file__); import oe_patterns_cdk_common.asg as a; print('imds_hop_limit' in inspect.signature(a.Asg.__init__).parameters)"
```
Expected: a path under `/cdk-common/` and `True`. If it prints a site-packages path or `False`, the override is not loading; fix that before continuing, because every later task depends on Plan 1's options.

- [ ] **Step 7: Checkpoint**

Report changed/new files to Dylan for the first commit (`Initial repo skeleton`).

---

### Task 2: Onyx runtime files (compose, nginx, systemd)

**Files:**
- Create: `packer/files/docker-compose.yml`, `packer/files/nginx/app.conf.template`, `packer/files/nginx/run-nginx.sh`, `packer/files/onyx.service`
- Test: `cdk/tests/unit/test_compose.py`

- [ ] **Step 1: Write the failing compose tests**

`cdk/tests/unit/test_compose.py`:

```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `make test-unit`
Expected: FAIL with `FileNotFoundError` for the compose file (and later for `user_data.sh`, written in Task 5; the last test stays red until then).

- [ ] **Step 3: Write `packer/files/docker-compose.yml`**

```yaml
# Onyx on AWS — pattern-owned Docker Compose file.
#
# Derived from upstream deployment/docker_compose/docker-compose.template.yml
# (Onyx v4.9.0) with the bundled data services removed: PostgreSQL, OpenSearch,
# Redis, MinIO/SeaweedFS, and certbot are replaced by Aurora, Amazon OpenSearch
# Service, ElastiCache, S3, and the ALB. nginx stays as the single ALB target
# so /api and / can be routed to the two app containers.
#
# *_PLACEHOLDER image tags are substituted at AMI build time by
# packer/ubuntu_2404_appinstall.sh. Runtime settings come from /opt/onyx/.env,
# written by cdk/onyx/user_data.sh at first boot (the instance is replaced, not reconfigured).
name: onyx

x-logging: &awslogs
  driver: awslogs
  options:
    awslogs-region: "${AWS_REGION}"
    awslogs-group: "${ASG_APP_LOG_GROUP}"
    awslogs-create-group: "false"
    tag: "${INSTANCE_ID}-{{.Name}}"
    # Availability over log completeness: never stall a container's stdout on CloudWatch.
    mode: "non-blocking"
    max-buffer-size: "4m"

services:
  api_server:
    image: onyxdotapp/onyx-backend:ONYX_VERSION_PLACEHOLDER
    command: >
      /bin/sh -c "alembic upgrade head &&
      echo \"Starting Onyx Api Server\" &&
      uvicorn onyx.main:app --host 0.0.0.0 --port 8080"
    env_file:
      - /opt/onyx/.env
    depends_on:
      - inference_model_server
    restart: unless-stopped
    volumes:
      - api_server_logs:/var/log/onyx
      - /opt/onyx/seed_bedrock.py:/opt/onyx/seed_bedrock.py:ro
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import urllib.request; urllib.request.urlopen('http://localhost:8080/health')",
        ]
      interval: 30s
      timeout: 20s
      retries: 3
      start_period: 600s
    deploy:
      resources:
        limits:
          memory: 4g
    logging: *awslogs

  background:
    image: onyxdotapp/onyx-backend:ONYX_VERSION_PLACEHOLDER
    command: /app/scripts/supervisord_entrypoint.sh
    env_file:
      - /opt/onyx/.env
    environment:
      - API_SERVER_PROTOCOL=http
      - API_SERVER_HOST=api_server
    depends_on:
      - api_server
      - inference_model_server
      - indexing_model_server
    restart: unless-stopped
    volumes:
      - background_logs:/var/log/onyx
    deploy:
      resources:
        limits:
          memory: 10g
    logging: *awslogs

  web_server:
    image: onyxdotapp/onyx-web-server:ONYX_VERSION_PLACEHOLDER
    env_file:
      - /opt/onyx/.env
    environment:
      - INTERNAL_URL=http://api_server:8080
      - NODE_OPTIONS=--max-old-space-size=4096
    depends_on:
      - api_server
    restart: unless-stopped
    healthcheck:
      test:
        [
          "CMD",
          "node",
          "-e",
          "require('http').get('http://127.0.0.1:3000/', (r) => process.exit(r.statusCode < 500 ? 0 : 1)).on('error', () => process.exit(1))",
        ]
      interval: 30s
      timeout: 10s
      retries: 5
      start_period: 30s
    logging: *awslogs

  inference_model_server:
    image: onyxdotapp/onyx-model-server:ONYX_VERSION_PLACEHOLDER
    env_file:
      - /opt/onyx/.env
    restart: unless-stopped
    volumes:
      - model_cache_huggingface:/app/.cache/huggingface/
      - inference_model_server_logs:/var/log/onyx
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import urllib.request; urllib.request.urlopen('http://localhost:9000/api/health')",
        ]
      interval: 20s
      timeout: 5s
      retries: 3
      start_period: 600s
    deploy:
      resources:
        limits:
          memory: 5g
    logging: *awslogs

  indexing_model_server:
    image: onyxdotapp/onyx-model-server:ONYX_VERSION_PLACEHOLDER
    env_file:
      - /opt/onyx/.env
    environment:
      - INDEXING_ONLY=True
    restart: unless-stopped
    volumes:
      - indexing_huggingface_model_cache:/app/.cache/huggingface/
      - indexing_model_server_logs:/var/log/onyx
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import urllib.request; urllib.request.urlopen('http://localhost:9000/api/health')",
        ]
      interval: 20s
      timeout: 5s
      retries: 3
      start_period: 600s
    deploy:
      resources:
        limits:
          memory: 5g
    logging: *awslogs

  nginx:
    image: nginx:1.25.5-alpine
    env_file:
      - /opt/onyx/.env
    depends_on:
      - api_server
      - web_server
    restart: unless-stopped
    ports:
      - "80:80"
    volumes:
      - /opt/onyx/nginx:/nginx-templates:ro
    command: /bin/sh /nginx-templates/run-nginx.sh
    healthcheck:
      test:
        [
          "CMD",
          "wget",
          "--quiet",
          "--tries=1",
          "--spider",
          "http://127.0.0.1/nginx-health",
        ]
      interval: 30s
      timeout: 10s
      retries: 5
      start_period: 30s
    logging: *awslogs

  code-interpreter:
    image: onyxdotapp/code-interpreter:CODE_INTERPRETER_VERSION_PLACEHOLDER
    command: ["bash", "./entrypoint.sh", "code-interpreter-api"]
    env_file:
      - /opt/onyx/.env
    restart: unless-stopped
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import json,urllib.request; r = json.load(urllib.request.urlopen('http://localhost:8000/health', timeout=5)); raise SystemExit(0 if r['status'] == 'ok' else 1)",
        ]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 120s
    # docker-out-of-docker execution mode, as upstream ships it
    user: root
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
    logging: *awslogs

volumes:
  api_server_logs:
  background_logs:
  inference_model_server_logs:
  indexing_model_server_logs:
  model_cache_huggingface:
  indexing_huggingface_model_cache:
```

Notes for the implementer:
- `depends_on` uses plain start ordering, not `service_healthy`, so `docker compose up -d` returns quickly and user data does the health polling with its own timeouts.
- The `awslogs` driver runs in the Docker daemon on the host and uses the instance role (no hop-limit concern). The instance role already has `logs:CreateLogStream` and `logs:PutLogEvents` on the app log group from the shared `Asg` construct.
- Compose reads `/opt/onyx/.env` for `${...}` interpolation because it is in the same directory as the compose file.

- [ ] **Step 4: Write `packer/files/nginx/app.conf.template`**

```nginx
# Onyx on AWS nginx config. Derived from upstream
# deployment/data/nginx/app.conf.template.no-letsencrypt (Onyx v4.9.0):
# TLS terminates at the ALB, so only the port-80 server block is kept and the
# optional MCP includes are removed.
server_tokens off;

log_format custom_main '$remote_addr - $remote_user [$time_local] "$request" '
                '$status $body_bytes_sent "$http_referer" '
                '"$http_user_agent" "$http_x_forwarded_for" '
                'rt=$request_time';

upstream api_server {
    server api_server:8080 fail_timeout=0;
}

upstream web_server {
    server web_server:3000 fail_timeout=0;
}

# WebSocket support: only set Connection "upgrade" for actual upgrade requests
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80 default_server;
    server_name ${DOMAIN};

    client_max_body_size 5G;

    proxy_connect_timeout ${NGINX_PROXY_CONNECT_TIMEOUT}s;
    proxy_send_timeout ${NGINX_PROXY_SEND_TIMEOUT}s;
    proxy_read_timeout ${NGINX_PROXY_READ_TIMEOUT}s;

    access_log /var/log/nginx/access.log custom_main;

    # Served directly by nginx; used by the container healthcheck.
    location = /nginx-health {
        access_log off;
        return 200 "ok\n";
    }

    location ~ ^/auth/saml(/.*)?$ {
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header Host $host;
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_redirect off;
        proxy_pass http://api_server;
    }

    location ~ ^/scim(/.*)?$ {
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header Host $host;
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_redirect off;
        proxy_pass http://api_server;
    }

    location ~ ^/(api|openapi.json)(/.*)?$ {
        rewrite ^/api(/.*)$ $1 break;

        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header Host $host;

        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_buffering off;
        proxy_redirect off;
        proxy_pass http://api_server;
    }

    location / {
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header Host $host;

        proxy_http_version 1.1;
        proxy_redirect off;
        proxy_pass http://web_server;
    }
}
```

`X-Forwarded-Proto` is hard-coded to `https` because the ALB always terminates TLS before reaching nginx; upstream used `$scheme`, which would say `http` here and break Onyx's redirect URLs.

- [ ] **Step 5: Write `packer/files/nginx/run-nginx.sh`**

```sh
#!/bin/sh
# Render the nginx config from the template using values from /opt/onyx/.env
# (passed in by compose env_file), then run nginx in the foreground.
set -e

export DOMAIN="${DOMAIN:-_}"
export NGINX_PROXY_CONNECT_TIMEOUT="${NGINX_PROXY_CONNECT_TIMEOUT:-300}"
export NGINX_PROXY_SEND_TIMEOUT="${NGINX_PROXY_SEND_TIMEOUT:-300}"
export NGINX_PROXY_READ_TIMEOUT="${NGINX_PROXY_READ_TIMEOUT:-300}"

rm -f /etc/nginx/conf.d/default.conf
# shellcheck disable=SC2016
envsubst '$DOMAIN $NGINX_PROXY_CONNECT_TIMEOUT $NGINX_PROXY_SEND_TIMEOUT $NGINX_PROXY_READ_TIMEOUT' \
  < /nginx-templates/app.conf.template > /etc/nginx/conf.d/app.conf

exec nginx -g 'daemon off;'
```

The official nginx image ships `envsubst`. Only the four listed variables are substituted, so nginx's own `$host`, `$remote_addr`, and friends survive.

- [ ] **Step 6: Write `packer/files/onyx.service`**

```ini
[Unit]
Description=Onyx (Docker Compose stack)
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/onyx
ExecStart=/usr/bin/docker compose -f /opt/onyx/docker-compose.yml up -d --remove-orphans
ExecStop=/usr/bin/docker compose -f /opt/onyx/docker-compose.yml down
TimeoutStartSec=900

[Install]
WantedBy=multi-user.target
```

- [ ] **Step 7: Run the compose tests**

Run: `make test-unit`
Expected: all `test_compose.py` tests PASS except `test_compose_interpolation_variables_are_written_by_user_data`, which still fails on the missing `user_data.sh` (fixed in Task 5).

- [ ] **Step 8: Checkpoint**

Report new files to Dylan (`Add Onyx compose stack, nginx template, systemd unit`).

---

### Task 3: Bedrock seed script

**Files:**
- Create: `packer/files/seed_bedrock.py`
- Test: `cdk/tests/unit/test_seed_script.py`

- [ ] **Step 1: Write the failing test**

`cdk/tests/unit/test_seed_script.py`:

```python
import py_compile
from pathlib import Path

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
                 "get_session_with_current_tenant", "SqlEngine.init_engine"):
        assert name in s, name
```

- [ ] **Step 2: Run to verify failure**

Run: `make test-unit`
Expected: `test_seed_script.py` FAILS with `FileNotFoundError`.

- [ ] **Step 3: Write `packer/files/seed_bedrock.py`**

```python
#!/usr/bin/env python3
"""Seed Amazon Bedrock as Onyx's default LLM provider.

Runs inside the api_server container on first boot (see cdk/onyx/user_data.sh):

    docker compose exec -T api_server python /opt/onyx/seed_bedrock.py

Idempotent: if any LLM provider already exists it exits 0 without changes, so
admin edits survive instance replacement. No credentials are stored; LiteLLM's
Bedrock client uses the boto3 default chain, which resolves to the EC2 instance
role through IMDSv2 (the launch template sets the hop limit to 2 for this).

UPSTREAM DEPENDENCIES — re-verify these against the pinned Onyx tag on every
upgrade (see CLAUDE.md "Upgrade Workflow"):
  onyx.db.engine.sql_engine.SqlEngine.init_engine(pool_size=..., max_overflow=...)
  onyx.db.engine.sql_engine.get_session_with_current_tenant()
  onyx.db.models.LLMProvider
  onyx.db.llm.upsert_llm_provider(LLMProviderUpsertRequest, Session) -> LLMProviderView
  onyx.db.llm.update_default_provider(provider_id, model_name, db_session)
  onyx.server.manage.llm.models.LLMProviderUpsertRequest
  onyx.server.manage.llm.models.ModelConfigurationUpsertRequest(name, is_visible)
Verified against Onyx v4.9.0.
"""
import os
import sys

from sqlalchemy import func, select

from onyx.db.engine.sql_engine import SqlEngine, get_session_with_current_tenant
from onyx.db.llm import update_default_provider, upsert_llm_provider
from onyx.db.models import LLMProvider
from onyx.server.manage.llm.models import (
    LLMProviderUpsertRequest,
    ModelConfigurationUpsertRequest,
)

PROVIDER_NAME = "Amazon Bedrock"


def main() -> int:
    region = os.environ["AWS_REGION_NAME"]
    model_id = os.environ["ONYX_SEED_BEDROCK_MODEL_ID"]

    SqlEngine.init_engine(pool_size=2, max_overflow=0)
    with get_session_with_current_tenant() as db_session:
        existing = db_session.scalar(select(func.count()).select_from(LLMProvider))
        if existing:
            print(f"seed_bedrock: {existing} LLM provider(s) already configured; nothing to do")
            return 0

        request = LLMProviderUpsertRequest(
            name=PROVIDER_NAME,
            provider="bedrock",
            api_key=None,
            custom_config={"AWS_REGION_NAME": region},
            is_public=True,
            model_configurations=[
                ModelConfigurationUpsertRequest(name=model_id, is_visible=True),
            ],
        )
        view = upsert_llm_provider(request, db_session)
        update_default_provider(view.id, model_id, db_session)
        print(f"seed_bedrock: created provider '{PROVIDER_NAME}' with default model {model_id} ({region})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - report and let user_data treat it as non-fatal
        print(f"seed_bedrock: WARNING: failed to seed Bedrock provider: {exc}", file=sys.stderr)
        sys.exit(1)
```

Why `AWS_REGION_NAME` as the custom-config key: upstream `onyx/llm/well_known_providers/constants.py` maps that exact key to LiteLLM's `aws_region_name`. `upsert_llm_provider` strips empty values and creates the CHAT flow for each model configuration, which `update_default_provider` then joins on.

- [ ] **Step 4: Run the tests**

Run: `make test-unit`
Expected: the three seed tests PASS.

**Amended during execution (Task 3 quality review):** the script as shipped also calls `SqlEngine.set_app_name("seed_bedrock")` before `init_engine` and prints `{type(exc).__name__}: {exc}` plus `traceback.print_exc()` in the WARNING path, since that log line is the whole failure story. `test_seed_script.py` additionally carries three behaviour tests that load the script against stub `onyx.*`/`sqlalchemy` modules (restoring `sys.modules` afterwards) and assert: skip when a provider exists; create-then-default with the exact request fields and `init_engine(pool_size=2, max_overflow=0)`; `KeyError` when the model env var is missing. **Amended again during Task 8 validation (Dylan's request to offer several models in the dropdown):** the seed now discovers the region's current Claude inference profiles via `bedrock:ListInferenceProfiles`, filtered to the default model's geography prefix and minus `EXCLUDED_MODEL_PATTERNS` (models Onyx v4.9.0's LiteLLM cannot drive with tools), registers them all with Bedrock display names, keeps `BedrockModelId` as default, and on later boots only adds missing models to the seeded provider. Eleven stub-module tests cover it. The repo files are the source of truth for the final text.

- [ ] **Step 5: Checkpoint**

Report to Dylan (`Add Bedrock seed script`).

---

### Task 4: Packer AMI build definition

**Files:**
- Create: `packer/ami.json`, `packer/ubuntu_2404_appinstall.sh`
- Test: `cdk/tests/unit/test_packer.py`

- [ ] **Step 1: Write the failing tests**

`cdk/tests/unit/test_packer.py`:

```python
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
    assert "arm64" in builder["source_ami_filter"]["filters"]["name"]
    assert builder["instance_type"].startswith("m7g.")
```

- [ ] **Step 2: Run to verify failure**

Run: `make test-unit`
Expected: `test_packer.py` FAILS (files missing).

- [ ] **Step 3: Write `packer/ami.json`**

```json
{
  "variables": {
    "aws_access_key": "{{env `AWS_ACCESS_KEY`}}",
    "aws_secret_key": "{{env `AWS_SECRET_KEY`}}",
    "version": "{{env `VERSION`}}"
  },
  "builders": [
    {
      "type": "amazon-ebs",
      "region": "us-east-1",
      "source_ami_filter": {
        "owners": ["099720109477"],
        "filters": {
          "name": "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-arm64-server-*",
          "virtualization-type": "hvm",
          "root-device-type": "ebs"
        },
        "most_recent": true
      },
      "instance_type": "m7g.xlarge",
      "ssh_username": "ubuntu",
      "ami_name": "ordinary-experts-patterns-onyx-{{user `version`}}-{{isotime \"20060102-0304\"}}",
      "launch_block_device_mappings": [{
        "device_name": "/dev/sda1",
        "volume_type": "gp3",
        "volume_size": 40,
        "delete_on_termination": true
      }]
    }
  ],
  "provisioners": [
    {
      "type": "shell",
      "inline": ["mkdir -p /tmp/onyx-files"]
    },
    {
      "type": "file",
      "source": "./packer/files/",
      "destination": "/tmp/onyx-files"
    },
    {
      "type": "shell",
      "execute_command": "{{.Vars}} sudo -S -E bash '{{.Path}}'",
      "script": "./packer/ubuntu_2404_appinstall.sh"
    }
  ],
  "post-processors": [
    [
      {
        "output": "manifest.json",
        "strip_path": true,
        "type": "manifest"
      }
    ]
  ]
}
```

The first provisioner creates the destination directory: Packer's `file` provisioner does not create it, and uploading a directory into a missing path produces garbage. The trailing slash on `source` copies the directory contents into `/tmp/onyx-files`. The file provisioner runs as the `ubuntu` SSH user; the main script runs under `sudo` and `cp`s the files to root-owned locations, so ownership of the uploads does not matter. The 40 GB root volume holds the four Onyx images (roughly 12 GB) plus the code-interpreter executor image.

- [ ] **Step 4: Write `packer/ubuntu_2404_appinstall.sh`**

```bash
SCRIPT_VERSION=1.10.3
SCRIPT_PREINSTALL=ubuntu_2204_2404_preinstall.sh
SCRIPT_POSTINSTALL=ubuntu_2204_2404_postinstall.sh
ONYX_VERSION=v4.9.0
CODE_INTERPRETER_VERSION=0.4.8

set -e

# preinstall steps
curl -sS -O "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_PREINSTALL"
chmod +x $SCRIPT_PREINSTALL
./$SCRIPT_PREINSTALL
rm $SCRIPT_PREINSTALL

# aws cloudwatch: system logs only. Container stdout/stderr goes to the
# application log group through the Docker awslogs driver (see docker-compose.yml).
cat <<EOF > /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json
{
  "agent": {
    "metrics_collection_interval": 60,
    "run_as_user": "root",
    "logfile": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log"
  },
  "metrics": {
    "metrics_collected": {
      "collectd": {
        "metrics_aggregation_interval": 60
      },
      "disk": {
        "measurement": ["used_percent"],
        "metrics_collection_interval": 60,
        "resources": ["*"]
      },
      "mem": {
        "measurement": ["mem_used_percent"],
        "metrics_collection_interval": 60
      }
    },
    "append_dimensions": {
      "ImageId": "\${aws:ImageId}",
      "InstanceId": "\${aws:InstanceId}",
      "InstanceType": "\${aws:InstanceType}",
      "AutoScalingGroupName": "\${aws:AutoScalingGroupName}"
    }
  },
  "logs": {
    "logs_collected": {
      "files": {
        "collect_list": [
          {
            "file_path": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/dpkg.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/dpkg.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/apt/history.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/apt/history.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/cloud-init.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/cloud-init.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/cloud-init-output.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/cloud-init-output.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/auth.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/auth.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/syslog",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/syslog",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/amazon/ssm/amazon-ssm-agent.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/amazon/ssm/amazon-ssm-agent.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/amazon/ssm/errors.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/amazon/ssm/errors.log",
            "timezone": "UTC"
          }
        ]
      }
    },
    "log_stream_name": "{instance_id}"
  }
}
EOF

# Install Docker CE + compose plugin (arm64 packages come from the same repo)
apt-get update
apt-get -y install ca-certificates curl gnupg lsb-release
mkdir -m 0755 -p /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(lsb_release -cs) stable" | tee /etc/apt/sources.list.d/docker.list > /dev/null
apt-get update
apt-get -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable docker

# Onyx runtime files (uploaded by the packer file provisioner)
mkdir -p /opt/onyx/nginx
cp /tmp/onyx-files/docker-compose.yml /opt/onyx/docker-compose.yml
cp /tmp/onyx-files/nginx/app.conf.template /opt/onyx/nginx/app.conf.template
cp /tmp/onyx-files/nginx/run-nginx.sh /opt/onyx/nginx/run-nginx.sh
cp /tmp/onyx-files/seed_bedrock.py /opt/onyx/seed_bedrock.py
cp /tmp/onyx-files/onyx.service /etc/systemd/system/onyx.service
rm -rf /tmp/onyx-files
chmod 644 /opt/onyx/docker-compose.yml /opt/onyx/nginx/app.conf.template /opt/onyx/seed_bedrock.py /etc/systemd/system/onyx.service
chmod 755 /opt/onyx/nginx/run-nginx.sh
sed -i "s/ONYX_VERSION_PLACEHOLDER/$ONYX_VERSION/g; s/CODE_INTERPRETER_VERSION_PLACEHOLDER/$CODE_INTERPRETER_VERSION/g" /opt/onyx/docker-compose.yml
if grep -q PLACEHOLDER /opt/onyx/docker-compose.yml; then
    echo "ERROR: unsubstituted placeholder in docker-compose.yml"; exit 1
fi
systemctl daemon-reload

# Pre-pull all images so first boot never waits on Docker Hub. The model-server
# image already contains the embedding model, so this is also the model download.
cd /opt/onyx
AWS_REGION=us-east-1 ASG_APP_LOG_GROUP=packer INSTANCE_ID=packer \
  docker compose -f /opt/onyx/docker-compose.yml pull

# Pre-pull the code-interpreter executor image: the API container pulls it on
# first start and only reports healthy once it is present. Run it once here.
docker run -d --name ci-prepull --user root \
  -v /var/run/docker.sock:/var/run/docker.sock \
  "onyxdotapp/code-interpreter:$CODE_INTERPRETER_VERSION" bash ./entrypoint.sh code-interpreter-api
for i in $(seq 1 60); do
    if docker exec ci-prepull python -c "import json,urllib.request; r = json.load(urllib.request.urlopen('http://localhost:8000/health', timeout=5)); raise SystemExit(0 if r['status'] == 'ok' else 1)" 2>/dev/null; then
        echo "code-interpreter executor image ready"; break
    fi
    sleep 5
done
docker rm -f ci-prepull
docker image ls

# post install steps
curl -sS -O "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_POSTINSTALL"
chmod +x "$SCRIPT_POSTINSTALL"
./"$SCRIPT_POSTINSTALL"
rm $SCRIPT_POSTINSTALL
```

**Amended during execution (Task 4 quality review):** the shipped script calls `./$SCRIPT_PREINSTALL --use-graviton` (without the flag the shared preinstall installs amd64 AWS CLI and CloudWatch agent and the arm64 build dies, as the PeerTube and BlueskyPDS scripts show); both `curl` downloads use `-fsS`; the executor pre-pull passes `-e PYTHON_EXECUTOR_DOCKER_IMAGE=onyxdotapp/python-executor-sci:$CODE_INTERPRETER_VERSION` and the compose `code-interpreter` service sets the same variable with the placeholder, so the sandbox image is pinned instead of floating on an untagged default and the baked image is the one the API looks for; the health loop sets `ready=true` and the script `exit 1`s with `docker logs ci-prepull` if it never becomes healthy. `test_packer.py` gained five tests covering these (graviton flag, every copied file exists, sed placeholders exist in the compose file, timeout fails the build, executor pin consistent) and the arm64 test now also asserts `noble`. The first AMI build then failed on the guard itself: `grep -q PLACEHOLDER` matched the compose file's header comment, so the guard now matches only `(ONYX_VERSION|CODE_INTERPRETER_VERSION)_PLACEHOLDER` and a test simulates the substitution against the guard regex. The repo files are the source of truth.

Notes: the compose `pull` needs dummy values for the three interpolated logging variables only to silence warnings; nothing starts. The executor pre-pull uses `docker run`, not compose, because the `awslogs` driver would refuse to start a container without a real log group during the build. `set -e` stops the build on any failure.

- [ ] **Step 5: Run the tests**

Run: `make test-unit`
Expected: `test_packer.py` PASSES.

- [ ] **Step 6: Checkpoint**

Report to Dylan (`Add packer AMI definition`).

---

### Task 5: First-boot user data

**Files:**
- Create: `cdk/onyx/user_data.sh`
- Test: `cdk/tests/unit/test_user_data.py`

Reminder: this file is a CloudFormation `Fn::Sub` template. `${Name}` and `${AWS::Region}` are CloudFormation substitutions. Bash variables must be written without braces (`$DB_PASSWORD`, `$1`) so CloudFormation leaves them alone. The shared `Asg` construct prepends the CloudWatch-agent start script and appends the reprovision-string line automatically; do not repeat them.

- [ ] **Step 1: Write the failing tests**

`cdk/tests/unit/test_user_data.py`:

```python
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
    assert "REDIS_HOST=${RedisCluster.RedisEndpoint.Address}" in block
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


def test_bedrock_seed_runs_after_health_and_is_non_fatal():
    s = UD.read_text()
    seed = s.index("seed_bedrock.py")
    assert s.index("/api/health") < seed
    assert "WARNING" in s[seed:seed + 400]
    assert "cfn-signal --exit-code $success --stack ${AWS::StackName} --resource Asg --region ${AWS::Region}" in s
```

- [ ] **Step 2: Run to verify failure**

Run: `make test-unit`
Expected: `test_user_data.py` FAILS with `FileNotFoundError`.

- [ ] **Step 3: Write `cdk/onyx/user_data.sh`**

```bash
#!/bin/bash

mkdir -p /opt/oe/patterns

# IMDSv2 instance id (used for CloudWatch log stream names)
IMDS_TOKEN=$(curl -sS -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
INSTANCE_ID=$(curl -sS -H "X-aws-ec2-metadata-token: $IMDS_TOKEN" http://169.254.169.254/latest/meta-data/instance-id)

get_secret() {
    aws secretsmanager get-secret-value --secret-id "$1" --region ${AWS::Region} --query SecretString --output text
}

# DB secret
DB_SECRET=$(get_secret "${DbSecretArn}")
DB_USERNAME=$(echo "$DB_SECRET" | jq -r .username)
DB_PASSWORD=$(echo "$DB_SECRET" | jq -r .password)

# SES instance secret (SMTP credential)
INSTANCE_SECRET=$(get_secret "${InstanceSecretArn}")
SMTP_USER=$(echo "$INSTANCE_SECRET" | jq -r .access_key_id)
SMTP_PASS=$(echo "$INSTANCE_SECRET" | jq -r .smtp_password)

# Application secrets
ENCRYPTION_KEY_SECRET=$(get_secret "${EncryptionKeySecretArn}" | jq -r .ENCRYPTION_KEY_SECRET)
USER_AUTH_SECRET=$(get_secret "${UserAuthSecretArn}" | jq -r .USER_AUTH_SECRET)
DB_READONLY_PASSWORD=$(get_secret "${DbReadonlySecretArn}" | jq -r .DB_READONLY_PASSWORD)

# Onyx environment. Read by docker compose (interpolation) and by every container (env_file).
umask 077
cat <<EOF > /opt/onyx/.env
# Generated by user data. Do not edit: the instance is replaced on stack updates.
AWS_REGION=${AWS::Region}
AWS_DEFAULT_REGION=${AWS::Region}
AWS_REGION_NAME=${AWS::Region}
INSTANCE_ID=$INSTANCE_ID
ASG_APP_LOG_GROUP=${AsgAppLogGroup}
ONYX_SEED_BEDROCK_MODEL_ID=${BedrockModelId}

AUTH_TYPE=basic
WEB_DOMAIN=https://${Hostname}
DOMAIN=${Hostname}
REQUIRE_EMAIL_VERIFICATION=${RequireEmailVerification}
ENCRYPTION_KEY_SECRET=$ENCRYPTION_KEY_SECRET
USER_AUTH_SECRET=$USER_AUTH_SECRET
SESSION_EXPIRE_TIME_SECONDS=604800

POSTGRES_HOST=${DbCluster.Endpoint.Address}
POSTGRES_PORT=5432
POSTGRES_USER=$DB_USERNAME
POSTGRES_PASSWORD=$DB_PASSWORD
POSTGRES_DB=onyx
DB_READONLY_USER=db_readonly_user
DB_READONLY_PASSWORD=$DB_READONLY_PASSWORD

REDIS_HOST=${RedisCluster.RedisEndpoint.Address}
REDIS_PORT=6379

OPENSEARCH_HOST=${OpenSearchServiceDomain.DomainEndpoint}
OPENSEARCH_REST_API_PORT=443
OPENSEARCH_USE_SSL=true
OPENSEARCH_VERIFY_CERTS=true
OPENSEARCH_AUTH_METHOD=iam
OPENSEARCH_AWS_REGION=${AWS::Region}
OPENSEARCH_AWS_SERVICE=es
USING_AWS_MANAGED_OPENSEARCH=true
OPENSEARCH_INDEX_NUM_SHARDS=1
OPENSEARCH_INDEX_NUM_REPLICAS=0

FILE_STORE_BACKEND=s3
S3_FILE_STORE_BUCKET_NAME=${AssetsBucketName}
S3_FILE_STORE_PREFIX=onyx-files

SMTP_SERVER=email-smtp.${AWS::Region}.amazonaws.com
SMTP_PORT=587
SMTP_USER=$SMTP_USER
SMTP_PASS=$SMTP_PASS
SMTP_STARTTLS=true
EMAIL_FROM=no-reply@${HostedZoneName}

MODEL_SERVER_HOST=inference_model_server
MODEL_SERVER_PORT=9000
INDEXING_MODEL_SERVER_HOST=indexing_model_server
CODE_INTERPRETER_BASE_URL=http://code-interpreter:8000
ENABLE_CRAFT=false
EOF
chmod 600 /opt/onyx/.env
umask 022

systemctl enable onyx.service
systemctl start onyx.service
success=$?

# wait_for URL MAX_RETRIES LABEL — polls through nginx on port 80 every 10s
wait_for() {
    local url=$1 max=$2 label=$3 i
    for ((i=1; i<=max; i++)); do
        if curl -fsS --max-time 10 "$url" >/dev/null 2>&1; then
            echo "$label is ready ($url)"
            return 0
        fi
        echo "Attempt $i/$max: $label not ready at $url; retrying in 10s..."
        sleep 10
    done
    echo "ERROR: $label did not become ready after $max attempts"
    return 1
}

if [ $success -eq 0 ]; then
    wait_for "http://127.0.0.1/nginx-health" 30 "nginx" && \
    wait_for "http://127.0.0.1/api/health" 90 "Onyx API (migrations + startup)" && \
    wait_for "http://127.0.0.1/" 30 "Onyx web UI"
    success=$?
else
    echo "onyx.service failed to start; skipping health checks"
fi

# Seed Amazon Bedrock as the default LLM provider. Non-fatal: the admin can add a
# provider in the UI, whereas a rolled-back stack cannot be recovered.
if [ $success -eq 0 ]; then
    if ! docker compose -f /opt/onyx/docker-compose.yml exec -T api_server python /opt/onyx/seed_bedrock.py; then
        echo "WARNING: Bedrock seed failed; configure an LLM provider under Admin > Language Models in the Onyx UI"
    fi
fi

echo "Signaling CloudFormation (success=$success)"
cfn-signal --exit-code $success --stack ${AWS::StackName} --resource Asg --region ${AWS::Region}
```

Timing: the API wait allows 15 minutes (90 × 10 s) for Alembic migrations on a fresh Aurora cluster; the ASG creation policy in the stack is 30 minutes.

**Amended during execution (Task 5 quality review):** the shipped script adds a `require NAME VALUE` helper that signals CloudFormation failure and exits immediately if any fetched secret value is empty or the literal `null`, called for all seven values before the `.env` is written (otherwise a bad fetch surfaces only as a 15-minute API timeout); the two IMDS `curl` calls use `-fsS --retry 3`; `jq` reads secrets from here-strings rather than `echo` pipes. `test_user_data.py` gained `test_no_tracing_and_no_secret_echo` and `test_every_fetched_secret_is_required_before_use`, and the seed-order test anchors on the `exec -T api_server` line. The repo files are the source of truth.

**Amended again during Task 8:** the readiness chain also waits for the two model-server containers' compose healthchecks (`wait_healthy`, `docker inspect` status `healthy`) after the web UI check; without it the instance signalled ready while search and indexing still failed for a few minutes. `test_model_servers_must_be_healthy_before_signaling` covers it.

Value safety: Compose's env-file parser expands `$` inside values. Every value written here is safe today (`Secret` and `DbSecret` exclude `$` and all punctuation; the SES SMTP password is base64). If a future value could contain `$`, quote it in the heredoc or escape it as `$$`.

- [ ] **Step 4: Run all unit tests**

Run: `make test-unit`
Expected: `test_user_data.py` PASSES and the previously red `test_compose_interpolation_variables_are_written_by_user_data` now PASSES.

- [ ] **Step 5: Checkpoint**

Report to Dylan (`Add first-boot user data`).

---

### Task 6: CDK stack

**Files:**
- Create: `cdk/onyx/onyx_stack.py`
- Test: `cdk/tests/unit/test_onyx_stack.py`

- [ ] **Step 1: Pick the default Bedrock model ID and confirm the OpenSearch engine version**

Run (host, with the dev profile):

```bash
aws bedrock list-inference-profiles --region us-east-1 --profile oe-patterns-dev \
  --query "inferenceProfileSummaries[?contains(inferenceProfileId,'anthropic.claude-sonnet')].[inferenceProfileId,inferenceProfileName]" --output table
aws opensearch list-versions --region us-east-1 --profile oe-patterns-dev --output text | tr '\t' '\n' | grep OpenSearch_3
```

Choose the newest `us.anthropic.claude-sonnet-*` cross-region profile ID listed and use it as `BEDROCK_DEFAULT_MODEL_ID`. Confirm `OpenSearch_3.5` is in the second command's output (if it is gone, use the newest 3.x listed and update `OPENSEARCH_ENGINE_VERSION`).

Regional caveat, which the parameter description and README must state: a `us.` inference profile is invokable only from US regions. Customers deploying in Europe or Asia-Pacific must set `BedrockModelId` to the matching `eu.` or `apac.` profile (or a plain regional model ID) for their stack region. The seed does not validate the model; a wrong value shows up as a failed "Test" on the provider in the admin UI, which the README explains how to fix.

- [ ] **Step 2: Write the failing tests**

`cdk/tests/unit/test_onyx_stack.py`:

```python
import aws_cdk as core
import aws_cdk.assertions as assertions
from aws_cdk.assertions import Match

from onyx.onyx_stack import OnyxStack, BEDROCK_DEFAULT_MODEL_ID, OPENSEARCH_ENGINE_VERSION


def synth():
    app = core.App()
    stack = OnyxStack(app, "onyx")
    return assertions.Template.from_stack(stack)


def _launch_template(t):
    lts = t.find_resources("AWS::EC2::LaunchTemplate")
    assert len(lts) == 1
    return next(iter(lts.values()))


def test_application_parameters():
    t = synth()
    t.has_parameter("BedrockModelId", {"Type": "String", "Default": BEDROCK_DEFAULT_MODEL_ID})
    t.has_parameter("RequireEmailVerification", {"Default": "false", "AllowedValues": ["true", "false"]})


def test_containers_can_reach_the_instance_role_through_imdsv2():
    md = _launch_template(synth())["Properties"]["LaunchTemplateData"]["MetadataOptions"]
    assert md == {"HttpTokens": "required", "HttpPutResponseHopLimit": 2}


def test_opensearch_domain_is_managed_https_and_scoped_to_instance_role():
    d = synth().find_resources("AWS::OpenSearchService::Domain")["OpenSearchServiceDomain"]["Properties"]
    assert d["EngineVersion"] == OPENSEARCH_ENGINE_VERSION
    assert d["DomainEndpointOptions"]["EnforceHTTPS"] is True
    statement = d["AccessPolicies"]["Statement"][0]
    assert statement["Action"] == "es:ESHttp*"
    assert statement["Principal"] == {"AWS": {"Fn::GetAtt": ["AsgInstanceRole", "Arn"]}}


def test_instance_role_policies():
    policies = synth().to_json()["Resources"]["AsgInstanceRole"]["Properties"]["Policies"]
    names = [p["PolicyName"] for p in policies]
    for name in ("AllowReadFromSecretsManager", "AllowBedrock", "AllowOpenSearchHttp", "AllowFilesBucket"):
        assert name in names, names
    bedrock = next(p for p in policies if p["PolicyName"] == "AllowBedrock")
    actions = bedrock["PolicyDocument"]["Statement"][0]["Action"]
    assert set(actions) == {
        "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream",
        "bedrock:ListFoundationModels", "bedrock:ListInferenceProfiles", "bedrock:GetInferenceProfile",
    }


def test_alb_targets_http_80_with_api_health_check():
    synth().has_resource_properties("AWS::ElasticLoadBalancingV2::TargetGroup", Match.object_like({
        "Port": 80,
        "Protocol": "HTTP",
        "HealthCheckPath": "/api/health",
    }))


def test_instance_is_stateless():
    synth().resource_count_is("AWS::EC2::Volume", 0)


def test_alb_idle_timeout_matches_nginx_proxy_timeouts():
    synth().has_resource_properties("AWS::ElasticLoadBalancingV2::LoadBalancer", Match.object_like({
        "LoadBalancerAttributes": Match.array_with([
            {"Key": "idle_timeout.timeout_seconds", "Value": "300"}
        ])
    }))


def test_three_application_secrets_exist():
    secrets = synth().find_resources("AWS::SecretsManager::Secret")
    for logical_id in ("EncryptionKeySecretSecret", "UserAuthSecretSecret", "DbReadonlySecretSecret"):
        assert logical_id in secrets, list(secrets)


def test_user_data_receives_every_variable_it_substitutes():
    variables = _launch_template(synth())["Properties"]["LaunchTemplateData"]["UserData"]["Fn::Base64"]["Fn::Sub"][1]
    for name in ("AssetsBucketName", "BedrockModelId", "DbSecretArn", "DbReadonlySecretArn",
                 "EncryptionKeySecretArn", "HostedZoneName", "Hostname", "InstanceSecretArn",
                 "RequireEmailVerification", "UserAuthSecretArn"):
        assert name in variables, name


def test_asg_waits_for_database_and_search_domain():
    asg = synth().to_json()["Resources"]["Asg"]
    assert "DbPrimaryInstance" in asg["DependsOn"]
    assert "OpenSearchServiceDomain" in asg["DependsOn"]
    assert asg["CreationPolicy"]["ResourceSignal"]["Timeout"] == "PT30M"


def test_lambda_runtimes_are_supported():
    t = synth().to_json()
    runtimes = {r["Properties"]["Runtime"] for r in t["Resources"].values() if r["Type"] == "AWS::Lambda::Function"}
    assert runtimes and "python3.10" not in runtimes
```

If `test_asg_waits_for_database_and_search_domain` fails only on the logical ID of the Aurora instance, read `aurora_cluster.py` for the `override_logical_id` of the primary instance and fix the assertion; the dependency itself is set in Step 4.

- [ ] **Step 3: Run to verify failure**

Run: `make test-unit`
Expected: `test_onyx_stack.py` FAILS with `ModuleNotFoundError: No module named 'onyx.onyx_stack'`.

- [ ] **Step 4: Write `cdk/onyx/onyx_stack.py`**

```python
import os
import subprocess

from aws_cdk import (
    Aws,
    aws_iam,
    CfnOutput,
    CfnParameter,
    Stack
)
from constructs import Construct

from oe_patterns_cdk_common.alb import Alb
from oe_patterns_cdk_common.asg import Asg
from oe_patterns_cdk_common.assets_bucket import AssetsBucket
from oe_patterns_cdk_common.aurora_cluster import AuroraPostgresql
from oe_patterns_cdk_common.db_secret import DbSecret
from oe_patterns_cdk_common.dns import Dns
from oe_patterns_cdk_common.elasticache_cluster import ElasticacheRedis
from oe_patterns_cdk_common.open_search_service import OpenSearchService
from oe_patterns_cdk_common.secret import Secret
from oe_patterns_cdk_common.ses import Ses
from oe_patterns_cdk_common.util import Util
from oe_patterns_cdk_common.vpc import Vpc

if 'TEMPLATE_VERSION' in os.environ:
    template_version = os.environ['TEMPLATE_VERSION']
else:
    try:
        template_version = subprocess.check_output(["git", "describe", "--always"]).strip().decode('ascii')
    except:
        template_version = "CICD"

AMI_ID = "ami-REPLACEME"  # set by Task 8 after the first `make ami-ec2-build`
NEXT_RELEASE_PREFIX = "v100"
# Cross-region inference profile chosen in Task 6 Step 1.
BEDROCK_DEFAULT_MODEL_ID = "us.anthropic.claude-sonnet-REPLACEME"
# Latest 3.x listed by `aws opensearch list-versions` at implementation time; must be >= 2.9
# for the k-NN and neural-search plugins Onyx uses. Confirmed by taskcat (Task 8).
OPENSEARCH_ENGINE_VERSION = "OpenSearch_3.5"


class OnyxStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        vpc = Vpc(self, "Vpc")

        self.bedrock_model_id_param = CfnParameter(
            self,
            "BedrockModelId",
            default=BEDROCK_DEFAULT_MODEL_ID,
            description="Required: Amazon Bedrock model ID or inference profile ID seeded as the default chat model. The default is a US cross-region profile and only works in US regions; in Europe or Asia-Pacific use the matching eu. or apac. profile for your region. Enable access to the model in the Bedrock console for this region before first use."
        )
        self.require_email_verification_param = CfnParameter(
            self,
            "RequireEmailVerification",
            allowed_values=["true", "false"],
            default="false",
            description="Optional: Require new users to verify their email address via SES before signing in. Leave 'false' until your SES account is out of the sandbox, or the first admin cannot complete registration."
        )

        dns = Dns(self, "Dns")

        bucket = AssetsBucket(self, "AssetsBucket")

        redis = ElasticacheRedis(self, "Redis", vpc=vpc)

        ses = Ses(
            self,
            "Ses",
            hosted_zone_name=dns.route_53_hosted_zone_name_param.value_as_string
        )

        db_secret = DbSecret(self, "DbSecret", username="onyx")
        db = AuroraPostgresql(
            self,
            "Db",
            database_name="onyx",
            db_secret=db_secret,
            vpc=vpc
        )

        # The shared Secret construct generates one random value per secret.
        encryption_key_secret = Secret(
            self,
            "EncryptionKeySecret",
            generate_string_key="ENCRYPTION_KEY_SECRET",
            secret_string_template="{}",
            password_length=64
        )
        user_auth_secret = Secret(
            self,
            "UserAuthSecret",
            generate_string_key="USER_AUTH_SECRET",
            secret_string_template="{}",
            password_length=64
        )
        db_readonly_secret = Secret(
            self,
            "DbReadonlySecret",
            generate_string_key="DB_READONLY_PASSWORD",
            secret_string_template="{}",
            password_length=32
        )

        # Instance role policies. Bedrock's list actions feed the admin UI's model
        # picker (Onyx fetches Bedrock models from the AWS API), not only the seed.
        bedrock_policy = aws_iam.CfnRole.PolicyProperty(
            policy_document=aws_iam.PolicyDocument(
                statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=[
                            "bedrock:InvokeModel",
                            "bedrock:InvokeModelWithResponseStream",
                            "bedrock:ListFoundationModels",
                            "bedrock:ListInferenceProfiles",
                            "bedrock:GetInferenceProfile"
                        ],
                        resources=["*"]
                    )
                ]
            ),
            policy_name="AllowBedrock"
        )
        # domain/* rather than the domain ARN: referencing the domain here while the
        # domain's access policy references this role would be a circular dependency.
        opensearch_policy = aws_iam.CfnRole.PolicyProperty(
            policy_document=aws_iam.PolicyDocument(
                statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=["es:ESHttp*"],
                        resources=[f"arn:{Aws.PARTITION}:es:{Aws.REGION}:{Aws.ACCOUNT_ID}:domain/*"]
                    )
                ]
            ),
            policy_name="AllowOpenSearchHttp"
        )
        bucket_policy = aws_iam.CfnRole.PolicyProperty(
            policy_document=aws_iam.PolicyDocument(
                statements=[
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=[
                            "s3:AbortMultipartUpload",
                            "s3:DeleteObject",
                            "s3:GetObject",
                            "s3:ListMultipartUploadParts",
                            "s3:PutObject"
                        ],
                        resources=[f"{bucket.assets_bucket_arn}/*"]
                    ),
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=[
                            "s3:GetBucketLocation",
                            "s3:ListBucket",
                            "s3:ListBucketMultipartUploads"
                        ],
                        resources=[bucket.assets_bucket_arn]
                    )
                ]
            ),
            policy_name="AllowFilesBucket"
        )

        with open("onyx/user_data.sh") as f:
            user_data = f.read()
        asg = Asg(
            self,
            "Asg",
            additional_iam_role_policies=[bedrock_policy, opensearch_policy, bucket_policy],
            ami_id=AMI_ID,
            ami_id_param_name_suffix=NEXT_RELEASE_PREFIX,
            create_and_update_timeout_minutes=30,
            default_instance_type="m7g.xlarge",
            excluded_instance_families=["a1", "t4g"],
            imds_hop_limit=2,
            root_volume_size=40,
            secret_arns=[
                db_secret.secret_arn(),
                ses.secret_arn(),
                encryption_key_secret.secret_arn(),
                user_auth_secret.secret_arn(),
                db_readonly_secret.secret_arn()
            ],
            singleton=True,
            user_data_contents=user_data,
            user_data_variables={
                "AssetsBucketName": bucket.bucket_name(),
                "BedrockModelId": self.bedrock_model_id_param.value_as_string,
                "DbReadonlySecretArn": db_readonly_secret.secret_arn(),
                "DbSecretArn": db_secret.secret_arn(),
                "EncryptionKeySecretArn": encryption_key_secret.secret_arn(),
                "HostedZoneName": dns.route_53_hosted_zone_name_param.value_as_string,
                "Hostname": dns.hostname(),
                "InstanceSecretArn": ses.secret_arn(),
                "RequireEmailVerification": self.require_email_verification_param.value_as_string,
                "UserAuthSecretArn": user_auth_secret.secret_arn()
            },
            vpc=vpc
        )

        # Constructed after the ASG because its access policy names the instance role.
        # user_data.sh references ${OpenSearchServiceDomain.DomainEndpoint} by logical ID.
        oss = OpenSearchService(
            self,
            "OpenSearchService",
            access_principal_arns=[asg.iam_instance_role.attr_arn],
            default_instance_type="m6g.large.search",
            enforce_https=True,
            engine_version=OPENSEARCH_ENGINE_VERSION,
            vpc=vpc
        )

        asg.asg.node.add_dependency(db.db_primary_instance)
        asg.asg.node.add_dependency(oss.domain)
        asg.asg.node.add_dependency(ses.generate_smtp_password_custom_resource)
        Util.add_sg_ingress(db, asg.sg)
        Util.add_sg_ingress(redis, asg.sg)
        Util.add_sg_ingress(oss, asg.sg)

        alb = Alb(
            self,
            "Alb",
            asg=asg,
            health_check_path="/api/health",
            target_group_https=False,
            vpc=vpc
        )
        asg.asg.target_group_arns = [alb.target_group.ref]
        # nginx proxies with 300s timeouts; the ALB default idle timeout of 60s would cut long
        # non-streaming requests (connector tests, large uploads) first. Match them.
        alb.alb.add_property_override("LoadBalancerAttributes", [
            {"Key": "idle_timeout.timeout_seconds", "Value": "300"}
        ])

        dns.add_alb(alb)

        CfnOutput(
            self,
            "FirstUseInstructions",
            description="Instructions for getting started",
            value="Open the DnsSiteUrlOutput link and register the first user; that account becomes the admin. Amazon Bedrock is pre-configured as the default LLM using the BedrockModelId parameter: enable access to that model in the Bedrock console for this region, then start chatting. Add connectors under Admin > Connectors."
        )

        parameter_groups = [
            {
                "Label": {
                    "default": "Application Config"
                },
                "Parameters": [
                    self.bedrock_model_id_param.logical_id,
                    self.require_email_verification_param.logical_id
                ]
            }
        ]
        parameter_groups += alb.metadata_parameter_group()
        parameter_groups += bucket.metadata_parameter_group()
        parameter_groups += db_secret.metadata_parameter_group()
        parameter_groups += db.metadata_parameter_group()
        parameter_groups += dns.metadata_parameter_group()
        parameter_groups += redis.metadata_parameter_group()
        parameter_groups += oss.metadata_parameter_group()
        parameter_groups += asg.metadata_parameter_group()
        parameter_groups += ses.metadata_parameter_group()
        parameter_groups += encryption_key_secret.metadata_parameter_group()
        parameter_groups += user_auth_secret.metadata_parameter_group()
        parameter_groups += db_readonly_secret.metadata_parameter_group()
        parameter_groups += vpc.metadata_parameter_group()

        self.template_options.metadata = {
            "OE::Patterns::TemplateVersion": template_version,
            "AWS::CloudFormation::Interface": {
                "ParameterGroups": parameter_groups,
                "ParameterLabels": {
                    self.bedrock_model_id_param.logical_id: {
                        "default": "Bedrock Model ID"
                    },
                    self.require_email_verification_param.logical_id: {
                        "default": "Require Email Verification"
                    },
                    **alb.metadata_parameter_labels(),
                    **bucket.metadata_parameter_labels(),
                    **db_secret.metadata_parameter_labels(),
                    **db.metadata_parameter_labels(),
                    **dns.metadata_parameter_labels(),
                    **redis.metadata_parameter_labels(),
                    **oss.metadata_parameter_labels(),
                    **asg.metadata_parameter_labels(),
                    **ses.metadata_parameter_labels(),
                    **encryption_key_secret.metadata_parameter_labels(),
                    **user_auth_secret.metadata_parameter_labels(),
                    **db_readonly_secret.metadata_parameter_labels(),
                    **vpc.metadata_parameter_labels()
                }
            }
        }
```

Replace the two `REPLACEME` values: `BEDROCK_DEFAULT_MODEL_ID` now (from Step 1); `AMI_ID` in Task 8.

**Amended during execution (Task 6 quality review):** the shipped stack excludes `c7g` as well and passes `excluded_instance_sizes=[".medium", ".large"]` so the `AsgInstanceType` list contains only sizes with 16 GB or more; `AllowBedrock` is two statements (list actions on `*`; invoke and `GetInferenceProfile` scoped to `foundation-model/*` in any region plus this account's `inference-profile/*` and `application-inference-profile/*`); the three `Secret` constructs are named `EncryptionKey`, `UserAuth`, `DbReadonly` so their logical IDs are `EncryptionKeySecret` etc. and the console labels read cleanly; the ALB idle timeout is set through the typed `load_balancer_attributes` property rather than `add_property_override`; plan-step references in comments were replaced with the facts they stood for; the `RequireEmailVerification` description reads "otherwise the first admin cannot complete registration". Tests were extended accordingly (instance-type list, SG ingress rules, root volume, SES dependency, secret generation settings, first-use output). The repo files are the source of truth.

- [ ] **Step 5: Run the unit tests**

Run: `make test-unit`
Expected: all tests PASS. All helper names and logical IDs used above (`Secret.metadata_parameter_group()`, `DbPrimaryInstance`, `RedisCluster`, `OpenSearchServiceDomain`, `AllowReadFromSecretsManager`) were verified against cdk-common during planning, so a failure here points at a typo in the new code rather than at the shared constructs.

- [ ] **Step 6: Synthesize the template**

Run: `make synth-to-file`
Expected: `dist/template.yaml` written with no CDK errors. (`make lint` needs `test/main-test/.taskcat.yml`, which Task 7 writes; lint runs in Task 7 Step 7.)

- [ ] **Step 7: Checkpoint**

Report to Dylan (`Add Onyx CDK stack`).

---

### Task 7: Docs, marketplace config, taskcat config

**Files:** `README.md`, `CHANGELOG.md`, `CLAUDE.md`, `marketplace_config.yaml`, `test/main-test/.taskcat.yml`, `diagram.png`

- [ ] **Step 1: Write `test/main-test/.taskcat.yml`**

```yaml
general:
  s3_bucket: github-user-and-bucket-taskcatbucket-2zppaw3wi3sx
project:
  name: oe-patterns-onyx
  regions:
  - us-east-1
  template: ./template.yaml
tests:
  allResources:
    parameters:
      AlbCertificateArn: arn:aws:acm:us-east-1:992593896645:certificate/943928d7-bfce-469c-b1bf-11561024580e
      AlbIngressCidr: 0.0.0.0/0
      DnsHostname: "oe-patterns-onyx-taskcat-$[taskcat_random-string].dev.patterns.ordinaryexperts.com"
      DnsRoute53HostedZoneName: dev.patterns.ordinaryexperts.com
      OpenSearchServiceCreateServiceLinkedRole: "false"
      SesCreateDomainIdentity: "false"
```

`OpenSearchServiceCreateServiceLinkedRole="false"` matches Mastodon's config (the dev account has the role). **Corrected during Task 8:** the dev account has no verified SES domain identity, so `make deploy` passes `SesCreateDomainIdentity="true"` (the dev stack owns the identity); taskcat keeps `"false"` to avoid a second identity for the same domain.

- [ ] **Step 2: Write `CHANGELOG.md`**

```markdown
# Unreleased

* Initial release: Onyx v4.9.0 (community edition) with Aurora PostgreSQL 15, ElastiCache Redis 7, S3 file store, Amazon OpenSearch Service (IAM auth), SES email, Amazon Bedrock pre-wired as the default LLM, and the Onyx code interpreter. Graviton (arm64) AMI on Ubuntu 24.04.
* Regions omitted from the family's standard list because Amazon Bedrock or OpenSearch Service is not offered there: <paste the "dropped" output from Task 1 Step 1b, or "none">.
```

- [ ] **Step 3: Write `marketplace_config.yaml`**

Copy `aws-marketplace-oe-patterns-open-webui/marketplace_config.yaml`, then change:
- `product_id: ""` and `product_code: ""` (filled in after the product is created in the Marketplace portal)
- `template_pattern: "onyx"`
- `recommended_instance_type: "m7g.xlarge"`
- `architecture_diagram_url: "https://ordinary-experts-aws-marketplace-pattern-artifacts.s3.amazonaws.com/onyx/1.0.0/diagram.png"`
- `usage_instructions` URL to this repo
- `product_title: "Onyx on AWS by FOSSonCloud"`, `logo_url: ""` (set when marketing assets exist)
- `short_description` and `long_description` rewritten for Onyx (open-source AI knowledge assistant: chat, RAG over 50+ connectors, agents; managed data services; Bedrock; no API keys required). Keep the structure (KEY FEATURES list, etc.) from Open WebUI's file.

- [ ] **Step 4: Architecture diagram stand-in**

The family keeps `diagram.png` at the repo root and publishes it with `make publish-diagram`. Dylan produces the diagrams by hand (same tool as the other patterns). Until the final image exists, copy `aws-marketplace-oe-patterns-discourse/diagram.png` to `diagram.png` as a stand-in so the README image and the marketplace config URL are not dangling, and add the line `* TODO: replace diagram.png (currently the Discourse diagram) with the Onyx architecture: ALB → EC2 (7 containers) → Aurora, ElastiCache, OpenSearch Service, S3, SES, Bedrock.` to the top of `CHANGELOG.md`'s Unreleased section so it cannot be forgotten at release time.

- [ ] **Step 5: Write `README.md`**

Sections, in this order, each a few paragraphs:
1. Title, one-line description, link to upstream and to the OE patterns site.
2. **Overview**: what you get (Onyx Standard mode behind HTTPS; managed Aurora/Redis/OpenSearch/S3/SES; Bedrock default LLM; code interpreter enabled).
3. **Architecture**: `![diagram](diagram.png)` plus a bullet list of resources and the statelessness note.
4. **Deployment**: required parameters (ACM cert, hosted zone, hostname); the `BedrockModelId` parameter with **how to enable model access in the Bedrock console** (Model access page, request access to the chosen model in the stack region) and the **regional rule**: the default `us.` profile works only in US regions, EU and APAC deployments must pass the `eu.`/`apac.` profile for their region, and a wrong value shows as a failed "Test" under Admin > Language Models where it can be corrected; SES sandbox note tied to `RequireEmailVerification`.
5. **First use**: register first user = admin; where to find LLM providers and connectors in the Admin UI.
6. **Sizing**: `m7g.xlarge` default; OpenSearch `m6g.large.search` default and the upstream rule of thumb (about 2 GB OpenSearch memory per GB of indexed source documents at small scale, disk about 1.45× source data).
7. **Security notes**: ALB ingress CIDR; code interpreter mounts the host Docker socket (root-equivalent on the single-tenant instance); all secrets in Secrets Manager; S3 and OpenSearch access via the instance role only.
8. **Operations**: logs (system log group via CloudWatch agent; container logs in the application log group as `<instance-id>-onyx-<service>-1` streams), `systemctl status onyx`, `docker compose -f /opt/onyx/docker-compose.yml ps` via Session Manager; instance replacement via `AsgReprovisionString`.
9. **Upgrading**: link to `aws-marketplace-utilities/UPGRADE.md` and this repo's `CLAUDE.md`.

- [ ] **Step 6: Write `CLAUDE.md`**

Model it on `aws-marketplace-oe-patterns-open-webui/CLAUDE.md` (Project Overview, Upgrade Workflow, Development Environment, Common Commands, Architecture, Debugging). Pattern-specific content that must be present:

- **Upgrade Workflow** checklist:
  1. Bump `ONYX_VERSION` and `CODE_INTERPRETER_VERSION` in `packer/ubuntu_2404_appinstall.sh` (code-interpreter tag = whatever the new Onyx tag pins in `deployment/docker_compose/docker-compose.template.yml`).
  2. Diff upstream `deployment/docker_compose/docker-compose.template.yml` and `deployment/data/nginx/app.conf.template.no-letsencrypt` at the new tag against `packer/files/docker-compose.yml` and `packer/files/nginx/app.conf.template`; port relevant changes (new env vars, health checks, routes).
  3. Re-verify every function and model named in the header of `packer/files/seed_bedrock.py` against the new tag (`backend/onyx/db/llm.py`, `backend/onyx/server/manage/llm/models.py`, `backend/onyx/db/engine/sql_engine.py`); update the "Verified against" line.
  4. Check `backend/onyx/configs/app_configs.py` for renamed env vars used in `cdk/onyx/user_data.sh` (`test_user_data.py` lists them).
  5. Then follow `UPGRADE.md` phases 3 onward.
- **Architecture**: the seven containers, the `.env` contract, statelessness, IMDS hop limit 2, OpenSearch IAM auth (`OPENSEARCH_AUTH_METHOD=iam`), why shards=1/replicas=0, why `X-Forwarded-Proto` is hard-coded.
- **Common Commands**: `make test-unit`, `make synth-to-file`, `make lint`, `make deploy`, `make destroy`, `make ami-ec2-build TEMPLATE_VERSION=…`, `make test-main`.
- **Debugging**: the CloudWatch log group lookup snippet from Open WebUI's CLAUDE.md, plus "container logs are streams named `<instance-id>-onyx-<service>-1` in the application log group".
- **Operational notes** (from the Task 2 review): compose memory limits sum to 24g on a 16 GB instance and are ceilings, not reservations; nginx resolves upstreams at start, so after recreating a backend container by hand run `docker compose restart nginx` (`systemctl restart onyx` does a full down/up and is unaffected); `X-Real-IP` is the ALB's address, use `X-Forwarded-For` for the client; the code-interpreter container runs as root with the Docker socket and receives the full `.env`, matching upstream and accepted in the spec; the ALB idle timeout is raised to 300s to match nginx's proxy timeouts.

- [ ] **Step 7: Run the unit tests and lint once more**

Run: `make test-unit && make lint`
Expected: PASS / no lint errors.

- [ ] **Step 8: Checkpoint**

Report to Dylan (`Add docs, marketplace config, taskcat config`).

---

### Task 8: Dev AMI, deploy, verify, taskcat

This task spends real AWS money (Aurora, OpenSearch, m7g.xlarge). Each step says when to tear down.

- [ ] **Step 1: Export dev credentials**

```bash
cd /home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-onyx
eval "$(aws configure export-credentials --profile oe-patterns-dev --format env)"
export AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1
```

- [ ] **Step 2: Build the dev AMI**

Run: `make ami-ec2-build TEMPLATE_VERSION=1.0.0-dev`
Expected: packer finishes with `--> amazon-ebs: AMIs were created: us-east-1: ami-0…`; `manifest.json` holds the ID. Build time is dominated by image pulls (about 15 minutes). If the executor pre-pull loop times out, inspect `logs/ami-build-*.log` for the code-interpreter container output.

- [ ] **Step 3: Set `AMI_ID`**

Edit `cdk/onyx/onyx_stack.py`: `AMI_ID = "ami-0…"  # ordinary-experts-patterns-onyx-1.0.0-dev-<timestamp> (dev)`.

Run: `make test-unit`
Expected: PASS.

- [ ] **Step 4: Deploy to the dev account**

Run: `make deploy`
Expected: stack `oe-patterns-onyx-<user>` reaches `CREATE_COMPLETE` in roughly 20 minutes (17 minutes measured on the first dev deploy; OpenSearch domain creation is the long pole). If the ASG times out, use the `debugging-ec2-user-data` skill: the system log group holds `cloud-init-output.log`, where the `wait_for` messages and the seed output appear.

- [ ] **Step 5: Manual verification checklist**

Record each result in `docs/superpowers/plans/2026-10-09-verification-notes.md` as you go.

**Amended during execution:** items 1 to 4 and the Bedrock part of 3 are automated by `test/integration/` (added during Task 8; see CLAUDE.md Testing). Run `make test-integration-all` with `TEST_BASE_URL` and `TEST_STACK_NAME` exported first, then do the remaining manual items (5 to 11) by hand or via the browser tools.

1. Open `https://onyx-<user>.dev.patterns.ordinaryexperts.com`. The Onyx login page loads over HTTPS.
2. Register a user. Sign in; the account is admin (Admin panel visible).
3. Admin > Language Models: provider "Amazon Bedrock" exists, is default, model = `BedrockModelId`. Click "Test" on the provider. Expected: success. If it fails with an access-denied message, enable the model in the Bedrock console (dev account, us-east-1) and retry; that is the documented customer step, not a bug.
4. Start a chat and send a message. A streamed reply arrives.
5. Upload a file in chat. Then `aws s3 ls s3://<AssetsBucketName>/onyx-files/ --recursive --profile oe-patterns-dev` shows new objects.
6. Admin > Connectors: add a Web connector for `https://docs.onyx.app/` (small crawl). Wait for the indexing run to succeed. Then via Session Manager on the instance:
   ```bash
   sudo docker compose -f /opt/onyx/docker-compose.yml logs --tail 50 background | grep -i -E "indexed|opensearch"
   ```
   and confirm a search-enabled chat cites the docs.
7. Admin > Users: invite a user by email; or use "Forgot password" on the login page. An email arrives via SES (to a verified address while the account is sandboxed).
8. In a chat with an agent that has the code tool enabled, ask it to run a short Python snippet. It executes.
9. CloudWatch: the application log group has streams `i-…-onyx-api_server-1`, `…-background-1`, etc. The system log group has `cloud-init-output.log`.
10. OpenSearch console: the domain is green (not yellow): shards=1, replicas=0 took effect.
10a. Model cache: `sudo docker compose -f /opt/onyx/docker-compose.yml logs inference_model_server | grep -i -E "download|fetching|huggingface.co"` shows no model download on first boot (the model came from the image).
11. Instance replacement: `make deploy` with `AsgReprovisionString=20261009.2` in the Makefile. The new instance comes up healthy, the seed logs "already configured; nothing to do", chats and uploads from before are still there.

- [ ] **Step 6: Tear down the dev stack**

Run: `make destroy`
Expected: stack deleted. The S3 bucket is retained by policy; empty and delete it by hand when done (`aws s3 rb s3://<bucket> --force`).

- [ ] **Step 7: taskcat**

Run: `make test-main`
Expected: `taskcat test run` reports the stack `CREATE_COMPLETE` and then deletes it. Taskcat does not run the manual checklist; it proves a clean-account deploy and a clean delete.

- [ ] **Step 7b: Switch to the released cdk-common before anything is published**

Prerequisite: Dylan has tagged and pushed `oe-patterns-cdk-common` `4.6.0` (Plan 1 Task 4).

1. In `cdk/setup.py` set `OE_PATTERNS_CDK_COMMON_VERSION="4.6.0"`.
2. Delete `docker-compose.override.yml` (or move it out of the repo directory).
3. Run: `make rebuild && make test-unit && make synth-to-file`
   Expected: the image now installs 4.6.0 from GitHub; all unit tests pass; `dist/template.yaml` is produced from the released library. Confirm with the same `python3 -c` check from Task 1 Step 6, which must now print a site-packages path and `True`.
4. Run `make test-main` once more so the taskcat result on record comes from the released dependency.

Only templates synthesized in this state may be published or submitted to the Marketplace.

- [ ] **Step 8: Checkpoint**

Report to Dylan: `AMI_ID` updated, `setup.py` pinned to 4.6.0, override removed, verification notes written, taskcat result. Dylan commits. If any checklist item failed, that is a bug to fix before Task 9; do not proceed with a known-red item.

---

### Task 9: Dashboard entry

**Files:**
- Modify: `/home/dylan/src/oe/patterns/patterns-dashboard/patterns.yml`

- [ ] **Step 1: Add the manifest entry**

Append after the Open WebUI entry, keeping the key order of the other entries:

```yaml
- name: Onyx
  slug: onyx
  status: wip
  repo: aws-marketplace-oe-patterns-onyx
  mp_repo_url: https://github.com/ordinaryexperts/aws-marketplace-oe-patterns-onyx
  upstream_repo: onyx-dot-app/onyx
  upstream_install: github
  mp_foss_version_var: ONYX_VERSION
  marketplace_product_id: ''
  notes: Docker Compose on a single Graviton instance; Aurora, Redis, S3, OpenSearch Service, Bedrock. First release in progress.
```

- [ ] **Step 2: Refresh**

Run: `cd /home/dylan/src/oe/patterns && python3 patterns-dashboard/scripts/refresh-patterns.py`
Expected: the Onyx row appears in `PATTERNS.md` with status `wip` (⚪). `mp_version` stays empty until the first tag; `foss_latest_version` shows the newest upstream tag.

- [ ] **Step 3: Checkpoint**

Report to Dylan: `patterns.yml` and `PATTERNS.md` changed in `patterns-dashboard`.

---

## After this plan

Marketplace submission (prod AMI, `marketplace-validate`, `marketplace-submit`), the release tag, the Terraform wrapper module, and marketing materials follow `aws-marketplace-utilities/UPGRADE.md` phases 5 through 10 exactly as for an upgrade, with `1.0.0` as the version. The Terraform module is a copy of `terraform-aws-marketplace-oe-patterns-open-webui` with the template URL and variables renamed; it does not need its own plan.
