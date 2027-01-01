# Onyx pattern — Task 8 verification notes

Dev account 992593896645, region us-east-1. Plan: `2026-10-09-onyx-plan-2-pattern.md`, Task 8.

## AMI

| Attempt | Result |
|---|---|
| 1 (`logs/ami-build-20261010-005512.log`) | Failed at the placeholder guard: `grep -q PLACEHOLDER` matched the compose file's header comment. Guard narrowed to the two real placeholder names; test added. |
| 2 (`logs/ami-build-…`, 07:58) | `ami-0c92fb7404580d137`, `ordinary-experts-patterns-onyx-1.0.0-dev-20261010-0758`. Preinstall ran with `--use-graviton`; all images pulled; code-interpreter executor image pre-pulled ("executor image ready"). |

Pre-checks before deploy:
- `bedrock-runtime converse` with `us.anthropic.claude-sonnet-5-5` from the dev profile returned `ok` (model access enabled in the account).
- `make test-unit`: 48 passed. `make lint`: clean apart from the usual parameter-type warnings.

| 3 (`logs/ami-build-20261010-094909.log`) | `ami-0f3864be13085f7b2`, `…-dev-20261010-0449`: final seed (multi-model discovery, `EXCLUDED_MODEL_PATTERNS` empty). Executor image pre-pulled. |
| prod (`logs/ami-build-20261019-154956.log`, account oe-patterns-prod) | `ami-0348d1bb59ad12155`, `ordinary-experts-patterns-onyx-1.0.0-20261019-1049`: release AMI for the 1.0.0 Marketplace submission, built from the same packer config as dev AMI 3. Pinned as `AMI_ID` on `release/1.0.0`; `develop` keeps the dev AMI. Template and diagram published to `.../onyx/1.0.0/` on 2026-10-19. |
| Debian 13 dev (2026-12-30) | `ami-0ce254ea7ef257b61` (`…-20261230-0758`): first Debian 13 build; scan 0 BLOCK / 0 REVIEW / 65 WARN (14 from qemu-utils). Superseded. |
| Debian 13 dev (2026-12-30) | `ami-0434e3cf753cd8d67` (`…-20261230-1043`): qemu-utils purged; scan 0/0/51. Deployed from `release/1.0.0`: CREATE_COMPLETE, target healthy, 22/22 integration tests, leak check clean, root FS 40 GiB. |
| Debian 13 prod (2026-12-30, account oe-patterns-prod) | `ami-0570f446fc75a7a9a` (`…-20261230-1100`): same code as the dev AMI above; scan 0 BLOCK / 0 REVIEW / 48 WARN. Pinned as `AMI_ID` on `release/1.0.0`; supersedes the Ubuntu prod AMI `ami-0348d1bb59ad12155`. |

## Deploy

| Item | Result |
|---|---|
| `make deploy` start / CREATE_COMPLETE | 08:16:05 to 08:33:25 (17 min 20 s), `CREATE_COMPLETE` first try. User data log: nginx, API (migrations + startup) and web UI all reported ready; seed ran. Instance `i-057bb6cf766a67919`. |
| Stack name | `oe-patterns-onyx-dylan` |

## Verification checklist (plan Task 8 Step 5)

