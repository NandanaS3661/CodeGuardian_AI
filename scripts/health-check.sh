#!/usr/bin/env bash
# Quick health report: containers, restarts, health status, monitoring endpoints, Prometheus targets.
# Exit code 0 = healthy, 1 = something needs attention.
source "$(dirname "$0")/lib.sh"
RC=0

step "Containers"
compose ps --format 'table {{.Service}}\t{{.State}}\t{{.Health}}\t{{.Status}}'
# es-setup / kibana-setup / metricbeat-setup / metricbeat-dashboards / otel-python-init are one-shot jobs: "exited" is their normal final state.
BAD=$(compose ps -a --format '{{.Service}} {{.State}} {{.Health}}' | awk '$1!~/(-setup|-dashboards|otel-python-init)$/ && ($2!="running" || $3=="unhealthy") {print $1" ("$2" "$3")"}')
if [[ -n "$BAD" ]]; then fail "Not running / unhealthy:"; echo "$BAD" | sed 's/^/     /'; RC=1; else ok "All containers running"; fi

step "Restart counts"
for c in $(compose ps -q); do
  docker inspect -f '{{.Name}} {{.RestartCount}}' "$c"
done | awk '{n=$2+0; if (n>0) printf "   %-45s restarts=%d\n", substr($1,2), n}' | tee /tmp/cg-restarts.txt
[[ -s /tmp/cg-restarts.txt ]] || ok "No container restarts"

step "Monitoring endpoints (localhost only)"
check() { if curl -fsS --max-time 5 "$2" >/dev/null 2>&1; then ok "$1  $2"; else fail "$1  $2"; RC=1; fi; }
check Prometheus   "$(prom_url)/-/ready"
check Grafana      "http://127.0.0.1:$(env_get GRAFANA_PORT 3000)/api/health"
check Alertmanager "http://127.0.0.1:$(env_get ALERTMANAGER_PORT 9093)/-/ready"
check Kibana       "http://127.0.0.1:$(env_get KIBANA_PORT 5601)/login"
check Elasticsearch-port "http://127.0.0.1:$(env_get ES_PORT 9200)/"

step "ELK log pipeline"
ESH=$(compose exec -T elasticsearch curl -s -u "elastic:$(env_get ELASTIC_PASSWORD x)" "http://localhost:9200/_cluster/health" 2>/dev/null || true)
case "$ESH" in
  *'"status":"green"'*)  ok "Elasticsearch cluster GREEN" ;;
  *'"status":"yellow"'*) warn "Elasticsearch cluster YELLOW (OK briefly after start)" ;;
  *) fail "Elasticsearch not healthy: ${ESH:0:120}"; RC=1 ;;
esac

step "Prometheus targets"
if JSON=$(curl -fsS --max-time 10 "$(prom_url)/api/v1/targets?state=active" 2>/dev/null); then
  echo "$JSON" | python3 "$MON_DIR/scripts/promjson.py" targets || RC=1
else
  fail "Prometheus API not reachable"; RC=1
fi
exit $RC
