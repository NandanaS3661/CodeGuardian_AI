# Slack alerts – step by step

Goal: when **a container goes down** or **CPU goes above 80 %** (and for every other alert), a message appears in a Slack channel.
You get a red **FIRING** message when the problem starts and a green **RESOLVED** message when it ends.

```
Prometheus (evaluates rules every 15 s) ──▶ Alertmanager (groups, de-duplicates) ──▶ Slack Incoming Webhook ──▶ #codeguardian-alerts
```

## 1. Create a Slack workspace and channel (5 minutes, free)

1. Go to **https://slack.com/get-started** → *Create a new workspace* → sign in with your e-mail → name it, e.g. `CodeGuardian AI`.
   (Already in a workspace you are allowed to add apps to? Use that one.)
2. In Slack: **+ Add channels → Create a new channel** → name `codeguardian-alerts` → *Create*. Add your trainer/team if needed.

## 2. Create an Incoming Webhook for that channel

1. Open **https://api.slack.com/apps** → **Create New App** → **From scratch**.
2. App name `CodeGuardian Alerts`, workspace = the one from step 1 → **Create App**.
3. Left menu **Incoming Webhooks** → switch **Activate Incoming Webhooks** to **On**.
4. Bottom of the page → **Add New Webhook to Workspace** → choose **#codeguardian-alerts** → **Allow**.
5. Copy the **Webhook URL** (looks like `https://hooks.slack.com/services/T…/B…/…`).

> The webhook URL is a secret: anyone with it can post to your channel. Don't put it in Git, screenshots or chat.

## 3. Put the webhook into the monitoring configuration (on the VM)

```bash
cd ~/CodeGuardian-AI/codeguardian-monitoring
nano .env
```

Set these two lines (remove the `#` in front of `SLACK_WEBHOOK_URL`) and paste your URL:

```bash
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/XXXXXXXX/XXXXXXXX/XXXXXXXXXXXXXXXX
SLACK_CHANNEL=codeguardian-alerts
```

Save (Ctrl+O, Enter, Ctrl+X), then apply:

```bash
python3 scripts/configure_alerting.py
./scripts/restart.sh alertmanager
```

Windows (local, PowerShell, from the repo root):

```powershell
notepad .\codeguardian-monitoring\.env          # add the two lines above
python .\codeguardian-monitoring\scripts\configure_alerting.py
docker compose restart alertmanager
.\codeguardian-monitoring\scripts\windows\demo-alerts.ps1 slack-test
```

`configure_alerting.py` writes the URL to `alertmanager/secrets/slack_webhook_url` (git-ignored) and points
`alertmanager.yml` at that file, so the URL never appears in the configuration. (`./scripts/deploy.sh` also runs it automatically.)

## 4. Test it

```bash
./scripts/demo-alerts.sh slack-test
```

Within ~15 seconds a message **":rotating_light: FIRING [1] CodeGuardianSlackTest (critical)"** appears in #codeguardian-alerts,
and about 3 minutes later the RESOLVED message.

## 5. Demonstrate the two required alerts (real conditions, nothing simulated)

### Container goes down

```bash
./scripts/demo-alerts.sh container               # starts a throw-away container, then stops it
# or stop one of YOUR services:
./scripts/demo-alerts.sh container scanner-agent  # use a real service name from: docker compose ps --services
```

Expected in Slack after about 2 minutes: **ContainerDown (critical)** – "Container … is DOWN".
If the stopped service is instrumented you also get **CodeGuardianServiceDown**.
Bring it back with `cd ~/CodeGuardian-AI && docker compose start <service>`, and Slack shows **RESOLVED**.

### CPU above 80 %

```bash
./scripts/demo-alerts.sh cpu 6     # loads every core for 6 minutes
```

Watch the CPU gauge on the Grafana home page climb to ~100 %. After about 4 minutes (rule needs 3 minutes above 80 %)
Slack shows **HostHighCpuUtilisation (critical)** – "VM CPU above threshold (…%)", and usually **ContainerHighCpu** for the load container.
When the load stops, both resolve.

Clean up: `./scripts/demo-alerts.sh cleanup`.

## Which alerts go to Slack?

**All of them** (see [alerts-guide.md](alerts-guide.md)). Critical alerts are sent after 10 seconds of grouping,
warnings after 30 seconds; a still-firing alert is repeated every hour (critical) or 4 hours (warning).

| Requirement | Alert | Fires when | Severity |
|---|---|---|---|
| Container goes down | `ContainerDown` | a container stopped reporting for > 60 s (30 s confirmation) | critical |
| Service goes down | `CodeGuardianServiceDown` | an instrumented service's `/metrics` unreachable for 1 min | critical |
| CPU ≥ 80 % (VM) | `HostHighCpuUtilisation` | VM CPU > 80 % for 3 min | critical |
| CPU ≥ 80 % (one container) | `ContainerHighCpu` | a container uses > 80 % of one core for 3 min | warning |
| Container unhealthy | `CodeGuardianHealthCheckFailing` | `/health` not 2xx for 2 min | critical |
| Container crash-looping | `ContainerRestartingTooOften` | > 3 restarts in 15 min | warning |
| High memory | `HostHighMemoryUtilisation` / `ContainerHighMemory*` | VM > 85 % / container > 90 % of limit | warning |
| High 5xx rate | `HighApplicationErrorRate` | > 5 % of requests for 5 min | warning |
| Agent failures | `AgentTaskFailures` / `HighAgentFailureRate` | > 5 failed tasks / > 20 % failing | warning / critical |
| Agent too slow | `AgentExecutionTooSlow` | p95 task duration > 300 s | warning |
| Monitoring pipeline | `MonitoringComponentDown`, `ElasticsearchClusterRed`, `LogPipelineComponentDown` | Prometheus target, ES, Kibana/Logstash/Filebeat, Tempo down | critical / warning |

Each message contains: alert name, severity, container/service/agent/host, description, start (and resolve) time,
**what to do**, and links to the Prometheus rule and Grafana (they open through your SSH tunnel / localhost).

> **Verification status:** the Slack configuration (templates, routing, secret file) is generated and validated by the
> tests, but delivery to a real workspace can only be confirmed with **your** webhook: run `slack-test` above.
> Prometheus itself cannot alert when Prometheus is down - `health-check.sh` / `status.ps1` cover that case.

Change the numbers in `prometheus/rules/thresholds.yml` (e.g. `cg:threshold:cpu_high_percent` → `vector(80)`),
then `curl -X POST http://127.0.0.1:9090/-/reload`.

## Troubleshooting

| Problem | Check |
|---|---|
| Nothing arrives in Slack | `docker compose logs --tail=50 alertmanager` (look for `slack` / `notify` errors) |
| `invalid_token` / `no_service` | webhook revoked or mistyped → create a new one (step 2) and repeat step 3 |
| `channel_not_found` | webhook belongs to another channel; webhooks always post to the channel chosen in step 2.4 |
| Alert visible at http://localhost:9093 but not sent | `cat alertmanager/alertmanager.yml` must contain `slack_configs`; re-run step 3 |
| Alert not even in Prometheus | http://localhost:9090/alerts → is the rule *pending*? (`for:` time not reached yet) |
| VM has no outbound Internet to Slack | NSG outbound rules are open by default; test: `curl -sI https://hooks.slack.com` |
