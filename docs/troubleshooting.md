# Troubleshooting

All commands assume you are on the VM:

```bash
cd ~/CodeGuardian-AI                 # your repo root (contains docker-compose.yml)
MON=codeguardian-monitoring
```

Start every investigation with:

```bash
./$MON/scripts/health-check.sh       # containers, restarts, endpoints, Prometheus targets
./$MON/scripts/verify-monitoring.sh  # is real data flowing?
```

---

## Docker Compose startup failures

| Symptom | Diagnose | Fix |
|---|---|---|
| `Set GRAFANA_ADMIN_PASSWORD in codeguardian-monitoring/.env` | `grep GRAFANA_ADMIN_PASSWORD $MON/.env` | `cp $MON/.env.example $MON/.env && nano $MON/.env` |
| `include` not supported / unknown key | `docker compose version` | Need Compose ≥ v2.20: `sudo ./$MON/scripts/install-docker.sh` |
| YAML / merge error | `docker compose config -q` (prints the exact line) | Fix the reported file; re-run `python3 $MON/scripts/discover_services.py --apply` |
| `service "x" conflicts with imported resource` | `grep -n "^  [a-z]" docker-compose.yml` | Your compose already defines a service named like a monitoring one (e.g. `grafana`). Rename yours or remove it from `$MON/docker-compose.yml`. |
| Build fails for an app service | `docker compose build <service> --progress=plain` | Usually missing `cg_monitoring` in build context → see integration-guide step 0 |
| `permission denied ... docker.sock` | `groups` (no `docker`?) | `sudo usermod -aG docker $USER && newgrp docker` |

## Container unhealthy / restarting

```bash
docker compose ps -a
docker compose logs --tail=200 <service>
docker inspect --format '{{json .State.Health}}' $(docker compose ps -q <service>) | python3 -m json.tool
docker inspect -f '{{.RestartCount}} {{.State.OOMKilled}} {{.State.ExitCode}}' $(docker compose ps -q <service>)
```

* `OOMKilled true` → container hit its memory limit or the VM ran out of RAM: `free -h`, larger VM or `mem_limit`.
* Exit code 137 = killed (OOM or `docker stop`); 1 = application error – read the logs.
* Healthcheck failing but app works → `curl` inside the container: `docker compose exec <service> python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:<port>/health').read())"`.

## Port conflicts

```bash
sudo ss -ltnp | grep -E ':(3000|9090|9093|9100|80|443)\b'
```

Change `GRAFANA_PORT`, `PROMETHEUS_PORT`, `ALERTMANAGER_PORT` in `$MON/.env`, or `NODE_EXPORTER_LISTEN_ADDRESS`, then `docker compose up -d`.

## Prometheus targets DOWN