| # | Check | Result |
|---|---|---|
| 1 | Login page over HTTPS at the stack hostname | PASS (`test_workflows.py::test_login_page_renders`, `test_health.py` HTTPS + HTTP→HTTPS redirect) |
| 2 | First registered user is admin | PASS (`test_api.py`: registered `onyx-integration-admin@example.com`; admin-only endpoint returns 200) |
| 3 | Admin > Language Models shows "Amazon Bedrock" as default; Test succeeds | PASS (`test_api.py`: provider present, no API key, model `us.anthropic.claude-sonnet-5-5`, `POST /admin/llm/test/default` 200; UI page lists the provider) |
| 4 | Chat reply streams | PASS (`test_workflows.py::test_chat_round_trip_through_bedrock`: "Paris" reply) |
| 5 | File upload lands in S3 under `onyx-files/` | PASS (`POST /api/user/projects/file/upload` → `s3://oe-patterns-onyx-dylan-assetsbucket-…/onyx-files/public/<file_id>`) |
| 6 | Web connector indexes into the OpenSearch domain; search finds it | PASS (`test_indexing.py`: web connector on docs.onyx.app indexed; `POST /api/search` returns docs.onyx.app results) |
| 7 | Password reset / invite email arrives via SES | PASS after creating the domain identity: the stack was updated with `SesCreateDomainIdentity=true` (adds the SES identity and three DKIM CNAMEs to the hosted zone; `UPDATE_COMPLETE`), the identity reported `VerifiedForSendingStatus=True` within a minute, and `POST /api/auth/forgot-password` for `dylan@ordinaryexperts.com` (a verified address, so sandbox-compatible) returned 202 with no SMTP error, versus 503 before. Earlier state for the record: SMTP connect, STARTTLS and login to `email-smtp.us-east-1.amazonaws.com` succeed; SES rejects with 554 because the dev account is in the SES sandbox and `dev.patterns.ordinaryexperts.com` is not a verified identity there (only individual addresses are), so the `no-reply@` sender is unverified. Same situation applies to Discourse/Mastodon dev deploys. Pattern wiring verified; delivery needs a verified domain identity or production SES access. |
| 8 | Code interpreter runs a snippet | PASS: `POST /v1/execute/stream` requests and `python-executor-sci` container create/die events on the instance for the chat prompts; correct SHA-256 digests returned. See the probe table below. |
| 9 | CloudWatch streams | PASS: seven streams `i-…-onyx-{api_server,background,code-interpreter,indexing_model_server,inference_model_server,nginx,web_server}-1`; cloud-init-output in the system group |
| 10 | OpenSearch domain health green | PASS: `describe-domain-health` Active / Green, 1 node, 6 shards, 0 unassigned |
| 10a | No model download on first boot | PASS: inference model server log has no download/fetch lines; server up at 08:31:08 |
| 11 | Instance replacement: data persists, seed idempotent | PASS (first replacement): stack `UPDATE_COMPLETE`, new instance `i-0790109a87af0b78c`; the test admin, the indexed web connector and uploaded file survived (all in Aurora/OpenSearch/S3). Because I had force-deleted the provider beforehand, the seed took its create path on a live DB (`seed_bedrock: created provider 'Amazon Bedrock' ...`). Finding: the first redeploy kept the OLD AMI because `make deploy` did not pass `AsgAmiIdv100` and CloudFormation reuses previous parameter values; Makefile corrected to pass it (family convention). Second (new AMI, seed add-missing path) and third (readiness wait) replacements: both `UPDATE_COMPLETE` with data intact; see the table below. **PASS overall.** |

## Teardown and taskcat

| Item | Result |
|---|---|
| `make destroy` | PASS: Dylan chose "destroy now"; `make destroy` exit 0, stack `oe-patterns-onyx-dylan` gone (`does not exist`), no Onyx stacks remain in the account. The stack-created SES domain identity went with it. |
| Assets bucket emptied and removed | PASS: `aws s3 rb --force` removed `oe-patterns-onyx-dylan-assetsbucket-ygvs17jotabt` (one retained object); no `onyx-dylan` buckets remain. |
| `make test-main` (taskcat) | PASS: `tCaT-oe-patterns-onyx-allResources-…` `CREATE_COMPLETE` on a fresh stack with the template defaults (new AMI, multi-model seed, readiness wait), then `DELETE_COMPLETE`; no stacks left. |
| Step 7b: `setup.py` pinned to cdk-common 4.6.0, override removed, `make rebuild && make test-unit && make synth-to-file`, taskcat rerun | PASS (2026-10-12, after Dylan pushed the `4.6.0` tag): `OE_PATTERNS_CDK_COMMON_VERSION="4.6.0"`; `docker-compose.override.yml` moved to `/tmp/claude-1000/onyx-override-backup/`; `make rebuild` ok; `oe_patterns_cdk_common` imports from `/usr/local/lib/python3.12/dist-packages/` with `imds_hop_limit` present; 54 unit tests passed; `dist/template.yaml` synthesized; taskcat `CREATE_COMPLETE` then `DELETE_COMPLETE`. Script: `docs/superpowers/plans/2026-10-09-step7b-release-pin.sh`. |

