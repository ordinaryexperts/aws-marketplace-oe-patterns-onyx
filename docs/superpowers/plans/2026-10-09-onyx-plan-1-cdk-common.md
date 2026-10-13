# Onyx Pattern — Plan 1 of 2: cdk-common Construct Changes

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the three additive construct options the Onyx pattern needs to `oe-patterns-cdk-common`, release them as version 4.6.0, with no change to what existing patterns synthesize.

**Architecture:** Two constructs gain keyword arguments with defaults that reproduce today's output. `Asg` gets `imds_hop_limit` (so containers on the Docker bridge can reach the instance role through IMDSv2). `OpenSearchService` gets `engine_version`, `enforce_https`, and `access_principal_arns` (so a domain can run a modern OpenSearch engine over HTTPS with SigV4 auth scoped to one IAM role).

**Tech Stack:** Python 3, aws-cdk-lib 2.225.0, pytest via `make test` (runs inside the devenv Docker container).

**Spec:** `aws-marketplace-oe-patterns-onyx/docs/superpowers/specs/2026-10-09-onyx-pattern-design.md`, Section 4.

**Repo:** `/home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-cdk-common` (git-flow; work on a `feature/onyx-support` branch off `develop`).

**House rules that override the usual plan template:**
- Never run `git commit` or `git tag`. At each "Checkpoint" step, list the changed files and stop so Dylan can commit. Dylan also cuts the release.
- Do not edit `common.mk` anywhere.
- Every test and synth command runs through `make` (Docker). Never run `pytest` or `cdk` directly on the host.

---

## File structure

| File | Change | Responsibility |
|---|---|---|
| `oe_patterns_cdk_common/asg.py` | modify `__init__` signature and the launch template `metadata_options` | `imds_hop_limit` |
| `oe_patterns_cdk_common/open_search_service.py` | modify `__init__` signature, `self.port`, access policy, domain properties | `engine_version`, `enforce_https`, `access_principal_arns` |
| `oe_patterns_cdk_common/tests/test_asg.py` | append two tests | hop limit default and explicit |
| `oe_patterns_cdk_common/tests/test_open_search_service.py` | append two tests | defaults unchanged; managed options |
| `CHANGELOG.md` | add entries under `# Unreleased` | release notes |
| `CLAUDE.md` | one line per new option under the ASG and OpenSearch bullets | docs |

---

### Task 1: Branch and baseline

- [ ] **Step 1: Create the feature branch**

```bash
cd /home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-cdk-common
git checkout develop && git pull
git checkout -b feature/onyx-support
```

- [ ] **Step 2: Run the existing suite to establish a green baseline**

Run: `make test`
Expected: all tests pass (the last line reads `== N passed in …`). If anything fails before you change code, stop and report it; do not continue on a red baseline.

---

### Task 2: `Asg.imds_hop_limit`

**Files:**
- Modify: `oe_patterns_cdk_common/asg.py` (signature at lines 56–84; `metadata_options` at ~line 626)
- Test: `oe_patterns_cdk_common/tests/test_asg.py`

- [ ] **Step 1: Append the failing tests**

Append to `oe_patterns_cdk_common/tests/test_asg.py`:

```python
def test_imds_hop_limit_default_leaves_template_unchanged():
  stack = Stack()
  vpc = Vpc(stack, 'TestVpc')
  Asg(
    stack,
    'TestAsg',
    ami_id="test",
    vpc=vpc
  )
  template = assertions.Template.from_stack(stack)
  launch_template = template.find_resources('AWS::EC2::LaunchTemplate')
  metadata_options = launch_template['TestAsgLaunchTemplate']['Properties']['LaunchTemplateData']['MetadataOptions']

  assert metadata_options == {'HttpTokens': 'required'}

def test_imds_hop_limit_explicit():
  stack = Stack()
  vpc = Vpc(stack, 'TestVpc')
  Asg(
    stack,
    'TestAsg',
    ami_id="test",
    imds_hop_limit=2,
    vpc=vpc
  )
  template = assertions.Template.from_stack(stack)
  launch_template = template.find_resources('AWS::EC2::LaunchTemplate')
  metadata_options = launch_template['TestAsgLaunchTemplate']['Properties']['LaunchTemplateData']['MetadataOptions']

  assert metadata_options == {'HttpTokens': 'required', 'HttpPutResponseHopLimit': 2}
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `make test`
Expected: `test_imds_hop_limit_explicit` FAILS with `TypeError: ... got an unexpected keyword argument 'imds_hop_limit'`. The default test passes already (that is fine; it guards the template shape).

- [ ] **Step 3: Add the argument**

In `oe_patterns_cdk_common/asg.py`, in the `__init__` signature, add one line after `health_check_type: str = 'EC2',`:

```python
            imds_hop_limit: int = 1,
