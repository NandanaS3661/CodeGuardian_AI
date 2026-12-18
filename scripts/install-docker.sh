#!/usr/bin/env bash
# Install Docker Engine + Docker Compose plugin from Docker's official apt repository (Ubuntu 22.04/24.04).
# Usage: sudo ./scripts/install-docker.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo: sudo $0"; exit 1; }
. /etc/os-release
[[ "$ID" == "ubuntu" ]] || { echo "This script supports Ubuntu only (found $ID)."; exit 1; }

if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
  echo "Docker already installed: $(docker --version) / $(docker compose version)"
else
  apt-get update -y
  apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

# Start Docker now AND at every boot (this is what brings containers back after a VM reboot).
systemctl enable --now docker.service containerd.service

TARGET_USER="${SUDO_USER:-$(logname 2>/dev/null || echo "")}"
if [[ -n "$TARGET_USER" && "$TARGET_USER" != "root" ]]; then
  usermod -aG docker "$TARGET_USER"
  echo "Added $TARGET_USER to the 'docker' group. Log out and back in (or run: newgrp docker) before using docker without sudo."
fi
docker --version
docker compose version
echo "Docker is installed and enabled at boot."
