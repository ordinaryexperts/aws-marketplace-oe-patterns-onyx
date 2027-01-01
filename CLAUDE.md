# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is an AWS Marketplace pattern that deploys [Onyx](https://github.com/onyx-dot-app/onyx) (community edition, standard mode) with Amazon Bedrock as the default LLM and every data service on a managed AWS offering. The project consists of:

1. **Custom AMI** built with Packer (Debian 13 "trixie" arm64 with Docker, the Onyx container images, and the code-interpreter executor image pre-pulled)
2. **CDK Infrastructure** (Python) that synthesizes to CloudFormation templates
3. **Marketplace configuration** (`marketplace_config.yaml`) for the AWS Marketplace listing

The infrastructure includes: VPC, EC2 Auto Scaling Group (singleton Graviton instance), Aurora PostgreSQL, ElastiCache Redis, Amazon OpenSearch Service, S3, SES, ALB, Route53, ACM, and supporting services (IAM, Secrets Manager, CloudWatch, SSM).

Pinned versions at the time of writing: Onyx `v4.9.9`, code-interpreter `0.4.8`, OpenSearch engine `OpenSearch_3.5`, default instance `m7g.xlarge`, default OpenSearch node `m6g.large.search`, `oe-patterns-cdk-common` `4.11.0` and aws-marketplace-utilities scripts `1.15.0` (see `cdk/setup.py` and `SCRIPT_VERSION`).

## Upgrade Workflow

