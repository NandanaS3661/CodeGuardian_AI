<#
.SYNOPSIS
  Create the Azure Ubuntu VM for CodeGuardian AI + monitoring, with a least-privilege NSG.
  Run from Windows PowerShell on YOUR computer after installing Azure CLI and running `az login`.

.EXAMPLE
  .\infra\create-vm.ps1 -ResourceGroup rg-codeguardian -Location eastus -VmName cg-vm -DnsLabel codeguardian-mon123
  .\infra\create-vm.ps1 ... -EnableHttps   # also opens 80/443 for Caddy + Let's Encrypt (see azure-network-security.md)

.NOTES
  No passwords or keys are written into this repository. SSH keys are generated in $HOME\.ssh by Azure CLI.
#>
param(
  [string]$ResourceGroup = "rg-codeguardian",
  [string]$Location      = "eastus",
  [string]$VmName        = "cg-vm",
  [string]$VmSize        = "Standard_D4s_v5",   # 4 vCPU / 16 GiB. Budget option: Standard_B4ms
  [int]   $OsDiskGb      = 64,
  [string]$AdminUser     = "azureuser",
  [Parameter(Mandatory = $true)][string]$DnsLabel,
  [string]$MyIp          = "",
  [switch]$EnableHttps,
  [switch]$HttpsOnlyFromMyIp
)
$ErrorActionPreference = "Stop"

if (-not $MyIp) { $MyIp = (Invoke-RestMethod -Uri "https://api.ipify.org").Trim() }
Write-Host "Your public IP (SSH will be allowed ONLY from it): $MyIp" -ForegroundColor Cyan

az group create --name $ResourceGroup --location $Location --output none

# --- Network Security Group: deny everything inbound except what we add.
$Nsg = "$VmName-nsg"
az network nsg create --resource-group $ResourceGroup --name $Nsg --location $Location --output none
az network nsg rule create --resource-group $ResourceGroup --nsg-name $Nsg --name Allow-SSH-From-My-IP `
  --priority 100 --direction Inbound --access Allow --protocol Tcp `
  --source-address-prefixes "$MyIp/32" --destination-port-ranges 22 --output none

if ($EnableHttps) {
  $src = if ($HttpsOnlyFromMyIp) { "$MyIp/32" } else { "Internet" }
  az network nsg rule create --resource-group $ResourceGroup --nsg-name $Nsg --name Allow-HTTPS-Grafana `
    --priority 110 --direction Inbound --access Allow --protocol Tcp `
    --source-address-prefixes $src --destination-port-ranges 443 --output none
  if (-not $HttpsOnlyFromMyIp) {
    # Port 80 only for the Let's Encrypt HTTP-01 challenge; Caddy redirects everything else to HTTPS.
    az network nsg rule create --resource-group $ResourceGroup --nsg-name $Nsg --name Allow-HTTP-ACME `
      --priority 120 --direction Inbound --access Allow --protocol Tcp `
      --source-address-prefixes Internet --destination-port-ranges 80 --output none
  }
}

# --- VM: Ubuntu 24.04 LTS, SSH key auth only, Premium SSD.
az vm create `
  --resource-group $ResourceGroup --name $VmName --location $Location `
  --image "Canonical:ubuntu-24_04-lts:server:latest" `
  --size $VmSize --os-disk-size-gb $OsDiskGb --storage-sku Premium_LRS `
  --admin-username $AdminUser --generate-ssh-keys --authentication-type ssh `
  --nsg $Nsg --public-ip-sku Standard --public-ip-address-dns-name $DnsLabel `
  --output table

$fqdn = az network public-ip show --resource-group $ResourceGroup --name "${VmName}PublicIP" --query dnsSettings.fqdn -o tsv
$ip   = az vm show -d --resource-group $ResourceGroup --name $VmName --query publicIps -o tsv
Write-Host ""
Write-Host "VM ready:  $ip   ($fqdn)" -ForegroundColor Green
Write-Host "Connect:   ssh $AdminUser@$ip"
Write-Host "Tunnel:    ssh -N -L 3000:localhost:3000 -L 5601:localhost:5601 -L 9090:localhost:9090 -L 9093:localhost:9093 $AdminUser@$ip"