## Issues found during validation

1. **(Resolved as cosmetic) Bedrock rejects the first tool-enabled request to a Claude 5.x model when Onyx sends `thinking: disabled`.** API log: `Provider rejected request for model bedrock/us.anthropic.claude-sonnet-5-5. Retrying with []: litellm.BadRequestError: BedrockException - "To turn thinking off on this model, send thinking: {type: between_tools} instead of {type: disabled}"`. Onyx's `multi_llm.py` then retries without the reasoning options ("Retrying with []" refers to those options, not to tools) and the call succeeds; later requests are fine. Resolution: none required for correctness. Dylan asked for several models in the dropdown, so the seed now registers every current Claude profile in the region's geography (see `packer/files/seed_bedrock.py`); `EXCLUDED_MODEL_PATTERNS` stays empty on this evidence. **Correction (2027-01-01):** not cosmetic for `POST /api/search`. The retry only happens when the call is not streamed; with Onyx's "LLM Environment Variable Injection" on (the self-hosted default) `LitellmLLM.invoke` streams, the 400 is raised while reading the stream, and search's query expansion fails with HTTP 400. Fixed in user data by turning that setting off at first boot; see CLAUDE.md, "LLM Environment Variable Injection off".

   Probe (`test/integration/probe_models.py`, each model made default, one tool-requiring chat, 240 s wait, sandbox executions counted from the code-interpreter log):

   | Profile | Probe 1 | Probe 2 |
   |---|---|---|
   | sonnet-5-5 | executed | executed, digest shown |
   | sonnet-5 | executed | no tool call in 240 s |
   | sonnet-4-6 | executed | no tool call in 240 s |
   | sonnet-4-5-20250929-v1:0 | executed, digest shown | executed, digest shown |
   | sonnet-4-20250514-v1:0 | – | no tool call in 240 s |
   | opus-5-5, opus-5, opus-4-8, opus-4-7, opus-4-6-v1, opus-4-5-20251101-v1:0 | – | executed |
   | opus-4-1-20250805-v1:0 | – | no tool call in 240 s |
   | haiku-5-5, haiku-4-5-20251001-v1:0 | – | executed |

   The "no tool call" cells are model non-determinism (the same models executed in the other probe) or slow replies, not provider errors: zero `Provider rejected` lines were logged during probe 2.
2. **Integration test parsing fixes** (not product bugs): chat input is a contenteditable `role=textbox` not a `textarea`; `/auth/type` reports flags not a type name; `/me` has no role field; indexing-status groups by source; search is `POST /api/search`.
3. **Readiness signal did not cover the model servers.** On the replaced instance (`i-09e7227038e43255e`, new AMI) the full suite ran 4 minutes after launch: 21/22 passed, `POST /api/search` returned 500 because `api_server` could not reach `inference_model_server:9000` yet (`NewConnectionError`), while `/api/health` had already passed and the ALB target was healthy. The same request passed on retry once the model servers were up. Fix: user data now also waits for the `onyx-inference_model_server-1` and `onyx-indexing_model_server-1` compose healthchecks (`docker inspect` status `healthy`, 10 and 5 minutes respectively) before the seed and `cfn-signal`; `test_user_data.py::test_model_servers_must_be_healthy_before_signaling` guards it. Verified by rerunning the suite straight after the next replacement (see below).

## Second and third instance replacements (new AMI, then user-data fix)