For upgrading the upstream Onyx version, follow the process in [aws-marketplace-utilities/UPGRADE.md](https://github.com/ordinaryexperts/aws-marketplace-utilities/blob/develop/UPGRADE.md), with these Onyx-specific steps first:

1. Bump `ONYX_VERSION` and `CODE_INTERPRETER_VERSION` in `packer/debian_13_appinstall.sh`. The code-interpreter tag is whatever the new Onyx tag pins in upstream `deployment/docker_compose/docker-compose.template.yml` (the `code-interpreter` service image). Both values are substituted into `/opt/onyx/docker-compose.yml` at AMI build time; `cdk/tests/unit/test_packer.py` and `test_compose.py` check the placeholders and the pins.
2. Diff upstream `deployment/docker_compose/docker-compose.template.yml` and `deployment/data/nginx/app.conf.template.no-letsencrypt` at the new tag against `packer/files/docker-compose.yml` and `packer/files/nginx/app.conf.template`. Port relevant changes: new environment variables, new or changed health checks, new nginx routes (for example new API prefixes), new services. The bundled Postgres, OpenSearch, Redis, MinIO/SeaweedFS, and certbot services stay removed.
3. Re-verify every function and model named in the header of `packer/files/seed_bedrock.py` against the new tag: `backend/onyx/db/llm.py` (`upsert_llm_provider`, `update_default_provider`), `backend/onyx/server/manage/llm/models.py` (`LLMProviderUpsertRequest`, `ModelConfigurationUpsertRequest`), and `backend/onyx/db/engine/sql_engine.py` (`SqlEngine.set_app_name`, `SqlEngine.init_engine`, `get_session_with_current_tenant`). Check signatures and required fields, not just names. Update the "Verified against" line in the docstring. Do the same for the imports of the LLM Environment Variable Injection step in `cdk/onyx/user_data.sh` (`load_overrides`, `SecuritySettingsOverrides`, `apply_patch`; see "LLM Environment Variable Injection off" below).
4. Check `backend/onyx/configs/app_configs.py` for renamed or removed environment variables used in `cdk/onyx/user_data.sh`. `cdk/tests/unit/test_user_data.py` (`REQUIRED_ENV`) lists every variable the pattern sets; search the new tag for each one.
5. Compare the `opensearchproject/opensearch` image version in upstream's compose template against `OPENSEARCH_ENGINE_VERSION` in `cdk/onyx/onyx_stack.py`. If upstream moved to a newer major or minor, decide whether to bump the engine; an engine bump is a stack change that triggers a blue/green deployment of the OpenSearch Service domain, and the new version must be in `aws opensearch list-versions` for every supported region.
6. Read the upstream release notes and check `DEFAULT_DOCUMENT_ENCODER_MODEL` (and related embedding settings) in `backend/onyx/configs`. A new default embedding model means every document must be re-indexed after the upgrade; plan for that in the release notes and the customer upgrade instructions.
7. Before the first instance refresh on a new AMI against an existing stack, take an Aurora snapshot (`aws rds create-db-cluster-snapshot`). `alembic upgrade head` runs on every boot and is one-way: rolling back to the previous AMI does not downgrade the schema, so the snapshot is the only way back.
8. Then follow `UPGRADE.md` phases 3 onward (AMI build, integration test, release).

## Development Environment

All development is done inside Docker containers via docker-compose to ensure consistency:

- `devenv` service: Main development environment with CDK, AWS CLI, Python, pytest, Packer, and all required tools
- `ami` service: declared in `docker-compose.yml` for parity with the other patterns but unused here; `make ami-ec2-build` runs Packer inside the devenv container (`/scripts/packer.sh` from the devenv image)

**Never run CDK, Packer, pytest, or other build commands directly on the host.** Always use `make` targets which wrap docker-compose.

### cdk-common override file (development only)

Everything this pattern needs from cdk-common (OpenSearch engine/HTTPS/IAM arguments, the ASG IMDS hop limit, `root_volume_device_name`, the Redis endpoint wait) is released, and `cdk/setup.py` pins 4.11.0. To try unreleased cdk-common changes, a gitignored `docker-compose.override.yml` can mount the sibling checkout `../aws-marketplace-oe-patterns-cdk-common/oe_patterns_cdk_common` at `/cdk-common` with `PYTHONPATH=/cdk-common`. **Delete it before synthesizing a template for publishing**: a template synthesized with the override in place may depend on cdk-common code that is not in any release.

### Using AWS Profiles

The `~/.aws` directory is mounted into the container, so you can use AWS profiles directly:

```bash
AWS_PROFILE=oe-patterns-dev make deploy
```

## Common Commands

### Setup
- `make update-common` - Download `common.mk` from the aws-marketplace-utilities repository (most targets live there; do not edit it here)
- `make build` - Build the devenv Docker image
- `make rebuild` - Rebuild devenv without cache
- `make bash` - Start an interactive bash session in devenv container

### Testing and linting
- `make test-unit` - Run the unit tests (`cdk/tests/unit`): stack synthesis assertions, user data environment contract, compose file checks, packer script checks, seed script checks
- `make lint` - Synthesize the template and run `taskcat lint` (needs `test/main-test/.taskcat.yml`)
- `make test-main` - Run the taskcat integration test (deploys a real stack in us-east-1)
- `make test-integration` - Health and API checks against a deployed stack (`test/integration/test_health.py`); set `TEST_BASE_URL` and `TEST_STACK_NAME` or edit `test/integration/config.yaml`
- `make test-integration-ui` - Playwright workflow tests (`test/integration/test_workflows.py -m ui`): login page, cookie login, chat round trip through Bedrock, admin Language Models page
- `make test-integration-all` - Everything under `test/integration` (health, authenticated API incl. the seeded Bedrock provider, UI)

### CDK Operations
- `make synth` - Synthesize CloudFormation template
- `make synth-to-file` - Synthesize template and save to `dist/template.yaml`
- `make diff` - Show differences between deployed stack and current code
- `make deploy` - Deploy the stack to the dev account with the hardcoded parameters in `Makefile`
- `make destroy` - Destroy the deployed stack

### AMI Building
- `make ami-ec2-build TEMPLATE_VERSION=<version>` - Build the AMI with Packer (arm64 builder, `m7g.xlarge`)
- `make ami-ec2-copy AMI_ID=<id>` - Copy AMI to other regions

### Publishing
- `make publish TEMPLATE_VERSION=<version>` - Publish CloudFormation template to S3
- `make publish-diagram TEMPLATE_VERSION=<version>` - Publish `diagram.png`

## Architecture

### CDK Stack Structure

The main CDK stack (`cdk/onyx/onyx_stack.py`) uses reusable constructs from `oe-patterns-cdk-common`:

1. **Vpc** - Creates VPC or uses existing one via parameters
2. **Dns** - Route53 hosted zone integration
3. **AssetsBucket** - S3 bucket for the Onyx file store (`FILE_STORE_BACKEND=s3`)
4. **ElasticacheRedis** - Redis cluster. User data looks its endpoint up at boot (`# REDIS_ENDPOINT_WAIT`, replaced by `redis.wait_for_endpoint_user_data()`, which needs `redis.describe_policy()` on the instance role) instead of trusting `Fn::GetAtt RedisEndpoint.Address`, which can resolve empty when the launch template is created before the cluster has an endpoint
5. **Ses** - SES domain identity with Easy DKIM and an SMTP credential
6. **DbSecret** / **AuroraPostgresql** - database credentials and cluster (user `onyx`, database `onyx`)
7. **Secret** x3 - `ENCRYPTION_KEY_SECRET`, `USER_AUTH_SECRET`, `DB_READONLY_PASSWORD`
8. **Asg** - singleton Graviton instance with four extra instance-role policies (Bedrock, OpenSearch HTTP, S3 bucket, Redis describe), `imds_hop_limit=2`, and a 40 GiB encrypted gp3 root volume on `/dev/xvda` (the Debian AMI root device; cdk-common defaults to Ubuntu's `/dev/sda1`, which would attach a second, unused volume)
9. **OpenSearchService** - domain with `enforce_https=True` and an access policy naming the instance role (built after the ASG for that reason; the role policy uses `domain/*` to avoid a circular reference)
10. **Alb** - HTTPS listener, health check `/api/health`, idle timeout raised to 300s

Pattern-specific parameters: `BedrockModelId` (default `global.anthropic.claude-sonnet-5-5`) and `RequireEmailVerification` (default `false`). The default is a global cross-region inference profile because it is the only Claude profile family listed in all 17 supported regions (checked 2026-12-30); geographic prefixes present in those regions are `us.`, `eu.`, `jp.`, `au.`, `in.` and `ca.`, and ap-northeast-2, ap-southeast-1 and sa-east-1 have only `global.`. Re-check with `bedrock:ListInferenceProfiles` in every region before changing the default.

### The seven containers

`packer/files/docker-compose.yml` is derived from upstream's compose template with the data services removed. Services:

| Service | Image | Role |
|---|---|---|
| `api_server` | `onyxdotapp/onyx-backend` | runs `alembic upgrade head` then uvicorn on 8080 |
| `background` | `onyxdotapp/onyx-backend` | supervisord with the Celery workers (indexing, connectors) |
| `web_server` | `onyxdotapp/onyx-web-server` | Next.js UI on 3000 |
| `inference_model_server` | `onyxdotapp/onyx-model-server` | query-time embeddings on 9000 |
| `indexing_model_server` | `onyxdotapp/onyx-model-server` | indexing embeddings (`INDEXING_ONLY=True`) |
| `nginx` | `nginx:1.30.7-alpine` | single ALB target on port 80; routes `/api`, `/openapi.json`, `/auth/saml`, `/scim` to `api_server` and everything else to `web_server` |
| `code-interpreter` | `onyxdotapp/code-interpreter` | sandboxed Python execution for assistants, docker-out-of-docker |

`onyx.service` (systemd oneshot, `RemainAfterExit=yes`) runs `docker compose up -d --remove-orphans` from `/opt/onyx`. All container stdout goes to CloudWatch through the Docker `awslogs` driver (non-blocking mode).

### The `.env` contract

`cdk/onyx/user_data.sh` writes `/opt/onyx/.env` (mode 600) once at first boot. It is read twice: by `docker compose` for interpolation (`AWS_REGION`, `ASG_APP_LOG_GROUP`, `INSTANCE_ID` in the logging block) and by every service through `env_file`. The complete key list is `REQUIRED_ENV` in `cdk/tests/unit/test_user_data.py`; add new keys there when you add them to user data. The instance is never reconfigured in place: parameter changes take effect by replacing the instance.

User data fails fast: each Secrets Manager fetch is checked with `require`, and an empty or `null` value signals CloudFormation failure immediately instead of after the health-check wait.

### Statelessness

Postgres, Redis, OpenSearch, and the file store are external and the embedding model cache is baked into the AMI, so the instance has no data volume (`use_data_volume` is off) and is replaced by a plain ASG refresh (`AsgReprovisionString`). The compose volumes are only container-local logs and model caches.

### IMDS hop limit 2

The launch template sets the IMDSv2 hop limit to 2. Containers on the default bridge network are one hop further from IMDS than the host; with the default limit of 1, boto3 inside `api_server` could not reach the instance role and Bedrock, OpenSearch, and S3 calls would all fail with no-credentials errors.

### OpenSearch IAM auth

`OPENSEARCH_AUTH_METHOD=iam` with `OPENSEARCH_AWS_SERVICE=es` and `USING_AWS_MANAGED_OPENSEARCH=true` makes Onyx SigV4-sign requests with the instance role. No master user or fine-grained-access-control password exists; the domain access policy grants `es:ESHttp*` to the instance role ARN and the role policy grants the same actions on `domain/*`.

### Why shards=1 / replicas=0

`USING_AWS_MANAGED_OPENSEARCH=true` otherwise defaults Onyx's index to 3 shards and 2 replicas. On the default single-node domain the replicas can never be allocated, which leaves the cluster permanently yellow and makes the health check misleading. `OPENSEARCH_INDEX_NUM_SHARDS=1` and `OPENSEARCH_INDEX_NUM_REPLICAS=0` keep a single-node domain green. These values only apply when the index is created. The node count is fixed at 1 in the stack (it is not a parameter), so moving to a multi-node domain is a stack change; make it, and raise the shard and replica counts, before the first index is created.

### Why `X-Forwarded-Proto` is hard-coded

TLS terminates at the ALB and nginx listens on plain port 80, so `$scheme` inside nginx is always `http`. The nginx template sets `X-Forwarded-Proto https` and `X-Forwarded-Port 443` as constants so Onyx generates `https://` redirect and callback URLs (`WEB_DOMAIN` is also set to `https://<hostname>`). Health checks from the ALB arrive on port 80 as well and are served by the same server block.

### Bedrock seed

`packer/files/seed_bedrock.py` runs inside `api_server` (`docker compose exec`) at the end of user data and creates an "Amazon Bedrock" provider with no credentials (LiteLLM uses the boto3 default chain, which resolves to the instance role). It lists the region's Claude inference profiles with `bedrock:ListInferenceProfiles`, keeps the current generations (`claude-(sonnet|opus|haiku)-4/5`) with the same prefix as `BedrockModelId` (any `<geo>.anthropic.` prefix: `global.`, `us.`, `eu.`, `jp.`, `au.`, `in.`, `ca.`, `apac.`; a plain foundation model ID keeps every profile), drops anything in `EXCLUDED_MODEL_PATTERNS` (models Onyx's LiteLLM cannot drive with tools) or the optional `ONYX_SEED_BEDROCK_EXCLUDE` regex, registers them all as visible models with their Bedrock display names, and makes `BedrockModelId` the default. On an instance replacement it adds newly available models to the seeded provider but never removes models or changes the admin's default; if an admin has replaced the provider it does nothing. Discovery failure falls back to the single default model. It is non-fatal: a seed failure logs a warning and the stack still succeeds, because an admin can add a provider in the UI but a rolled-back stack cannot be recovered. Its upstream dependencies are listed in its docstring; see the Upgrade Workflow.

### LLM Environment Variable Injection off (search with Claude Sonnet 5.5)

Right after the seed, user data runs a short script in `api_server` (heredoc, no AMI file) that turns off Onyx's `llm_custom_config_env_injection` security setting (Admin > Security > Network Safety) if no admin has stored a value; an admin's value is never changed. Why it was added: Onyx v4.9.0 sends `thinking: {"type": "disabled"}` on reasoning-off helper calls, and Bedrock rejects that for Claude Sonnet 5.5 (it wants `between_tools`; Opus 5.5 accepts neither). Onyx's retry ladder in `LitellmLLM._completion` drops the parameter and retries, but with injection on `LitellmLLM.invoke_raw` always streams, the 400 surfaces in `_consume_stream_until_deadline` outside the ladder, and `POST /api/search` (`keyword_query_expansion`, which has no try/except) returns 400. Injection does nothing for the seeded provider because its only custom_config key, `AWS_REGION_NAME`, maps to the `aws_region_name` LiteLLM argument. With injection off the call is not streamed, the ladder retries without `thinking`, and search works; the remaining cost is one rejected request per helper call, and Sonnet 5.5 then thinks at its default effort on those calls. Upstream fixes both halves: v4.9.2 (PR #16063) sends `between_tools` to Sonnet 5.5 and adaptive `low` to Opus 5.5; v5.2 streams in `invoke_raw` only when there are env-only keys. The pattern is on v4.9.9, so search works with injection on or off (verified on a dev stack, 2027-01-01); the step stays because it is harmless for the seeded provider and keeps the retry ladder in front of the next rejected reasoning parameter. On later upgrades keep it but re-verify its imports like the seed's: `onyx.db.security_settings.load_overrides`, `onyx.server.security.models.SecuritySettingsOverrides`, `onyx.server.security.store.apply_patch`. `cdk/tests/unit/test_user_data.py` runs the embedded script against stand-in modules.

### No outbound calls outside AWS

AWS Marketplace rejected the first 1.0.0 submission (SCAN_ERROR: user data "connecting to external endpoints, downloading external code ... and/or exporting data"). Onyx phones out on its own by default, so the `.env` that user data writes turns every such fetch off (`DISABLE_TELEMETRY`, empty `AUTO_LLM_CONFIG_URL` and `DISPOSABLE_EMAIL_DOMAINS_URL`, `LITELLM_LOCAL_MODEL_COST_MAP=True`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, and `ONYX_AIRGAPPED=true`, which v4.9.1 added to gate the recommended-models sync and the remote model catalog in `onyx/llm/model_catalog.py` that `find_model_obj` otherwise fetches from GitHub per provider every 30 minutes), every compose service has `pull_policy: never` (the packer script pulls each image explicitly, since `docker compose pull` skips never-pull services), and `api_server` resolves `raw.githubusercontent.com` to loopback because the release-notes fetch has no setting. `test_user_data.py` and `test_compose.py` enforce this. On every Onyx upgrade, search the new tag for new outbound defaults (`httpx.`/`requests.` calls in `backend/onyx` outside connectors and tools, new `*_URL` defaults in `app_configs.py`) and re-verify on a dev stack (Route 53 Resolver query logging on the stack VPC shows every hostname the instance resolves). User data itself may only call IMDS, AWS APIs and loopback.

The scan also needs a disclosure on the version itself. `marketplace.py` sends the top-level `usage_instructions` in `marketplace_config.yaml` as each version's UsageInstructions (not `delivery_option.usage_instructions`, which is reference only). Four submissions failed while that key held only a GitHub link; it now carries an EXTERNAL CONNECTIONS paragraph like Bluesky PDS's, and `test_marketplace_config.py` keeps it there.

## Debugging and Troubleshooting

### Finding CloudWatch Log Groups for a Deployment

```bash
export AWS_PROFILE=oe-patterns-dev
STACK_NAME="oe-patterns-onyx-dylan"  # Or your stack name

# List all log groups in the stack
aws cloudformation describe-stack-resources \
  --stack-name $STACK_NAME \
  --query 'StackResources[?ResourceType==`AWS::Logs::LogGroup`].[LogicalResourceId,PhysicalResourceId]' \
  --output table
```

This shows two log groups:
- **AsgAppLogGroup** - container logs, written by the Docker `awslogs` driver
- **AsgSystemLogGroup** - system logs (cloud-init, syslog, auth, SSM agent, CloudWatch agent), written by the CloudWatch agent

Container logs are streams named `<instance-id>-onyx-<service>-1` in the application log group, for example `i-0123456789abcdef0-onyx-api_server-1`. Note that the `background` container's stream carries the Celery worker output; indexing problems show up there, not in `api_server`.

```bash
INSTANCE_ID="i-0123456789abcdef0"

# List container log streams for the instance
aws logs describe-log-streams \
  --log-group-name "<AsgAppLogGroup physical id>" \
  --log-stream-name-prefix "$INSTANCE_ID" \
  --query 'logStreams[*].logStreamName' \
  --output table

# Tail the API server
aws logs tail "<AsgAppLogGroup physical id>" \
  --log-stream-name "$INSTANCE_ID-onyx-api_server-1" \
  --format short --since 1h

# User data output (secret fetches, health-check waits, seed result)
aws logs tail "<AsgSystemLogGroup physical id>" \
  --log-stream-name "$INSTANCE_ID-/var/log/cloud-init-output.log" \
  --format short --since 1h
```

### On the instance

```bash
aws ssm start-session --target $INSTANCE_ID
sudo systemctl status onyx
sudo docker compose -f /opt/onyx/docker-compose.yml ps
sudo docker compose -f /opt/onyx/docker-compose.yml logs --tail 100 api_server
```

### Common Debugging Scenarios

1. **Stack rolls back with `ERROR: ... is empty or null`** in cloud-init-output: a Secrets Manager fetch failed. Check the instance role's secret ARNs and that the SES custom resource finished (the ASG depends on it).
2. **API never becomes healthy**: `alembic upgrade head` is failing or slow. Read the `api_server` stream; the first boot migration against Aurora takes a few minutes and the health check allows 15 minutes.
3. **Chat fails with AccessDenied from Bedrock**: model access not enabled in this region, or `BedrockModelId` names a profile that is not offered in this region (use a `global.` profile, or the region's own prefix). Fix under Admin > Language Models.
4. **Indexing stuck or OpenSearch yellow**: check the `background` stream and the domain's cluster health; see "Why shards=1 / replicas=0".
5. **No container logs appear**: the `awslogs` driver needs `ASG_APP_LOG_GROUP` and `AWS_REGION` in `.env` and `logs:CreateLogStream`/`PutLogEvents` on the instance role; `docker compose ps` on the instance shows whether containers started at all.
6. **No logs appear at all**: the instance failed before the CloudWatch agent started; check the EC2 console system log.

## Operational Notes

- Compose memory limits (`deploy.resources.limits.memory`) sum to 24g on a 16 GB instance. They are ceilings carried over from upstream's `docker-compose.resources.yml`, not reservations; they stop one runaway container from taking the host down, and nothing checks that they fit.
- nginx resolves upstream container addresses once at start. After recreating a backend container by hand (`docker compose up -d api_server`), run `docker compose -f /opt/onyx/docker-compose.yml restart nginx`. `systemctl restart onyx` does a full `down`/`up` and is unaffected.
- Behind the ALB, `X-Real-IP` is the load balancer's address. Use `X-Forwarded-For` (first entry) for the client address; the nginx access log format includes it.
- The code-interpreter container runs as root with the host Docker socket mounted and receives the full `.env`. This matches upstream and was accepted in the design spec; it is root-equivalent on the single-tenant instance.
- Every compose service receives the whole `.env` (including the database and SMTP credentials) via `env_file`, so those values are visible to `docker inspect` on the instance. Accepted for simplicity on a single-tenant host.
- User data fails fast: any empty Secrets Manager fetch signals CloudFormation failure right away (see `require` in `cdk/onyx/user_data.sh`) instead of waiting out the health-check loop.
- The ALB idle timeout is raised to 300s to match nginx's `proxy_*_timeout` values (300s); with the 60s default the ALB would cut long non-streaming requests (connector tests, large uploads) before nginx did.
- `AsgInstanceType` excludes the `a1`, `c7g` and `t4g` families and the `.medium` and `.large` sizes (Onyx needs about 16 GB; `xlarge` and up remain); the AMI is arm64 only, so x86 types are not offered.
- The template creates `AsgRootDiskAlarm` (threshold `AsgDiskUsageAlarmThreshold`, from the shared `Asg` construct) with no alarm actions, because this pattern has no notification topic. It is visible in the CloudWatch console but silent; wire it to a topic if you need paging.

## Version Management

Template version is determined by:
1. `TEMPLATE_VERSION` environment variable (if set)
2. `git describe` output (in git repos)
3. Falls back to "CICD" in CI environments

## Testing

Unit tests (`make test-unit`) run with pytest inside the devenv container and need no AWS credentials. Deployment tests use [taskcat](https://github.com/aws-ia/taskcat) (`make test-main`) with the configuration in `test/main-test/.taskcat.yml`; the dev account already has the OpenSearch service-linked role, so `OpenSearchServiceCreateServiceLinkedRole` is `"false"` in both. Both `make deploy` and taskcat pass `SesCreateDomainIdentity="false"`: several pattern dev stacks share the `dev.patterns.ordinaryexperts.com` zone, and a stack that creates that domain identity collides with, or on destroy deletes, one another stack owns. Onyx email (verification, invites) therefore works in dev only while such an identity exists and is verified; registration with the default `RequireEmailVerification=false` does not need it.

Integration tests in `test/integration/` run against an already deployed stack (`make test-integration`, `make test-integration-ui`, `make test-integration-all`). `conftest.py` logs in through the API as the account in `config.yaml` (`test_admin`, overridable with `TEST_ADMIN_EMAIL`/`TEST_ADMIN_PASSWORD`): on a fresh stack it registers that account, which makes it the Onyx admin; on later runs it logs in. The Playwright tests inject that session cookie into the browser, so they do not depend on the login form's markup. The chat test makes a real Bedrock call. `test_indexing.py` (marker `slow`) creates a web connector for one page and waits for it to be indexed and searchable. Playwright 1.40 and its Chromium are already in the devenv image; `test/integration/requirements.txt` is installed by the `Dockerfile`.

`test/integration/probe_models.py` is a maintenance tool, not a test: it makes each given Bedrock profile the default in turn, sends a chat that needs the Python tool, and reports whether the sandbox executed. Run it after an Onyx upgrade to decide whether `EXCLUDED_MODEL_PATTERNS` in `packer/files/seed_bedrock.py` needs entries.

## Dependencies

### Python CDK Dependencies
Defined in `cdk/setup.py` and `cdk/requirements.txt`:
- `aws-cdk-lib==2.225.0`
- `constructs>=10.0.0,<11.0.0`
- `oe-patterns-cdk-common` (from GitHub; see version note above)

### Docker Base Image
The devenv service builds from `ordinaryexperts/aws-marketplace-patterns-devenv:2.8.7`.

## Files to Update When Releasing

1. `packer/debian_13_appinstall.sh` - `ONYX_VERSION` and `CODE_INTERPRETER_VERSION`
2. `cdk/onyx/onyx_stack.py` - `AMI_ID` constant (and `NEXT_RELEASE_PREFIX` for the versioned AMI parameter); keep the `AsgAmiIdv…` value in the `Makefile` `deploy` target in sync, because CloudFormation reuses the previous parameter value on stack updates
3. `cdk/setup.py` - `OE_PATTERNS_CDK_COMMON_VERSION`; make sure no `docker-compose.override.yml` is present
4. `marketplace_config.yaml` - `product_id`, `product_code`, diagram URL version
5. `diagram.png` - if the architecture changed
6. `CHANGELOG.md` - Document changes
7. Git tag with version number

## Important Notes

- **Do not add Make commands to common.mk** - that file is managed in the aws-marketplace-utilities repo
- Never run `git commit`; the repository owner commits
- The `deploy` target in Makefile has hardcoded parameters for the dev environment
