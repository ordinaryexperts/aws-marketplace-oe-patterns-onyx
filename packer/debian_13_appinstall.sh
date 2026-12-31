#!/bin/bash
# Packer's execute_command invokes this as `bash <path>`, which makes any
# shebang flags a no-op. Set errexit/nounset/xtrace/pipefail explicitly so
# provisioning failures abort the build instead of silently shipping a
# broken AMI. Nothing in the AMI build handles secrets, so xtrace is safe here.
set -euxo pipefail

# aws-marketplace-utilities release with the shared pre/postinstall scripts
SCRIPT_VERSION=1.15.0
SCRIPT_PREINSTALL=debian_13_preinstall.sh
SCRIPT_POSTINSTALL=debian_13_postinstall.sh
ONYX_VERSION=v4.9.0
CODE_INTERPRETER_VERSION=0.4.8

# preinstall steps
curl -fsSO "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_PREINSTALL"
chmod +x $SCRIPT_PREINSTALL
# arm64 builder: without --use-graviton the preinstall fetches amd64 AWS CLI / CloudWatch agent
./$SCRIPT_PREINSTALL --use-graviton
rm $SCRIPT_PREINSTALL

# The Debian 13 EC2 image ships qemu-utils only because cloud-image-utils depends on it
# (cloud-localds/mount-image-callback, workstation tools for building seed and disk images),
# pulled in by the cloud-utils metapackage that cloud-initramfs-growroot depends on. Nothing
# on an Onyx instance uses qemu, and it is the largest single source of scanner findings.
# Root partition growth still happens at first boot: cloud-init's growpart module uses
# growpart from cloud-guest-utils, which stays installed.
export DEBIAN_FRONTEND=noninteractive
apt-get -y purge qemu-utils cloud-image-utils cloud-utils cloud-initramfs-growroot
if dpkg-query -W -f='${db:Status-Abbrev} ${Package}\n' 'qemu*' 2>/dev/null | grep -q '^ii'; then
    echo "ERROR: a qemu package is still installed"; exit 1
fi
command -v growpart
if dpkg-query -W -f='${db:Status-Abbrev}\n' cloud-init cloud-guest-utils | grep -qv '^ii'; then
    echo "ERROR: cloud-init or cloud-guest-utils was removed"; exit 1
fi

# aws cloudwatch: system logs only. Container stdout/stderr goes to the
# application log group through the Docker awslogs driver (see docker-compose.yml).
cat <<EOF > /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json
{
  "agent": {
    "metrics_collection_interval": 60,
    "run_as_user": "root",
    "logfile": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log"
  },
  "metrics": {
    "metrics_collected": {
      "collectd": {
        "metrics_aggregation_interval": 60
      },
      "disk": {
        "measurement": ["used_percent"],
        "metrics_collection_interval": 60,
        "resources": ["*"]
      },
      "mem": {
        "measurement": ["mem_used_percent"],
        "metrics_collection_interval": 60
      }
    },
    "append_dimensions": {
      "ImageId": "\${aws:ImageId}",
      "InstanceId": "\${aws:InstanceId}",
      "InstanceType": "\${aws:InstanceType}",
      "AutoScalingGroupName": "\${aws:AutoScalingGroupName}"
    }
  },
  "logs": {
    "logs_collected": {
      "files": {
        "collect_list": [
          {
            "file_path": "/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/opt/aws/amazon-cloudwatch-agent/logs/amazon-cloudwatch-agent.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/dpkg.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/dpkg.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/apt/history.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/apt/history.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/cloud-init.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/cloud-init.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/cloud-init-output.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/cloud-init-output.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/auth.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/auth.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/syslog",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/syslog",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/amazon/ssm/amazon-ssm-agent.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/amazon/ssm/amazon-ssm-agent.log",
            "timezone": "UTC"
          },
          {
            "file_path": "/var/log/amazon/ssm/errors.log",
            "log_group_name": "ASG_SYSTEM_LOG_GROUP_PLACEHOLDER",
            "log_stream_name": "{instance_id}-/var/log/amazon/ssm/errors.log",
            "timezone": "UTC"
          }
        ]
      }
    },
    "log_stream_name": "{instance_id}"
  }
}
EOF

