# Onyx on AWS by FOSSonCloud

_A FOSSonCloud AWS Marketplace Product_

This repository contains the CDK and Packer code for the **Onyx on AWS by FOSSonCloud** pattern, a one-click AWS Marketplace deployment of [Onyx](https://github.com/onyx-dot-app/onyx), the open-source AI knowledge assistant. Onyx lets a team chat with large language models, search its own documents with citations through dozens of connectors, and build custom agents.

Part of the [FOSSonCloud](https://fossoncloud.com/) product family. Product page: <https://fossoncloud.com/products/onyx/>. Support: [support@fossoncloud.com](mailto:support@fossoncloud.com) or <https://fossoncloud.com/support/>.

## Overview

The stack deploys Onyx (community edition, standard mode) behind an HTTPS Application Load Balancer with your ACM certificate and a Route 53 record for your hostname. Every data service that upstream Onyx bundles as a container is replaced by a managed AWS service:

- PostgreSQL runs on Amazon Aurora.
- Redis runs on Amazon ElastiCache.
- Document and vector search runs on Amazon OpenSearch Service, authenticated with IAM.
- Uploaded files and connector documents are stored in Amazon S3.
- Outbound email goes through Amazon SES, using a domain identity the stack creates in your hosted zone.

Amazon Bedrock is pre-configured as the default LLM provider. Onyx reaches Bedrock through the EC2 instance role, so there are no API keys to create or store. Prompts stay within AWS; Amazon Bedrock does not store or train on them. The default `global.` inference profile may process a request in any commercial AWS region; a geographic profile (`us.`, `eu.`, `jp.`, `au.`, `in.`, `ca.`) keeps processing within that geography. The Onyx code interpreter is included and enabled, so assistants can run Python against uploaded data.

## Architecture

![diagram](diagram.png)

The CloudFormation template creates:

- A VPC with public and private subnets, or uses an existing VPC passed in through parameters.
- An Application Load Balancer with an HTTPS listener (your ACM certificate), a health check on `/api/health`, and an idle timeout of 300 seconds.
- An Auto Scaling Group that maintains exactly one Graviton instance (default `m7g.xlarge`) from a custom Debian 13 ("trixie") arm64 AMI. The AMI has Docker installed and the images for all seven containers pre-pulled: the six Onyx images (`api_server`, `background`, `web_server`, `inference_model_server`, `indexing_model_server`, `code-interpreter`) plus nginx, and the `onyxdotapp/python-executor-sci` sandbox image the code interpreter launches.
- An Aurora PostgreSQL cluster, an ElastiCache Redis cluster, and an Amazon OpenSearch Service domain (default `m6g.large.search`), all in private subnets and reachable only from the instance security group.
- An S3 bucket for the Onyx file store.
- An SES domain identity with Easy DKIM records and an SMTP credential.
- Secrets Manager secrets for the database password, the SMTP credential, and Onyx's `ENCRYPTION_KEY_SECRET`, `USER_AUTH_SECRET`, and read-only database password.
- Two CloudWatch log groups (application and system) and an instance role scoped to the stack's secrets, bucket and OpenSearch domain, plus Bedrock.

## External connections

At boot and in normal operation the instance connects only to AWS services: Amazon Bedrock, Aurora, ElastiCache, OpenSearch Service, S3, SES, Secrets Manager, CloudWatch, Systems Manager and CloudFormation. All software, including every container image and the embedding model, is in the AMI, and the containers are started with `pull_policy: never`, so nothing is downloaded at boot.

Onyx makes several outbound calls of its own by default. The stack turns each one off in `/opt/onyx/.env`:

- anonymous usage telemetry to `telemetry.onyx.app` (`DISABLE_TELEMETRY=true`);
- the recommended-models list from GitHub every 30 minutes (`AUTO_LLM_CONFIG_URL` empty, and `ONYX_AIRGAPPED=true`);
- the model catalog (context windows, prices, capabilities) from GitHub, which Onyx otherwise prefers over the copy in the image (`ONYX_AIRGAPPED=true`; Onyx then uses the catalog it ships with);
- the disposable-email domain list from GitHub at sign-up (`DISPOSABLE_EMAIL_DOMAINS_URL` empty; Onyx then uses its short built-in list);
- LiteLLM's model price map from GitHub (`LITELLM_LOCAL_MODEL_COST_MAP=True`);
- Hugging Face Hub checks when the embedding model and tokenizers load (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`). Embedding models therefore come only from the AMI cache: to use a different self-hosted embedding model, remove these two lines from `.env` and restart Onyx, or pick a cloud embedding provider.
- The release-notes fetch from GitHub has no setting in Onyx v4.9.9, so the compose file resolves `raw.githubusercontent.com` to the `api_server` container's own loopback. The in-app release-notes notifications are therefore not shown.

Data leaves AWS only when you configure it: connectors (Google Drive, Slack, web pages and so on) connect to the systems you choose with the credentials you provide, and other LLM providers, web search, URL-opening tools, MCP servers or SSO providers you add are contacted as configured. Email goes from SES to its recipients. No telemetry or customer data is sent to FOSSonCloud or Ordinary Experts.

The instance holds no durable state. Postgres, Redis, OpenSearch, and the file store are all external, and the embedding model cache is baked into the AMI, so there is no data volume. Replacing the instance (on a stack update or by hand) is safe and is the standard way to recover from a bad instance.

## Deployment

### Required parameters

- `AlbCertificateArn`: the ARN of an ACM certificate in the stack's region that covers `DnsHostname`.
- `DnsRoute53HostedZoneName`: a Route 53 public hosted zone in the account (for example `example.com`). The stack creates the hostname record and the SES DKIM records in it.
- `DnsHostname`: the hostname users will visit (for example `onyx.example.com`).
- `AlbIngressCidr`: the CIDR allowed to reach the load balancer. Use `0.0.0.0/0` for a public site or your office range for a private one.

### BedrockModelId and Bedrock model access

The `BedrockModelId` parameter is the Bedrock model ID or inference profile ID that the stack seeds as Onyx's default chat model. The default is `global.anthropic.claude-sonnet-5-5`, a global cross-region inference profile that is available in every supported region. Prompts stay within AWS; Amazon Bedrock does not store or train on them. The default `global.` inference profile may process a request in any commercial AWS region; a geographic profile (`us.`, `eu.`, `jp.`, `au.`, `in.`, `ca.`) keeps processing within that geography.

Before first use, enable access to the model in the Amazon Bedrock console **in the region where you deploy the stack**: open Bedrock, choose **Model access** in the left navigation, and request access to the chosen model. Until access is granted, chat requests fail with an access-denied error from Bedrock.

Data residency: to keep inference within one geography, pass the profile with your region's prefix in `BedrockModelId`, where one exists: `us.` (US regions and ca-central-1), `eu.` (EU regions), `jp.` (ap-northeast-1, ap-northeast-3), `au.` (ap-southeast-2), `in.` (ap-south-1) or `ca.` (ca-central-1). For example `eu.anthropic.claude-sonnet-5-5` in `eu-west-1`. ap-northeast-2, ap-southeast-1 and sa-east-1 offer only `global.` Claude profiles. The seed adds every current Claude model with the same prefix to the model dropdown. If you pass a wrong value, the stack still deploys; the mistake shows up as a failed **Test** on the provider under **Admin > Language Models** in the Onyx UI, where the model name can be corrected without redeploying.

The seed only runs when no LLM provider exists yet, so changes you make in the admin UI survive instance replacement.

### SES and email verification

Onyx sends invitation, verification, and notification email through SES from `no-reply@<DnsRoute53HostedZoneName>`. New AWS accounts start in the SES sandbox, which only delivers to verified addresses. The `RequireEmailVerification` parameter therefore defaults to `false`, so the first administrator can register without receiving email. Once your account is out of the SES sandbox, set `RequireEmailVerification` to `true` on a stack update to require new users to verify their address before signing in.

Two more parameters matter if you already use SES or OpenSearch in the account: `SesCreateDomainIdentity` (set to `false` if the hosted zone's domain identity already exists) and `OpenSearchServiceCreateServiceLinkedRole` (set to `false` if the account already has the `AWSServiceRoleForAmazonOpenSearchService` role).

Deployment takes about 20 minutes (17 minutes measured in us-east-1); the OpenSearch Service domain is the long pole. The Aurora cluster and the OpenSearch domain are created first; the instance then runs database migrations and waits for the API and web containers before signaling CloudFormation.

## First use

Open the URL in the `DnsSiteUrlOutput` stack output and register. The first user to register becomes the administrator; later registrations are regular users (or require an invitation, depending on how you configure Onyx).

Everything else is in the admin panel, reached from the user menu:

- **Admin > Language Models** lists the Amazon Bedrock provider the stack seeded, with every current Claude model (Sonnet, Opus, Haiku) that shares `BedrockModelId`'s prefix (`global.`, `us.`, `eu.`, ...) so you can switch models from the chat dropdown; `BedrockModelId` is the default. Use **Test** to confirm Bedrock access, add models, or change the default.
- **Admin > Connectors** is where you add sources to index (Google Drive, Confluence, Slack, GitHub, Jira, Notion, SharePoint, web pages, file uploads, and others). Indexing runs in the `background` container and the results land in OpenSearch.
- **Admin > Assistants** is where agents with their own instructions, knowledge, and tools are created and shared.

## Sizing

The default instance type is `m7g.xlarge` (4 vCPU, 16 GB). Upstream recommends this size for the full compose stack including Postgres and OpenSearch; with those moved to managed services, the seven remaining containers fit with headroom for a team. Larger Graviton sizes can be selected with `AsgInstanceType` if indexing throughput or concurrent users demand it.

The OpenSearch Service domain defaults to a single `m6g.large.search` node (8 GB memory). The upstream rule of thumb at small scale is about 2 GB of OpenSearch memory per GB of indexed source documents and disk of about 1.45 times the source data, so the default is suited to a few gigabytes of documents. Scale the node type and storage with the `OpenSearchService*` parameters when you plan to index more.

Aurora and ElastiCache instance classes are also parameters; the defaults are suitable for a team-sized deployment.

## Security notes

- Only the load balancer is exposed, on ports 80 (redirects to HTTPS) and 443, to `AlbIngressCidr`. The instance, Aurora, ElastiCache, and OpenSearch are in private subnets and accept traffic only from the load balancer or the instance security group.
- The code interpreter container mounts the host Docker socket to launch sandboxed executors, as upstream ships it. Access to the Docker socket is equivalent to root on the instance. This is acceptable because the instance is single-tenant and holds no state, but treat anyone who can run code through Onyx as having root on the instance.
- All generated credentials (database, SMTP, Onyx application secrets) live in Secrets Manager and are read by the instance at boot. Nothing is written into the template or stack parameters.
- Access to S3 and OpenSearch uses the instance role only. There are no static access keys for either, and the OpenSearch domain's access policy grants only that role.
- Onyx's "LLM Environment Variable Injection" (Admin > Security > Network Safety) is turned off at first boot. With it on, an LLM provider's custom settings that have no LiteLLM argument are copied into the process environment during calls; the seeded Bedrock provider has none. With it on, Onyx also streams calls that would otherwise not stream, and a model's rejection of a reasoning parameter then fails the request instead of being retried without it (on Onyx v4.9.0 this broke search with Claude Sonnet 5.5; v4.9.9 sends Sonnet 5.5 a parameter it accepts). An admin who adds a provider that needs it can turn it back on; the stack never changes a value an admin has set.
- No SSH key pair is required (`AsgKeyName` is optional and empty by default). Shell access is through AWS Systems Manager Session Manager.

## Operations

### Logs

Container logs are sent by the Docker `awslogs` driver to the **application** log group as streams named `<instance-id>-onyx-<service>-1`, for example `i-0123456789abcdef0-onyx-api_server-1`. System logs (cloud-init, syslog, auth, SSM agent, CloudWatch agent) are sent by the CloudWatch agent to the **system** log group. Both log group names are in the stack resources (`AsgAppLogGroup` and `AsgSystemLogGroup`). User data output, including the Bedrock seed result, is in `<instance-id>-/var/log/cloud-init-output.log` in the system log group.

### On the instance

Connect with Session Manager (`aws ssm start-session --target <instance-id>`), then:

```bash
sudo systemctl status onyx
sudo docker compose -f /opt/onyx/docker-compose.yml ps
sudo docker compose -f /opt/onyx/docker-compose.yml logs --tail 100 api_server
```

`onyx.service` is a oneshot systemd unit that runs `docker compose up -d`; `systemctl restart onyx` takes the whole stack down and up. If you recreate a single backend container by hand (for example `docker compose up -d api_server`), also run `docker compose -f /opt/onyx/docker-compose.yml restart nginx`, because nginx resolves the upstream container addresses when it starts.

### Replacing the instance

Change the `AsgReprovisionString` parameter to any new value and update the stack. The Auto Scaling Group replaces the instance, which re-reads secrets, rewrites `/opt/onyx/.env`, and runs migrations against the existing database. Because the instance is stateless, nothing is lost. Changing `BedrockModelId` or `RequireEmailVerification` already changes the launch template's user data, so the Auto Scaling Group replaces the instance on its own; `AsgReprovisionString` is for forcing a replacement when nothing else changed.

## Upgrading

Upgrades to new Onyx versions follow the shared process in [aws-marketplace-utilities/UPGRADE.md](https://github.com/ordinaryexperts/aws-marketplace-utilities/blob/develop/UPGRADE.md). The Onyx-specific checklist (version pins, upstream compose and nginx diffs, the Bedrock seed script's upstream dependencies, and environment variable renames) is in this repository's [CLAUDE.md](CLAUDE.md).

## Support

Email support is included with the subscription: [support@fossoncloud.com](mailto:support@fossoncloud.com). A complimentary one-hour onboarding session is available on request. Bug reports and feature requests go to the [GitHub issues](https://github.com/ordinaryexperts/aws-marketplace-oe-patterns-onyx/issues); see <https://fossoncloud.com/support/> for details.

