import os
import subprocess

from aws_cdk import (
    Aws,
    aws_elasticloadbalancingv2,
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

AMI_ID = "ami-0ad1dbdd11b5b2090"  # ordinary-experts-patterns-onyx-1.0.0-20270101-1025 (prod, Debian 13, Onyx v4.9.9)
NEXT_RELEASE_PREFIX = "v100"
# Global cross-region inference profile: listed in every supported region (checked 2026-12-30).
BEDROCK_DEFAULT_MODEL_ID = "global.anthropic.claude-sonnet-5-5"
# Must be >= 2.9 for the k-NN and neural-search plugins Onyx uses; 3.5 is the version the
# pattern was tested against.
OPENSEARCH_ENGINE_VERSION = "OpenSearch_3.5"


class OnyxStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        vpc = Vpc(self, "Vpc")

        self.bedrock_model_id_param = CfnParameter(
            self,
            "BedrockModelId",
            default=BEDROCK_DEFAULT_MODEL_ID,
            description="Required: Amazon Bedrock model ID or inference profile ID seeded as the default chat model. The other Claude models with the same prefix are added to the provider automatically so they can be chosen in the model dropdown. The default global. profile works in every supported region and may process requests in any commercial AWS region. To keep processing in one geography, use a profile with your region's prefix (us., eu., jp., au., in. or ca.) where one exists. Enable access to the models in the Bedrock console for this region before first use."
        )
        self.require_email_verification_param = CfnParameter(
            self,
            "RequireEmailVerification",
            allowed_values=["true", "false"],
            default="false",
            description="Optional: Require new users to verify their email address via SES before signing in. Leave 'false' until your SES account is out of the sandbox; otherwise the first admin cannot complete registration."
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
            "EncryptionKey",
            generate_string_key="ENCRYPTION_KEY_SECRET",
            secret_string_template="{}",
            password_length=64
        )
        user_auth_secret = Secret(
            self,
            "UserAuth",
            generate_string_key="USER_AUTH_SECRET",
            secret_string_template="{}",
            password_length=64
        )
        db_readonly_secret = Secret(
            self,
            "DbReadonly",
            generate_string_key="DB_READONLY_PASSWORD",
            secret_string_template="{}",
            password_length=32
        )

        # Instance role policies. Bedrock's list actions feed the admin UI's model
        # picker (Onyx fetches Bedrock models from the AWS API), not only the seed.
        bedrock_policy = aws_iam.CfnRole.PolicyProperty(
            policy_document=aws_iam.PolicyDocument(
                statements=[
                    # List actions only work on "*".
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=[
                            "bedrock:ListFoundationModels",
                            "bedrock:ListInferenceProfiles"
                        ],
                        resources=["*"]
                    ),
                    # Invoke is scoped to foundation models (any region, for cross-region profiles)
                    # and this account's inference profiles. Provisioned-throughput, custom or
                    # Marketplace model endpoints need an admin to extend the role.
                    aws_iam.PolicyStatement(
                        effect=aws_iam.Effect.ALLOW,
                        actions=[
                            "bedrock:InvokeModel",
                            "bedrock:InvokeModelWithResponseStream",
                            "bedrock:GetInferenceProfile"
                        ],
                        resources=[
                            f"arn:{Aws.PARTITION}:bedrock:*::foundation-model/*",
                            f"arn:{Aws.PARTITION}:bedrock:*:{Aws.ACCOUNT_ID}:inference-profile/*",
                            f"arn:{Aws.PARTITION}:bedrock:*:{Aws.ACCOUNT_ID}:application-inference-profile/*"
                        ]
                    )
                ]
            ),
            policy_name="AllowBedrock"
        )
        # Defence in depth: the domain's resource policy (scoped to this role) already authorizes
        # these calls for a same-account principal. domain/* rather than the domain ARN because
        # referencing the domain here while its access policy references this role is a cycle.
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
        # Look the Redis endpoint up at boot: Fn::GetAtt RedisEndpoint.* can resolve
        # empty when the launch template is created before the cluster has an endpoint.
        if user_data.count("# REDIS_ENDPOINT_WAIT\n") != 1:
            raise ValueError("onyx/user_data.sh must contain exactly one '# REDIS_ENDPOINT_WAIT' line")
        user_data = user_data.replace("# REDIS_ENDPOINT_WAIT\n", redis.wait_for_endpoint_user_data())
        asg = Asg(
            self,
            "Asg",
            additional_iam_role_policies=[bedrock_policy, opensearch_policy, bucket_policy, redis.describe_policy()],
            ami_id=AMI_ID,
            ami_id_param_name_suffix=NEXT_RELEASE_PREFIX,
            # 30 minutes for migrations and container start-up, plus the Redis endpoint wait (5).
            create_and_update_timeout_minutes=35,
            default_instance_type="m7g.xlarge",
            # Onyx needs ~16 GB: drop burstable/compute-optimized families and the medium/large sizes
            # (".large" with the dot so xlarge survives the endswith filter).
            excluded_instance_families=["a1", "c7g", "t4g"],
            excluded_instance_sizes=[".medium", ".large"],
            imds_hop_limit=2,
            # Same size as the AMI; the mapping exists to force an encrypted gp3 root volume.
            # The Debian 13 AMI's root device is /dev/xvda (cdk-common defaults to Ubuntu's /dev/sda1).
            root_volume_device_name="/dev/xvda",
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
        alb.alb.load_balancer_attributes = [
            aws_elasticloadbalancingv2.CfnLoadBalancer.LoadBalancerAttributeProperty(
                key="idle_timeout.timeout_seconds",
                value="300"
            )
        ]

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
