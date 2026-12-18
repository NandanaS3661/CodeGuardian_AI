#!/usr/bin/env bash
# Bash equivalent of create-vm.ps1 (macOS/Linux/WSL/Azure Cloud Shell). Requires: az login
# Usage: DNS_LABEL=codeguardian-mon123 ./infra/create-vm.sh [--https]
set -euo pipefail
RG="${RG:-rg-codeguardian}"; LOC="${LOC:-eastus}"; VM="${VM:-cg-vm}"; SIZE="${SIZE:-Standard_D4s_v5}"
DISK="${DISK:-64}"; USER_NAME="${USER_NAME:-azureuser}"; DNS_LABEL="${DNS_LABEL:?set DNS_LABEL (globally unique, lowercase)}"
MY_IP="${MY_IP:-$(curl -fsS https://api.ipify.org)}"
echo "SSH will be allowed only from $MY_IP"
az group create -n "$RG" -l "$LOC" -o none
az network nsg create -g "$RG" -n "$VM-nsg" -l "$LOC" -o none
az network nsg rule create -g "$RG" --nsg-name "$VM-nsg" -n Allow-SSH-From-My-IP --priority 100 \
  --direction Inbound --access Allow --protocol Tcp --source-address-prefixes "$MY_IP/32" --destination-port-ranges 22 -o none
if [[ "${1:-}" == "--https" ]]; then
  az network nsg rule create -g "$RG" --nsg-name "$VM-nsg" -n Allow-HTTPS-Grafana --priority 110 \
    --direction Inbound --access Allow --protocol Tcp --source-address-prefixes Internet --destination-port-ranges 443 -o none
  az network nsg rule create -g "$RG" --nsg-name "$VM-nsg" -n Allow-HTTP-ACME --priority 120 \
    --direction Inbound --access Allow --protocol Tcp --source-address-prefixes Internet --destination-port-ranges 80 -o none
fi
az vm create -g "$RG" -n "$VM" -l "$LOC" --image "Canonical:ubuntu-24_04-lts:server:latest" --size "$SIZE" \
  --os-disk-size-gb "$DISK" --storage-sku Premium_LRS --admin-username "$USER_NAME" --generate-ssh-keys \
  --authentication-type ssh --nsg "$VM-nsg" --public-ip-sku Standard --public-ip-address-dns-name "$DNS_LABEL" -o table
IP=$(az vm show -d -g "$RG" -n "$VM" --query publicIps -o tsv)
echo "Connect: ssh $USER_NAME@$IP"
echo "Tunnel : ssh -N -L 3000:localhost:3000 -L 5601:localhost:5601 -L 9090:localhost:9090 -L 9093:localhost:9093 $USER_NAME@$IP"
