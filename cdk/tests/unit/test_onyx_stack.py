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


def test_default_bedrock_model_is_a_global_profile():
    # global. profiles are listed in every supported region; us./eu./... exist only in some.
    assert BEDROCK_DEFAULT_MODEL_ID.startswith("global.anthropic.claude-")


def test_containers_can_reach_the_instance_role_through_imdsv2():
    md = _launch_template(synth())["Properties"]["LaunchTemplateData"]["MetadataOptions"]
    assert md["HttpTokens"] == "required"
    assert md["HttpPutResponseHopLimit"] == 2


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
    statements = bedrock["PolicyDocument"]["Statement"]
    by_actions = {tuple(sorted(s["Action"])): s for s in statements}
    list_stmt = by_actions[("bedrock:ListFoundationModels", "bedrock:ListInferenceProfiles")]
    assert list_stmt["Resource"] == "*"
    invoke_stmt = by_actions[("bedrock:GetInferenceProfile", "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream")]
    assert invoke_stmt["Resource"] != "*"
    assert len(invoke_stmt["Resource"]) == 3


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
    expected = {
        "EncryptionKeySecret": ("ENCRYPTION_KEY_SECRET", 64),
        "UserAuthSecret": ("USER_AUTH_SECRET", 64),
        "DbReadonlySecret": ("DB_READONLY_PASSWORD", 32),
    }
    for logical_id, (key, length) in expected.items():
        gen = secrets[logical_id]["Properties"]["GenerateSecretString"]
        assert gen["GenerateStringKey"] == key
        assert gen["PasswordLength"] == length


def test_instance_type_choices_fit_onyx():
    param = synth().to_json()["Parameters"]["AsgInstanceType"]
    assert param["Default"] == "m7g.xlarge"
    allowed = set(param["AllowedValues"])
    assert "m7g.xlarge" in allowed and "m7g.2xlarge" in allowed
    for too_small in ("m7g.medium", "m7g.large", "c7g.xlarge", "t4g.xlarge", "a1.xlarge"):
        assert too_small not in allowed, too_small


def test_data_services_accept_traffic_only_from_the_instance():
    resources = synth().to_json()["Resources"]
    for logical_id, port in (("DbSgIngress", 5432), ("RedisSgIngress", 6379), ("OpenSearchServiceSgIngress", 443)):
        props = resources[logical_id]["Properties"]
        assert props["FromPort"] == port and props["ToPort"] == port
        assert props["SourceSecurityGroupId"] == {"Ref": "AsgSg"}


def test_root_volume_is_encrypted_gp3_on_the_debian_root_device():
    mapping = _launch_template(synth())["Properties"]["LaunchTemplateData"]["BlockDeviceMappings"][0]
    # Debian 13's root device; with Ubuntu's /dev/sda1 the mapping would add a second, unused volume.
    assert mapping["DeviceName"] == "/dev/xvda"
    assert mapping["Ebs"] == {"Encrypted": True, "VolumeSize": 40, "VolumeType": "gp3"}


def _user_data(t):
    return _launch_template(t)["Properties"]["LaunchTemplateData"]["UserData"]["Fn::Base64"]["Fn::Sub"][0]


def test_redis_endpoint_is_looked_up_at_boot():
    t = synth()
    ud = _user_data(t)
    assert "describe-cache-clusters" in ud
    assert "${RedisCluster.RedisEndpoint" not in ud
    assert "# REDIS_ENDPOINT_WAIT" not in ud
    # The lookup must run before the .env that consumes $REDIS_HOST is written.
    assert ud.index("describe-cache-clusters") < ud.index("cat <<EOF > /opt/onyx/.env")
    policies = t.to_json()["Resources"]["AsgInstanceRole"]["Properties"]["Policies"]
    describe = [p for p in policies if p["PolicyName"] == "AllowDescribeRedisCluster"]
    assert len(describe) == 1
    assert describe[0]["PolicyDocument"]["Statement"][0]["Action"] == "elasticache:DescribeCacheClusters"


def test_first_use_instructions_output():
    assert "FirstUseInstructions" in synth().to_json()["Outputs"]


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
    assert "SesGenerateSMTPPasswordCustomResource" in asg["DependsOn"]
    assert asg["CreationPolicy"]["ResourceSignal"]["Timeout"] == "PT35M"


def test_lambda_runtimes_are_supported():
    t = synth().to_json()
    runtimes = {r["Properties"]["Runtime"] for r in t["Resources"].values() if r["Type"] == "AWS::Lambda::Function"}
    assert runtimes and "python3.10" not in runtimes
