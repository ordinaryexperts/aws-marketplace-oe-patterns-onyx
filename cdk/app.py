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
