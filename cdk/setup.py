import setuptools

CDK_VERSION="2.225.0"
# Released cdk-common. During development the local cdk-common checkout can be mounted over it
# checkout is mounted over this via docker-compose.override.yml.
OE_PATTERNS_CDK_COMMON_VERSION="4.11.0"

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