Open **Prometheus → Status → Targets** (http://localhost:9090/targets via tunnel) – the *Error* column tells you why.

```bash
curl -s http://127.0.0.1:9090/api/v1/targets | python3 $MON/scripts/promjson.py targets
docker compose exec prometheus wget -qO- http://<service>:<port>/metrics | head      # test from inside the network
cat $MON/prometheus/targets/app-services.json
```

| Error | Meaning / fix |
|---|---|
| `no such host` | Service name wrong or service not on the Compose `default` network → re-run `discover_services.py --apply`; check `docker compose config` shows `default` under the service's networks |
| `connection refused` | Wrong port in `$MON/config/services.yml`, or the app binds to `127.0.0.1` instead of `0.0.0.0` (uvicorn `--host 0.0.0.0`) |
| `404 Not Found` | `/metrics` not added yet → `setup_monitoring(app)` (integration guide) |
| `context deadline exceeded` | Service overloaded or blocking event loop; raise `scrape_timeout` for the job |
| node-exporter DOWN | see "Node Exporter metrics missing" |

## Grafana cannot connect to Prometheus

```bash
docker compose exec grafana wget -qO- http://prometheus:9090/-/ready
docker compose logs --tail=100 grafana | grep -i -E 'datasource|error'
```

Grafana → Connections → Data sources → *Prometheus* → **Save & test**. URL must be `http://prometheus:9090`
(provisioned in `$MON/grafana/provisioning/datasources/datasources.yml`).

## Empty Grafana dashboards

1. Time range too short/old → set "Last 1 hour".
2. Check the raw metric in **Explore** (e.g. `up`, `node_load1`, `container_last_seen`, `cg_service_info`).
3. Application panels (`cg_*`) stay empty until the services are instrumented **and** real scans run.
   Stats show `0` / "no scans" honestly instead of invented numbers.
4. Variable dropdown "All" but still empty → refresh the dashboard (variables load on time-range change).
5. Cost panels show "pricing not set" until `config/llm-pricing.json` is created and mounted.

## Node Exporter metrics missing

```bash
docker compose logs --tail=50 node-exporter
ip -4 addr show docker0                       # must show 172.17.0.1
curl -s http://172.17.0.1:9100/metrics | head
docker compose exec prometheus wget -qO- http://host.docker.internal:9100/metrics | head
sudo ufw status                               # if active:
sudo ufw allow from 172.16.0.0/12 to any port 9100 proto tcp
```

If `docker0` has a different IP, set `NODE_EXPORTER_LISTEN_ADDRESS=<that-ip>:9100` in `$MON/.env` and `docker compose up -d node-exporter`.

## cAdvisor metrics missing / containers without names

```bash
docker compose logs --tail=100 cadvisor
docker compose exec prometheus wget -qO- http://cadvisor:8080/metrics | grep -m3 container_last_seen
docker info --format '{{.Driver}} {{.DriverStatus}}'
```

* Docker 29+ uses the **containerd image store**; cAdvisor ≥ 0.53 supports it through `/var/run/containerd/containerd.sock`
  (mounted via `/var/run`). Keep `CADVISOR_VERSION` at 0.55.1 or newer.
* `name=""` everywhere → old cAdvisor or missing `/var/lib/docker` mount.
* On cgroup v1 kernels add `- /sys/fs/cgroup:/sys/fs/cgroup:ro` (Ubuntu 22.04/24.04 use cgroup v2 – not needed).

## Application metrics missing

```bash
docker compose exec <service> env | grep CG_
docker compose exec <service> python -c "import cg_monitoring,sys;print(cg_monitoring.__version__)"
docker compose exec prometheus wget -qO- http://<service>:<port>/metrics | grep -m5 '^cg_'
```

* `ModuleNotFoundError: cg_monitoring` → integration-guide step 0, then `docker compose up -d --build <service>`.
* Metrics exist but no `cg_scans_*` → `track_scan` / callback not on the code path that runs scans.
* Multi-worker server (gunicorn/uvicorn `--workers`) shows jumping values → set `PROMETHEUS_MULTIPROC_DIR` (see `examples/Dockerfile.snippet`).

## Incorrect Docker network configuration

```bash
docker network ls
docker compose config --format json | python3 -c "import json,sys;c=json.load(sys.stdin);[print(k,list((v.get('networks') or {}).keys()),v.get('network_mode','')) for k,v in c['services'].items()]"
```

Every scraped service must list `default`. A service with `network_mode: host` cannot be reached by its
service name. For it, set `scrape: false` in `config/services.yml` and create
`prometheus/targets/app-services-extra.json` by hand (Prometheus reads every `app-services*.json`):

```json
[{"targets": ["host.docker.internal:8000"], "labels": {"service": "my-host-service", "__metrics_path__": "/metrics"}}]
```

## Permission errors

| Message | Fix |
|---|---|
| Grafana: `mkdir /var/lib/grafana/plugins: permission denied` | volume created by root earlier: `docker compose down && docker volume rm <project>_grafana_data` (loses Grafana UI-only changes) |
| Prometheus: `opening storage failed: permission denied` | `docker run --rm -v <project>_prometheus_data:/p alpine chown -R 65534:65534 /p` |
| Alertmanager can't read secrets | `chmod 755 $MON/alertmanager/secrets && chmod 644 $MON/alertmanager/secrets/*` |
| Filebeat: `permission denied` on `/var/lib/docker/containers` or docker.sock | Filebeat runs as `user: root` in the compose file - keep that line |

## Volume persistence problems

```bash
docker volume ls | grep -E 'prometheus|grafana|es_data|alertmanager|filebeat'
docker compose down              # SAFE: keeps volumes
# docker compose down -v         # DANGER: deletes all monitoring history and Grafana data
```

Test persistence: note a value in Grafana, `docker compose restart prometheus grafana`, confirm the history is still there.
Retention: Prometheus `PROMETHEUS_RETENTION_TIME/SIZE` in `.env`; logs `LOG_RETENTION_DAYS` (default 14) in `.env`, applied by the ILM policy created by `es-setup`.

## VM reboot issues

```bash
systemctl is-enabled docker containerd         # both must say "enabled"
sudo systemctl enable --now docker containerd
docker compose ps                               # after reboot: all "running"
sudo journalctl -u docker --since "15 min ago"
```

Containers you stopped with `docker compose stop` are **not** restarted at boot (`unless-stopped`).
Run `docker compose up -d`, or install the boot unit: `sudo ./$MON/scripts/setup-vm.sh --install-systemd`.

## Firewall and NSG issues

From your **laptop**:

```powershell
az network nsg rule list -g rg-codeguardian --nsg-name cg-vm-nsg -o table
Test-NetConnection <vm-ip> -Port 22
curl.exe https://api.ipify.org          # your current IP – home IPs change!
```

* SSH timeout → your IP changed: update rule `Allow-SSH-From-My-IP`:
  `az network nsg rule update -g rg-codeguardian --nsg-name cg-vm-nsg -n Allow-SSH-From-My-IP --source-address-prefixes <new-ip>/32`
* Tunnel says `channel 2: open failed` → the service on the VM is not listening: `curl -I http://127.0.0.1:3000` on the VM.
* HTTPS (Caddy) certificate errors → `docker compose logs caddy`; Let's Encrypt needs ports 80 and 443 open to the Internet and `GRAFANA_DOMAIN` = the VM's DNS name.
* Never open 9090/9093/9100/8080 in the NSG.

## ELK stack

```bash
cd ~/CodeGuardian-AI
docker compose ps elasticsearch logstash kibana filebeat es-setup kibana-setup
docker compose logs --tail=80 es-setup kibana-setup
P=$(grep ^ELASTIC_PASSWORD= codeguardian-monitoring/.env | cut -d= -f2)
docker compose exec elasticsearch curl -s -u elastic:$P localhost:9200/_cluster/health?pretty
docker compose exec elasticsearch curl -s -u elastic:$P "localhost:9200/_cat/indices/codeguardian-logs-*?v"
docker compose exec elasticsearch curl -s -u elastic:$P "localhost:9200/codeguardian-logs-*/_count"
```

| Symptom | Cause / fix |
|---|---|
| Elasticsearch exits, log says `max virtual memory areas vm.max_map_count [65530] is too low` | `sudo sysctl -w vm.max_map_count=262144` and make it permanent: `sudo ./codeguardian-monitoring/scripts/setup-vm.sh` |
| Elasticsearch `exited (137)` / OOMKilled | VM short of RAM → raise VM size, or lower `ES_HEAP=768m` and `ES_MEM_LIMIT=1536m` in `.env` |
| `es-setup` failed: `must be at least 12 characters` | run `./codeguardian-monitoring/scripts/generate-secrets.sh`, then `docker compose up -d` |
| `es-setup` failed: HTTP 401 | `ELASTIC_PASSWORD` changed after first start. The password is stored in the `es_data` volume at first boot. Put the original back, or reset: `docker compose exec elasticsearch bin/elasticsearch-reset-password -u elastic -i` |
| Kibana says "Kibana server is not ready yet" | wait 1-2 min after Elasticsearch is healthy; `docker compose logs --tail=50 kibana` - auth errors mean `es-setup` did not run → `docker compose up -d es-setup` |
| Kibana login fails | user is **elastic**, password = `ELASTIC_PASSWORD` in `codeguardian-monitoring/.env` |
| Kibana dashboard missing | `docker compose logs kibana-setup`; re-run: `docker compose up -d kibana-setup`; or import manually: Kibana → Stack Management → Saved objects → Import → `codeguardian-monitoring/elk/kibana/saved-objects.ndjson` |
| `_count` is 0 / no logs | `docker compose logs --tail=50 filebeat logstash`. Filebeat needs `/var/lib/docker/containers` mounted and `user: root`; Logstash errors `401` mean the `logstash_internal` user is missing → `docker compose up -d es-setup && docker compose restart logstash` |
| Cluster YELLOW | normal for a few seconds after start; if it stays: `docker compose exec elasticsearch curl -s -u elastic:$P localhost:9200/_cluster/allocation/explain?pretty` (indices must have 0 replicas – see `elk/setup/index-template.json`) |
| Disk filling up | lower `LOG_RETENTION_DAYS` in `.env`, then `docker compose up -d es-setup` (updates the ILM policy) |
| Grafana log panels empty but Kibana works | Grafana data source *Elasticsearch* → Save & test; it uses the `grafana_reader` user (`GRAFANA_ES_PASSWORD`) |

## Grafana login

Grafana applies `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` **only when it starts for the first time** with an empty
`grafana_data` volume. If Grafana has run before, changing `.env` does **not** change the existing admin password.

```bash
# set the password of the existing admin account (Ubuntu or PowerShell, from the repo root)
docker compose exec grafana grafana cli admin reset-admin-password 'Grafana_password'
```

Or start Grafana from scratch (loses only UI-made changes; provisioned dashboards come back):
`docker compose stop grafana && docker compose rm -f grafana && docker volume rm <project>_grafana_data && docker compose up -d grafana`
(`docker volume ls | grep grafana` shows the exact volume name).

`Grafana_password` is the **local development** credential. On Azure use `./scripts/generate-secrets.sh` (random) and
reset the password as above if Grafana already ran.

## Tracing

See [tracing-guide.md](tracing-guide.md#troubleshooting). Quick checks:

```bash
docker compose logs otel-python-init | tail -5
docker compose exec orchestrator env | grep -E 'PYTHONPATH|OTEL_SERVICE_NAME'
docker compose logs orchestrator 2>&1 | grep cg-tracing
docker compose exec grafana wget -qO- "http://tempo:3200/api/search?limit=3"
```

## Docker Desktop (Windows) specifics

| Symptom | Fix |
|---|---|
| `node-exporter` target DOWN | Docker Desktop's host networking differs from Linux; VM metrics are verified on Azure. `.env`: `NODE_EXPORTER_LISTEN_ADDRESS=0.0.0.0:9100` (set by `setup-env.ps1`) |
| Elasticsearch / Kibana restart with exit 137 | Docker Desktop → Settings → Resources → Memory ≥ 8 GB |
| `python` not found in scripts | install Python 3 with *Add to PATH*, reopen VS Code |
| `running scripts is disabled` | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |

## Metricbeat (monitoring data in Kibana)

```bash
docker compose ps -a metricbeat metricbeat-setup metricbeat-dashboards
docker compose logs --tail=50 metricbeat-setup metricbeat-dashboards metricbeat
P=$(grep ^ELASTIC_PASSWORD= codeguardian-monitoring/.env | cut -d= -f2)
docker compose exec elasticsearch curl -s -u elastic:$P "localhost:9200/metricbeat-*/_count"
```

| Symptom | Fix |
|---|---|
| `metricbeat` keeps restarting, log shows `connection refused 127.0.0.1:9200` | Elasticsearch not up yet or `ES_PORT` changed - it reconnects automatically; check `docker compose ps elasticsearch` |
| `401` / `security_exception` | `metricbeat_internal` user missing → `docker compose up -d es-setup` then `docker compose restart metricbeat` |
| `metricbeat-dashboards` failed | Kibana was not ready - run it again: `docker compose up -d metricbeat-dashboards` |
| Host network panel empty on Docker Desktop | expected: Docker Desktop's VM network differs; verified on the Azure Ubuntu VM |
| Disk filling | lower `METRICS_RETENTION_DAYS` in `.env`, then `docker compose up -d es-setup` |