# Docker Engine and the compose plugin from Docker's official Debian apt repository
# (arm64 packages come from the same repo).
# https://docs.docker.com/engine/install/debian/#install-using-the-repository
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
cat <<DOCKER_SOURCES > /etc/apt/sources.list.d/docker.sources
Types: deb
URIs: https://download.docker.com/linux/debian
Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
DOCKER_SOURCES
apt-get update
# Onyx only pulls prebuilt images, so no buildx. No Recommends: they pull in
# docker-ce-rootless-extras (unused) and enlarge the AMI's vulnerability-scan
# surface. apparmor is installed explicitly because Debian's kernel enables
# AppArmor and dockerd needs apparmor_parser to load its docker-default profile.
apt-get -y install --no-install-recommends apparmor docker-ce docker-ce-cli containerd.io docker-compose-plugin
systemctl enable docker

# Onyx runtime files (uploaded by the packer file provisioner)
mkdir -p /opt/onyx/nginx
cp /tmp/onyx-files/docker-compose.yml /opt/onyx/docker-compose.yml
cp /tmp/onyx-files/nginx/app.conf.template /opt/onyx/nginx/app.conf.template
cp /tmp/onyx-files/nginx/run-nginx.sh /opt/onyx/nginx/run-nginx.sh
cp /tmp/onyx-files/seed_bedrock.py /opt/onyx/seed_bedrock.py
cp /tmp/onyx-files/onyx.service /etc/systemd/system/onyx.service
rm -rf /tmp/onyx-files
chmod 644 /opt/onyx/docker-compose.yml /opt/onyx/nginx/app.conf.template /opt/onyx/seed_bedrock.py /etc/systemd/system/onyx.service
chmod 755 /opt/onyx/nginx/run-nginx.sh
sed -i "s/ONYX_VERSION_PLACEHOLDER/$ONYX_VERSION/g; s/CODE_INTERPRETER_VERSION_PLACEHOLDER/$CODE_INTERPRETER_VERSION/g" /opt/onyx/docker-compose.yml
# Match the real placeholder names only; the file's header comment mentions "PLACEHOLDER".
if grep -qE "(ONYX_VERSION|CODE_INTERPRETER_VERSION)_PLACEHOLDER" /opt/onyx/docker-compose.yml; then
    echo "ERROR: unsubstituted placeholder in docker-compose.yml"; exit 1
fi
systemctl daemon-reload

# Pre-pull all images: every compose service has pull_policy: never, so boot uses only what is
# baked here (`docker compose pull` skips never-pull services, and `docker compose config` needs
# the .env that user data writes, so read the image refs from the file and pull each one).
# The model-server image already contains the embedding model, so this is also the model download.
cd /opt/onyx
COMPOSE_IMAGES=$(awk '$1 == "image:" {print $2}' /opt/onyx/docker-compose.yml | sort -u)
if [ "$(wc -w <<<"$COMPOSE_IMAGES")" -ne 5 ]; then
    echo "ERROR: expected 5 distinct images in docker-compose.yml, found: $COMPOSE_IMAGES"; exit 1
fi
for image in $COMPOSE_IMAGES; do
    docker pull "$image"
done
for image in $COMPOSE_IMAGES; do
    docker image inspect "$image" >/dev/null || { echo "ERROR: $image missing after pre-pull"; exit 1; }
done

# Pre-pull the code-interpreter executor image: the API container pulls it on
# first start and only reports healthy once it is present. Run it once here.
# The executor image ref must match the compose service's PYTHON_EXECUTOR_DOCKER_IMAGE exactly,
# otherwise the API ignores the baked image and pulls at first boot.
docker run -d --name ci-prepull --user root \
  -e "PYTHON_EXECUTOR_DOCKER_IMAGE=onyxdotapp/python-executor-sci:$CODE_INTERPRETER_VERSION" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  "onyxdotapp/code-interpreter:$CODE_INTERPRETER_VERSION" bash ./entrypoint.sh code-interpreter-api
ready=false
for i in $(seq 1 60); do
    if docker exec ci-prepull python -c "import json,urllib.request; r = json.load(urllib.request.urlopen('http://localhost:8000/health', timeout=5)); raise SystemExit(0 if r['status'] == 'ok' else 1)" 2>/dev/null; then
        echo "code-interpreter executor image ready"; ready=true; break
    fi
    sleep 5
done
if [ "$ready" != true ]; then
    echo "ERROR: code-interpreter never reported healthy; executor image was not pre-pulled"
    docker logs ci-prepull
    docker rm -f ci-prepull
    exit 1
fi
docker rm -f ci-prepull
docker image ls

# post install steps
curl -fsSO "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_POSTINSTALL"
chmod +x "$SCRIPT_POSTINSTALL"
./"$SCRIPT_POSTINSTALL"
rm $SCRIPT_POSTINSTALL