```

- [ ] **Step 4: Emit the hop limit only when it differs from the EC2 default**

Replace the existing block

```python
                metadata_options=aws_ec2.CfnLaunchTemplate.MetadataOptionsProperty(
                    http_tokens="required",
                ),
```

with

```python
                metadata_options=aws_ec2.CfnLaunchTemplate.MetadataOptionsProperty(
                    http_put_response_hop_limit=imds_hop_limit if imds_hop_limit != 1 else None,
                    http_tokens="required",
                ),
```

Why `None` for the default: CDK omits `None` properties, so patterns that do not pass the argument synthesize byte-for-byte the same template as before.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `make test`
Expected: both new tests PASS; nothing else changed.

- [ ] **Step 6: Checkpoint**

Report to Dylan: `asg.py` and `tests/test_asg.py` changed; ready to commit as `Add Asg imds_hop_limit option`.

---

### Task 3: `OpenSearchService` engine, HTTPS, and access-principal options

**Files:**
- Modify: `oe_patterns_cdk_common/open_search_service.py` (signature at lines 18–26; `self.port` at line 29; access policy and `CfnDomain` at lines ~170–205)
- Test: `oe_patterns_cdk_common/tests/test_open_search_service.py`

- [ ] **Step 1: Append the failing tests**

Append to `oe_patterns_cdk_common/tests/test_open_search_service.py`:

```python
def test_open_search_service_defaults_unchanged():
  stack = Stack()
  vpc = Vpc(stack, "TestVpc")
  oss = OpenSearchService(stack, "TestOpenSearchService", vpc=vpc)
  template = assertions.Template.from_stack(stack)
  props = template.find_resources('AWS::OpenSearchService::Domain')['TestOpenSearchServiceDomain']['Properties']

  assert oss.port == 80
  assert props['EngineVersion'] == 'Elasticsearch_7.10'
  assert 'DomainEndpointOptions' not in props
  statement = props['AccessPolicies']['Statement'][0]
  assert statement['Action'] == 'es:*'
  assert statement['Principal'] == {'AWS': '*'}

def test_open_search_service_managed_options():
  stack = Stack()
  vpc = Vpc(stack, "TestVpc")
  oss = OpenSearchService(
    stack,
    "TestOpenSearchService",
    access_principal_arns=["arn:aws:iam::123456789012:role/test-instance-role"],
    enforce_https=True,
    engine_version="OpenSearch_3.5",
    vpc=vpc
  )
  template = assertions.Template.from_stack(stack)
  props = template.find_resources('AWS::OpenSearchService::Domain')['TestOpenSearchServiceDomain']['Properties']

  assert oss.port == 443
  assert props['EngineVersion'] == 'OpenSearch_3.5'
  assert props['DomainEndpointOptions'] == {
    'EnforceHTTPS': True,
    'TLSSecurityPolicy': 'Policy-Min-TLS-1-2-PFS-2023-10'
  }
  statement = props['AccessPolicies']['Statement'][0]
  assert statement['Action'] == 'es:ESHttp*'
  assert statement['Principal'] == {'AWS': 'arn:aws:iam::123456789012:role/test-instance-role'}
```

Note on shapes: CDK collapses a one-element action list to a string and `AnyPrincipal` renders as `{"AWS": "*"}`. If the first run shows a different rendering for the default case, print the resource with `print_resource(template, 'AWS::OpenSearchService::Domain')` (helper in `tests/__init__.py`) and match the assertion to what is actually emitted today. The default assertion's job is to pin current output, not to prescribe it.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `make test`
Expected: `test_open_search_service_managed_options` FAILS with `TypeError: ... unexpected keyword argument 'access_principal_arns'`; the defaults test PASSES (or is adjusted per the note above and then passes).

- [ ] **Step 3: Add the arguments and port logic**

In `oe_patterns_cdk_common/open_search_service.py` replace the signature and `self.port` line:

```python
    def __init__(
            self,
            scope: Construct,
            id: str,
            vpc: Vpc,
            access_principal_arns: 'list[str]' = [],
            allowed_instance_types: 'list[str]' = [],
            default_instance_type: str = 't3.small.search',
            enforce_https: bool = False,
            engine_version: str = "Elasticsearch_7.10",
            **props):
        super().__init__(scope, id, **props)

        self.id = id
        self.port = 443 if enforce_https else 80
