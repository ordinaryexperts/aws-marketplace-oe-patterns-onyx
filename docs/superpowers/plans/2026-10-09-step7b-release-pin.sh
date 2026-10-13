#!/bin/bash
# Plan 2 Task 8 Step 7b: wait for the cdk-common 4.6.0 tag, then switch the Onyx pattern to the
# released dependency and re-verify (unit tests, synth, import source, taskcat).
set -u
REPO=/home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-onyx
CDKC=/home/dylan/src/oe/patterns/aws-marketplace-oe-patterns-cdk-common
cd "$REPO"

for i in $(seq 1 240); do   # up to 4 hours, every 60s
  if git -C "$CDKC" ls-remote --tags origin refs/tags/4.6.0 2>/dev/null | grep -q 4.6.0; then
    echo "tag 4.6.0 found on origin (poll $i)"; break
  fi
  [ $i -eq 240 ] && { echo "TAG 4.6.0 NOT FOUND AFTER 4 HOURS"; exit 2; }
  sleep 60
done

sed -i 's/^OE_PATTERNS_CDK_COMMON_VERSION="4.5.2"$/OE_PATTERNS_CDK_COMMON_VERSION="4.6.0"/' cdk/setup.py
grep -n '^OE_PATTERNS_CDK_COMMON_VERSION' cdk/setup.py
sed -i 's|^# Bump to 4.6.0 at release (Task 8 Step 7b). During development the local cdk-common$|# Released cdk-common. During development the local cdk-common checkout can be mounted over it|' cdk/setup.py
mkdir -p /tmp/claude-1000/onyx-override-backup && mv docker-compose.override.yml /tmp/claude-1000/onyx-override-backup/ && echo "override moved out"

eval "$(aws configure export-credentials --profile oe-patterns-dev --format env)"
export AWS_DEFAULT_REGION=us-east-1 AWS_REGION=us-east-1
make rebuild > logs/7b-rebuild.log 2>&1 || { echo "REBUILD FAILED"; tail -20 logs/7b-rebuild.log; exit 1; }
echo "rebuild ok"
docker compose run --rm devenv python3 -c "import oe_patterns_cdk_common, inspect; print('cdk-common from:', oe_patterns_cdk_common.__file__); import oe_patterns_cdk_common.asg as a; print('imds_hop_limit:', 'imds_hop_limit' in inspect.signature(a.Asg.__init__).parameters)" 2>/dev/null | grep -v Creating
make test-unit 2>&1 | grep -E "passed|failed" | tail -1
make synth-to-file 2>&1 | tail -1
make test-main > logs/7b-taskcat-$(date +%Y%m%d-%H%M%S).log 2>&1; echo "taskcat exit=$?"
grep -E "CREATE_COMPLETE|DELETE_COMPLETE|FAILED|ROLLBACK" "$(ls -t logs/7b-taskcat-*.log | head -1)" | tail -4 | cut -c1-120
echo "STEP 7B DONE"
