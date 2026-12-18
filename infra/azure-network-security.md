# Azure network security (least privilege)

## Default: nothing public except SSH from your IP

| Priority | Name | Source | Port | Purpose |
|---|---|---|---|---|
| 100 | Allow-SSH-From-My-IP | `<your-ip>/32` | 22/TCP | administration + SSH tunnel to Grafana |
| 65500 | DenyAllInBound (Azure default) | any | any | everything else blocked |

Inside the VM, every monitoring port is bound to **127.0.0.1** (Grafana 3000, Prometheus 9090,
Alertmanager 9093, Kibana 5601) or to the internal Docker bridge (Node Exporter 172.17.0.1:9100). cAdvisor,
Elasticsearch, Logstash, Filebeat and Blackbox publish **no** ports at all. So even if an NSG rule were opened by mistake, those
services are not reachable from the Internet.

### Access Grafana securely – SSH tunnel (recommended)

On your laptop (PowerShell, macOS or Linux – same command):

```powershell
ssh -N -L 3000:localhost:3000 -L 5601:localhost:5601 -L 9090:localhost:9090 -L 9093:localhost:9093 azureuser@<public-ip>
```

Leave that window open, then browse to:

* Grafana http://localhost:3000 (monitoring)
* Kibana http://localhost:5601 (log observability, user `elastic`)
* Prometheus http://localhost:9090
* Alertmanager http://localhost:9093

Traffic is encrypted by SSH and only works from the IP allowed in the NSG.

Your home IP changes from time to time. Update the rule then:

```powershell
$ip = (Invoke-RestMethod https://api.ipify.org).Trim()
az network nsg rule update -g rg-codeguardian --nsg-name cg-vm-nsg -n Allow-SSH-From-My-IP --source-address-prefixes "$ip/32"
```

## Optional: Grafana over HTTPS (to share with trainers/evaluators)

Grafana alone is exposed through **Caddy** (automatic TLS). Prometheus, Alertmanager and the exporters stay private.

### B1 – Public HTTPS with a real Let's Encrypt certificate

Let's Encrypt must reach the VM on ports 80 and 443 from the Internet, so these rules are open to *Internet*;
Grafana's login (strong password, sign-up disabled, anonymous access disabled) protects the UI.

```powershell
az network nsg rule create -g rg-codeguardian --nsg-name cg-vm-nsg -n Allow-HTTPS-Grafana --priority 110 --direction Inbound --access Allow --protocol Tcp --source-address-prefixes Internet --destination-port-ranges 443
az network nsg rule create -g rg-codeguardian --nsg-name cg-vm-nsg -n Allow-HTTP-ACME --priority 120 --direction Inbound --access Allow --protocol Tcp --source-address-prefixes Internet --destination-port-ranges 80
```

On the VM, in `codeguardian-monitoring/.env`:

```bash
COMPOSE_PROFILES=https
GRAFANA_DOMAIN=codeguardian-mon-xyz.eastus.cloudapp.azure.com
GRAFANA_ROOT_URL=https://codeguardian-mon-xyz.eastus.cloudapp.azure.com
GRAFANA_COOKIE_SECURE=true
CADDY_TLS=you@example.com
```

```bash
cd ~/CodeGuardian-AI && docker compose up -d
docker compose logs -f caddy        # wait for "certificate obtained successfully"
```

Open `https://codeguardian-mon-xyz.eastus.cloudapp.azure.com`.

> `COMPOSE_PROFILES` is read from the **repo-root** environment, not from the included file's `.env`.
> Either `export COMPOSE_PROFILES=https` before `docker compose up -d`, or put `COMPOSE_PROFILES=https`
> into the repo-root `.env` file too (the app's `.env`, if it exists).

### B2 – HTTPS restricted to your IP (self-signed certificate)

Open only 443 and only for your IP (`-HttpsOnlyFromMyIp` in `create-vm.ps1`), and set `CADDY_TLS=internal`.
The browser shows a certificate warning (self-signed) – acceptable for a private demo.

### Hardening checklist

- [ ] `GRAFANA_ADMIN_PASSWORD` ≥ 16 random characters (`openssl rand -base64 24`)
- [ ] Create named Grafana users (Administration → Users) with **Viewer** role for evaluators; don't share admin
- [ ] Never add NSG rules for 9090, 9093, 9100, 8080, 9200, 5044, 9600, 5601
- [ ] `sudo unattended-upgrades` enabled (done by `setup-vm.sh`)
- [ ] Optionally use **Azure Bastion** or **Just-in-time VM access** (Defender for Cloud) instead of a permanent SSH rule
- [ ] Your application's own public ports (if any) are reviewed separately – this package does not open them

### If you enable UFW on the VM

```bash
sudo ufw allow from <your-ip> to any port 22 proto tcp
sudo ufw allow from 172.16.0.0/12 to any port 9100 proto tcp    # Prometheus container -> node-exporter
sudo ufw allow 80,443/tcp                                       # only with the HTTPS option
sudo ufw enable
```

(Docker-published ports bypass UFW; that is why all monitoring ports are bound to 127.0.0.1.)