```

- [ ] **Step 4: Scope the access policy when principals are given**

Replace the `access_policies=aws_iam.PolicyDocument(...)` block with:

```python
        if access_principal_arns:
            access_policy_actions = ["es:ESHttp*"]
            access_policy_principals = [aws_iam.ArnPrincipal(arn) for arn in access_principal_arns]
        else:
            access_policy_actions = ["es:*"]
            access_policy_principals = [aws_iam.AnyPrincipal()]

        access_policies=aws_iam.PolicyDocument(
            statements=[
                aws_iam.PolicyStatement(
                    effect=aws_iam.Effect.ALLOW,
                    actions=access_policy_actions,
                    principals=access_policy_principals,
                    resources=[
                        f"arn:{Aws.PARTITION}:es:{Aws.REGION}:{Aws.ACCOUNT_ID}:domain/*"
                    ]
                )
            ]
        )
```

The single `domain/*` resource is kept on purpose: that wildcard already matches both the domain ARN and every path under it, so no second resource entry is needed.

- [ ] **Step 5: Add endpoint options and the engine version to the domain**

Immediately before `self.domain = aws_opensearchservice.CfnDomain(` add:

```python
        domain_endpoint_options = None
        if enforce_https:
            domain_endpoint_options = aws_opensearchservice.CfnDomain.DomainEndpointOptionsProperty(
                enforce_https=True,
                tls_security_policy="Policy-Min-TLS-1-2-PFS-2023-10"
            )
```

Inside the `CfnDomain(...)` call, add `domain_endpoint_options=domain_endpoint_options,` after `cluster_config=...` and change `engine_version="Elasticsearch_7.10",` to `engine_version=engine_version,`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `make test`
Expected: all tests PASS, including `test_asg.py` and the two existing OpenSearch tests.

- [ ] **Step 7: Checkpoint**

Report to Dylan: `open_search_service.py` and `tests/test_open_search_service.py` changed; ready to commit as `Add OpenSearchService engine_version, enforce_https, access_principal_arns options`.

---

### Task 4: Docs and release handoff

**Files:**
- Modify: `CHANGELOG.md`
- Modify: `CLAUDE.md`

- [ ] **Step 1: Add changelog entries**

Under `# Unreleased` in `CHANGELOG.md` add:

```markdown
* Add `imds_hop_limit` option to `Asg` (default 1, unchanged). Set to 2 when containers on the instance must reach the instance role through IMDSv2.
* Add `engine_version`, `enforce_https`, and `access_principal_arns` options to `OpenSearchService`. Defaults reproduce the previous template (Elasticsearch 7.10, HTTP on port 80, `es:*` to any principal). With `enforce_https=True` the construct's `port` becomes 443; with `access_principal_arns` the access policy allows only `es:ESHttp*` to those principals, which is what SigV4-signed clients need.
```

- [ ] **Step 2: Document the options in CLAUDE.md**

In the `### Core Constructs` list, under the `ASG` bullet add `   - IMDSv2 hop limit (`imds_hop_limit`) for container workloads`, and under `open_search_service.py` extend the line to `OpenSearch Service domain (engine version, HTTPS enforcement, and IAM-principal-scoped access policy are optional arguments)`.

- [ ] **Step 3: Full suite one more time**

Run: `make test`
Expected: all PASS.

- [ ] **Step 4: Checkpoint and release request**

Report to Dylan:
- Changed: `CHANGELOG.md`, `CLAUDE.md`.
- Ask Dylan to commit, merge `feature/onyx-support` per git-flow, and tag `4.6.0` (the CHANGELOG heading `# Unreleased` becomes `# 4.6.0` at release time, matching previous entries).
- Plan 2 pins `oe-patterns-cdk-common@4.6.0` in the Onyx pattern's `cdk/requirements.txt`; it cannot start until the tag exists on GitHub.
