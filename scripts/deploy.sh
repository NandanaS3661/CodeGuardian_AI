#!/usr/bin/env bash
# Build and start CodeGuardian AI + the monitoring stack, after validating every config.
# Usage: ./scripts/deploy.sh [--skip-validate] [--no-build]
source "$(dirname "$0")/lib.sh"
SKIP_VALIDATE=0; BUILD="--build"
for a in "$@"; do case "$a" in --skip-validate) SKIP_VALIDATE=1;; --no-build) BUILD="";; esac; done

step "Pre-flight checks"
command -v docker >/dev/null || die "Docker is not installed. Run: sudo ./scripts/setup-vm.sh"
docker info >/dev/null 2>&1 || die "Cannot talk to Docker. Are you in the docker group? Try: newgrp docker"
docker compose version >/dev/null || die "Docker Compose plugin missing. Run: sudo ./scripts/install-docker.sh"
[[ -f "$MON_DIR/.env" ]] || die "Missing $MON_DIR/.env  ->  ./scripts/generate-secrets.sh"
for k in GRAFANA_ADMIN_PASSWORD ELASTIC_PASSWORD KIBANA_SYSTEM_PASSWORD LOGSTASH_INTERNAL_PASSWORD GRAFANA_ES_PASSWORD ES_EXPORTER_PASSWORD KIBANA_ENCRYPTION_KEY METRICBEAT_INTERNAL_PASSWORD; do
  v="$(env_get "$k" "")"
  [[ -n "$v" && "$v" != CHANGE_ME* && ${#v} -ge 12 ]] || die "$k is not set in $MON_DIR/.env  ->  run ./scripts/generate-secrets.sh"
done
[[ "$(env_get GRAFANA_ADMIN_PASSWORD "")" == "Grafana_password" ]] && \
  warn "GRAFANA_ADMIN_PASSWORD is the LOCAL development value. On an Internet-facing VM change it: ./scripts/generate-secrets.sh (after clearing the line)"
ok "Docker $(docker --version | awk '{print $3}' | tr -d ,) / Compose $(docker compose version --short)"
if [[ ! -f "$MON_DIR/config/llm-pricing.json" ]]; then
  warn "config/llm-pricing.json not found - LLM tokens will be tracked but cost will not be estimated."
fi

step "Discovering your CodeGuardian services"
if [[ ! -f "$MON_DIR/config/services.yml" ]]; then
  python3 "$MON_DIR/scripts/discover_services.py"
  warn "Review $MON_DIR/config/services.yml (ports, scrape/tracing true/false). Continuing with the detected values."
fi
# Write the override first so Compose loads codeguardian-monitoring/.env (an old override would hide it).
python3 "$MON_DIR/scripts/discover_services.py" --apply
if [[ -n "$BUILD" ]]; then
  step "Building application images (needed so tracing can keep each image's PYTHONPATH)"
  compose build
fi
python3 "$MON_DIR/scripts/discover_services.py" --apply
python3 "$MON_DIR/scripts/build_llm_pricing_rules.py"

if grep -qE '^(ALERT_[A-Z_]+|SLACK_WEBHOOK_URL)=.+' "$MON_DIR/.env"; then
  step "Configuring alert notifications from .env (Slack / email / Teams / webhook)"
  python3 "$MON_DIR/scripts/configure_alerting.py"
else
  warn "No SLACK_WEBHOOK_URL / ALERT_* settings in .env - alerts are visible in Grafana/Alertmanager but not sent to Slack (see docs/slack-alerts.md)"
fi

if [[ $SKIP_VALIDATE -eq 0 ]]; then
  step "Validating configuration"
  compose config -q && ok "docker compose config is valid"
  PROM_IMG="prom/prometheus:$(env_get PROMETHEUS_VERSION v3.16.0)"
  AM_IMG="prom/alertmanager:$(env_get ALERTMANAGER_VERSION v0.35.0)"
  docker run --rm -v "$MON_DIR/prometheus:/etc/prometheus:ro" --entrypoint promtool "$PROM_IMG" \
    check config /etc/prometheus/prometheus.yml && ok "promtool check config"
  docker run --rm -v "$MON_DIR/prometheus:/etc/prometheus:ro" -w /etc/prometheus/tests --entrypoint promtool "$PROM_IMG" \
    test rules alerts-test.yml && ok "promtool alert unit tests" || warn "promtool alert unit tests failed (see above) - continuing"
  docker run --rm -v "$MON_DIR/alertmanager:/etc/alertmanager:ro" --entrypoint amtool "$AM_IMG" \
    check-config /etc/alertmanager/alertmanager.yml && ok "amtool check-config"
fi

step "Building and starting all containers (app + monitoring)"
compose up -d $BUILD --remove-orphans

step "Waiting for the monitoring stack to become ready"
for i in $(seq 1 40); do
  if curl -fsS --max-time 3 "$(prom_url)/-/ready" >/dev/null 2>&1 && \
     curl -fsS --max-time 3 "http://127.0.0.1:$(env_get GRAFANA_PORT 3000)/api/health" >/dev/null 2>&1; then
    ok "Prometheus and Grafana are up"; break
  fi
  sleep 5; [[ $i -eq 40 ]] && warn "Timed out waiting - check: ./scripts/health-check.sh"
done

step "Waiting for the ELK stack (Elasticsearch, Logstash, Kibana; first start takes 2-4 minutes)"
for i in $(seq 1 60); do
  if curl -fsS --max-time 3 -o /dev/null "http://127.0.0.1:$(env_get KIBANA_PORT 5601)/login" 2>/dev/null; then ok "Kibana is up"; break; fi
  sleep 5; [[ $i -eq 60 ]] && warn "Kibana not up yet - check: docker compose logs --tail=50 kibana es-setup"
done
ES_SETUP=$(compose ps -a --format '{{.Service}} {{.State}} {{.ExitCode}}' es-setup 2>/dev/null || true)
[[ "$ES_SETUP" == *"exited 0"* ]] && ok "es-setup completed (users, roles, retention, index template)" || warn "es-setup: $ES_SETUP  ->  docker compose logs es-setup"
for i in $(seq 1 36); do
  KB_SETUP=$(compose ps -a --format '{{.State}} {{.ExitCode}}' kibana-setup 2>/dev/null || true)
  [[ "$KB_SETUP" == exited* ]] && break; sleep 5
done
[[ "$KB_SETUP" == "exited 0" ]] && ok "Kibana dashboard imported" || warn "kibana-setup: $KB_SETUP  ->  docker compose logs kibana-setup"

"$MON_DIR/scripts/health-check.sh" || true
echo
echo "${B}Open Grafana from YOUR computer through an SSH tunnel:${N}"
echo "   ssh -N -L 3000:localhost:3000 -L 5601:localhost:5601 -L 9090:localhost:9090 -L 9093:localhost:9093 <user>@<vm-public-ip>"
echo "   Grafana (monitoring):    http://localhost:3000  (user: $(env_get GRAFANA_ADMIN_USER admin))"
echo "   Kibana  (observability): http://localhost:5601  (user: elastic)"