| Item | Result |
|---|---|
| Redeploy with `AsgAmiIdv100=ami-0f3864be13085f7b2` | `UPDATE_COMPLETE`; instance `i-09e7227038e43255e` on the new AMI. Seed took the add-missing path: `seed_bedrock: added 13 model(s) to provider 'Amazon Bedrock'` (discovery via the instance role). |
| Full integration suite on that instance | 21 passed, 1 failed (search 500, readiness gap above); search passed on retry. `test_seeded_provider_offers_more_than_one_model` PASS. |
| Redeploy with the model-server readiness wait | `UPDATE_COMPLETE`; instance `i-02c8a25dc62d2910c` (new AMI). Full integration suite run immediately after the deploy returned: **22 passed, 0 failed** in 1 min 46 s (health, API incl. multi-model provider, indexing + search, five Playwright workflows). Boot log on this instance: `nginx is ready`, `Onyx API … is ready`, `Onyx web UI is ready`, `onyx-inference_model_server-1 is healthy`, `onyx-indexing_model_server-1 is healthy`, `seed_bedrock: provider 'Amazon Bedrock' already has all 14 model(s); nothing to do`, `Signaling CloudFormation (success=0)`. |


## Onyx v4.9.9 (2027-01-01, still 1.0.0)

Upstream v4.9.0..v4.9.9: 57 release-branch commits, no Alembic migrations, same code-interpreter (0.4.8) and default embedding model. Ported: nginx `1.30.7-alpine` (upstream CVE bump). Not ported: the bundled OpenSearch bump to 3.10.1 (a JDK CVE in the self-hosted image; the managed domain stays `OpenSearch_3.5`, and 3.10 is not offered by OpenSearch Service). New outbound call: `onyx/llm/model_catalog.py` fetches each provider's model catalog from GitHub on `find_model_obj` lookups (v4.9.1, #15684); `ONYX_AIRGAPPED=true` (new in v4.9.1) stops it and the recommended-models sync, and is now in `.env`. The seed's and the injection step's upstream functions are unchanged.

| Item | Result |
|---|---|
| `make test-unit` | 85 passed |
| Prod AMI (account oe-patterns-prod) | `ami-0ad1dbdd11b5b2090` (`…-1.0.0-20270101-1025`): same code as the dev AMI; scan 0 BLOCK / 0 REVIEW / 53 WARN. Pinned as `AMI_ID` on `release/1.0.0`; supersedes `ami-027fcec7861a84417` (Onyx v4.9.0). |
| Dev AMI | `ami-0e996ce7e395f779f` (`…-1.0.0-20270101-0940`); scan 0 BLOCK / 0 REVIEW / 53 WARN |
| Deploy `oe-patterns-onyx-dylan499` | `CREATE_COMPLETE` in 20.5 min; containers `onyx-backend/web-server/model-server:v4.9.9`, `nginx:1.30.7-alpine`, `code-interpreter:0.4.8`; `ONYX_AIRGAPPED=true` in `api_server` and `background` |
| Integration tests | 22/22 (health, API, five Playwright workflows incl. Bedrock chat, indexing + search) |
| Log leak check | exit 0 after boot and again after the tests |
| Search, default model (`global.anthropic.claude-sonnet-5-5`) | `POST /api/search` 200 with LLM Environment Variable Injection off (as user data leaves it), forced on through `PUT /api/admin/security`, and off again. A LiteLLM spy in `api_server` showed the five helper calls per search sending `thinking: {"type": "between_tools"}` and succeeding, streamed with injection on and not streamed with it off; 0 `Provider rejected` / `BadRequestError` lines in the app log group. Step kept: harmless for the seeded provider, and it keeps the retry ladder in front of the next rejected reasoning parameter. |
| Egress (VPC flow logs + Route 53 Resolver query logging on the stack VPC from before the instance launched) | Boot, idle, API and UI tests, chat and search: 18 distinct names resolved, all `*.amazonaws.com` or `inspector2-telemetry.us-east-1.api.aws`; 95 outbound public destinations, all in AWS ranges. The only non-AWS traffic of the whole run (4 names, 4 addresses, 22:20:24–22:22:18 UTC) was the indexing test's web connector crawling `docs.onyx.app` and the page assets its headless browser loaded. 0 `Remote catalog fetch failed` / `Failed to fetch LLM config` lines. |
