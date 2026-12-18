#!/usr/bin/env bash
# One-time preparation of a fresh Azure Ubuntu VM for CodeGuardian AI + monitoring.
# Usage: sudo ./scripts/setup-vm.sh [--install-systemd]
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo $0 $*"; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
MON_DIR="$(cd "$HERE/.." && pwd)"; REPO_DIR="$(cd "$MON_DIR/.." && pwd)"

echo "==> Base packages (git, python3-yaml for the discovery script, jq, curl)"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get install -y git curl jq python3 python3-yaml unattended-upgrades
dpkg-reconfigure -f noninteractive unattended-upgrades || true

echo "==> Docker"
"$HERE/install-docker.sh"

echo "==> Docker daemon defaults (log rotation for containers without their own logging config)"
mkdir -p /etc/docker
if [[ ! -s /etc/docker/daemon.json ]]; then
  cat > /etc/docker/daemon.json <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "5" }
}
JSON
  systemctl restart docker
else
  echo "   /etc/docker/daemon.json exists - left unchanged."
fi

echo "==> Kernel setting required by Elasticsearch (vm.max_map_count=262144), persistent across reboots"
echo 'vm.max_map_count=262144' > /etc/sysctl.d/99-elasticsearch.conf
sysctl -w vm.max_map_count=262144

echo "==> Swap (2 GiB) if none - protects small VMs from OOM during image builds"
if [[ -z "$(swapon --show)" ]]; then
  if [[ -d /mnt && $(df --output=avail -BG /mnt | tail -1 | tr -dc 0-9) -gt 4 ]]; then SWAP=/mnt/swapfile; else SWAP=/swapfile; fi
  fallocate -l 2G "$SWAP" && chmod 600 "$SWAP" && mkswap "$SWAP" && swapon "$SWAP"
  grep -q "$SWAP" /etc/fstab || echo "$SWAP none swap sw 0 0" >> /etc/fstab
fi

if [[ "${1:-}" == "--install-systemd" ]]; then
  echo "==> systemd unit codeguardian-stack.service"
  U="${SUDO_USER:-root}"
  sed -e "s#__REPO_DIR__#$REPO_DIR#" -e "s#__USER__#$U#" "$MON_DIR/systemd/codeguardian-stack.service" \
    > /etc/systemd/system/codeguardian-stack.service
  systemctl daemon-reload
  systemctl enable codeguardian-stack.service
  echo "   Enabled. The stack will be brought up at every boot."
fi

echo
echo "VM ready. Next: log out and back in (docker group), then:"
echo "   cd $MON_DIR && ./scripts/generate-secrets.sh && ./scripts/deploy.sh"
