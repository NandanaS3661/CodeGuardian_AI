# Deployment guide (Azure Ubuntu VM)

The **ordered, copy-paste steps** are in the [README, "Azure Ubuntu VM"](../README.md#5-deploy-on-an-azure-ubuntu-vm). Local Windows: [windows-local-guide.md](windows-local-guide.md).
This guide explains what each step does and covers upgrades, backups and the reboot test in more depth.

## What happens on `docker compose up -d --build`

1. Compose loads `docker-compose.yml` (your app) **and** `docker-compose.override.yml` automatically.
2. The override `include:`s `codeguardian-monitoring/docker-compose.yml` with `codeguardian-monitoring/.env`, so the monitoring
   services join the same project and the same `default` network.
3. The override also adds, to each of your services:
   * `restart: unless-stopped` – only if the service had no restart policy (an existing `always` is kept),
   * json-file log rotation (10 MB × 5) – only if the service had no logging config,
   * membership of the private, Internet-less `monitoring` network – **in addition to** its own `internal` / `public` /
     `egress` networks (which are not changed),
   * for Python services with `tracing: true`: the OpenTelemetry bootstrap (`/otel-boot` prepended to the image's
     existing `PYTHONPATH`, read-only `otel_python` volume, `OTEL_*` settings). See [tracing-guide.md](tracing-guide.md).
4. Images are built, containers started. Prometheus picks up targets from `prometheus/targets/*.json`; Grafana provisions
   data sources and dashboards from files; `es-setup` creates the Elasticsearch users,
   retention policy and index template; Filebeat starts shipping every container's logs through Logstash into
   Elasticsearch; `kibana-setup` imports the Kibana dashboard.

Inspect the exact merged result at any time: `cd ~/CodeGuardian-AI && docker compose config | less`.

## Ports and processes after deployment

```bash
sudo ss -ltnp | grep -E 'docker-proxy|node_exporter'
```

Expected: `127.0.0.1:3000`, `127.0.0.1:5601`, `127.0.0.1:9090`, `127.0.0.1:9093` (docker-proxy) and `172.17.0.1:9100` (node_exporter).
Plus whatever ports **your application** already published (review those separately).

## Reboot & SSH-disconnect persistence

| Mechanism | Where |
|---|---|
| Docker daemon starts at boot | `systemctl enable docker containerd` (install-docker.sh) |
| Every container restarts automatically | `restart: unless-stopped` (monitoring compose + override) |
| Whole project brought up at boot even after a manual `stop` | optional `codeguardian-stack.service` (`setup-vm.sh --install-systemd`) |
| Data survives restarts | named volumes `prometheus_data`, `grafana_data`, `es_data`, `alertmanager_data`, `filebeat_data` |
| Survives SSH logout | containers are children of `dockerd`, not of your shell |

Test:

```bash
docker compose ps --format '{{.Service}} {{.Status}}' > /tmp/before.txt
sudo reboot
# reconnect after ~60 s
cd ~/CodeGuardian-AI && docker compose ps --format '{{.Service}} {{.Status}}'
systemctl status codeguardian-stack --no-pager      # if installed
./codeguardian-monitoring/scripts/health-check.sh
```

In Grafana, the time series show a short gap at the reboot and continue afterwards. Earlier history is still there.

## Upgrading

```bash
cd ~/CodeGuardian-AI && git pull
./codeguardian-monitoring/scripts/deploy.sh            # validates, rebuilds changed images, recreates changed containers
```

Monitoring component versions are pinned in `codeguardian-monitoring/.env`. To upgrade one, change its version, then
`docker compose pull <service> && docker compose up -d <service>`. Read that project's release notes first.

## Backups

```bash
# Grafana (users, UI-made dashboards, preferences)
docker run --rm -v codeguardian-ai_grafana_data:/data -v "$PWD":/backup alpine tar czf /backup/grafana-$(date +%F).tgz -C /data .
# Prometheus history (stop it briefly for a consistent copy)
docker compose stop prometheus
docker run --rm -v codeguardian-ai_prometheus_data:/data -v "$PWD":/backup alpine tar czf /backup/prometheus-$(date +%F).tgz -C /data .
docker compose start prometheus
```

Volume names are prefixed with your Compose project name (the repo folder name, lower-cased). List them with
`docker volume ls`. Provisioned dashboards and all configs are already in Git and need no backup.

## Resource limits (optional)

If one container could starve the others, add limits **to your app services** in `docker-compose.override.yml` after `--apply`
(re-running `--apply` regenerates the file, so keep custom edits in a separate `docker-compose.limits.yml` and start with
`docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.limits.yml up -d`):

```yaml
services:
  scanner-agent:
    mem_limit: 2g
    cpus: 2.0
```

The **ContainerHighMemoryOfLimit** alert and the *Memory % of limit* panel then become active for those containers.

## What was / was not verified before delivery

See [validation-report.md](validation-report.md). That report lists what was tested in the build environment and what must be confirmed on your VM.
The second group includes the Azure deployment, live targets UP, the reboot test and real-scan metrics.
