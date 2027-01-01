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

# SesCreateDomainIdentity=false: several pattern dev stacks share the dev.patterns.ordinaryexperts.com
# zone, and a stack that creates the domain identity collides with (or deletes, on destroy) one that
# another stack owns. Email then only works once that identity exists and is verified.
deploy: build clean-cdk
	docker compose run -w /code/cdk --rm devenv cdk deploy \
	--require-approval never \
	--parameters AlbCertificateArn=arn:aws:acm:us-east-1:992593896645:certificate/943928d7-bfce-469c-b1bf-11561024580e \
	--parameters AlbIngressCidr=0.0.0.0/0 \
	--parameters AsgAmiIdv100=ami-0e996ce7e395f779f \
	--parameters AsgReprovisionString=20261009.1 \
	--parameters DnsHostname=onyx-${USER}.dev.patterns.ordinaryexperts.com \
	--parameters DnsRoute53HostedZoneName=dev.patterns.ordinaryexperts.com \
	--parameters OpenSearchServiceCreateServiceLinkedRole="false" \
	--parameters SesCreateDomainIdentity="false"
