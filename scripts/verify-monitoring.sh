#!/usr/bin/env bash
# End-to-end verification that REAL data is flowing: VM CPU/memory/network, containers,
# application metrics, ELK logs, Tempo traces, LLM metrics, alert rules. Optional flags:
#   --rules       run promtool alert unit tests
#   --test-alert  send a synthetic test alert to Alertmanager (to test notifications)
source "$(dirname "$0")/lib.sh"
RC=0
q() { # q "label" 'promql' [required:1|0]
  local out val
  out=$(prom_query "$2" 2>/dev/null || echo '{}')
  val=$(echo "$out" | python3 "$MON_DIR/scripts/promjson.py" summary)
  if [[ -n "$val" ]]; then ok "$(printf '%-34s' "$1") $val"
  elif [[ "${3:-1}" == "1" ]]; then fail "$(printf '%-34s' "$1") NO DATA"; RC=1
  else warn "$(printf '%-34s' "$1") no data yet (appears after real scans / instrumentation)"; fi
}
step "VM (Node Exporter)"
q "CPU utilisation %"            '100*(1-avg(rate(node_cpu_seconds_total{mode="idle"}[2m])))'
q "CPU cores"                    'count(node_cpu_seconds_total{mode="idle"})'
q "Memory used %"                '100*(1-node_memory_MemAvailable_bytes/node_memory_MemTotal_bytes)'
q "Memory total bytes"           'node_memory_MemTotal_bytes'
q "Network RX bytes/s (inbound)" 'sum(rate(node_network_receive_bytes_total{device!~"lo|veth.*|docker.*|br-.*"}[2m]))'
q "Network TX bytes/s (outbound)" 'sum(rate(node_network_transmit_bytes_total{device!~"lo|veth.*|docker.*|br-.*"}[2m]))'
q "Interfaces seen"              'count by (device) (node_network_up)'
q "Root disk free %"             '100*node_filesystem_avail_bytes{mountpoint="/"}/node_filesystem_size_bytes{mountpoint="/"}'
step "Containers (cAdvisor)"
q "Containers reporting"         'count(container_last_seen{name!=""})'
q "Container CPU % (top)"        'topk(5, sum by (name)(rate(container_cpu_usage_seconds_total{name!=""}[2m]))*100)'
q "Container memory (top)"       'topk(5, sum by (name)(container_memory_working_set_bytes{name!=""}))'
q "Container RX bytes/s (top)"   'topk(5, sum by (name)(rate(container_network_receive_bytes_total{name!=""}[2m])))'
q "Compose service label"        'count by (compose_service)(container_last_seen{compose_service!=""})'
step "CodeGuardian application (your codeguardian_* metrics)"
q "Service targets UP"           'up{job="codeguardian-apps"}'
q "Health probes"                'probe_success{job="codeguardian-health",tier!="monitoring"}' 0
q "HTTP requests (1h)"           'sum by (service)(increase(codeguardian_http_requests_total[1h]))' 0
q "Agent tasks (24h)"            'sum by (agent)(increase(codeguardian_agent_tasks_total[24h]))' 0
q "Agent task p95 seconds (1h)"  'histogram_quantile(0.95, sum by (agent, le)(rate(codeguardian_agent_task_duration_seconds_bucket[1h])))' 0
step "Tracing (OpenTelemetry -> Tempo)"
q "Tempo UP"                     'up{job="tempo"}'
q "Spans by service (5m)"        'sum by (service)(increase(traces_spanmetrics_calls_total[5m]))' 0
q "Service-graph edges (1h)"     'sum by (server)(increase(traces_service_graph_request_total[1h]))' 0
TR=$(compose exec -T grafana wget -qO- "http://tempo:3200/api/search?limit=3" 2>/dev/null || true)
if [[ "$TR" == *'"traceID"'* ]]; then ok "$(printf '%-34s' "Tempo trace search") traces found"
else warn "$(printf '%-34s' "Tempo trace search") no traces yet - send a request to the orchestrator, wait 30 s"; fi
step "LLM usage (OpenAI / Azure OpenAI SDK)"
q "LLM tokens (24h) by model"    'sum by (gen_ai_request_model)(increase(gen_ai_client_token_usage_sum[24h]))' 0
step "Metricbeat (monitoring data in Kibana)"
MB=$(compose exec -T elasticsearch curl -s -u "elastic:$(env_get ELASTIC_PASSWORD x)" "http://localhost:9200/metricbeat-*/_count" 2>/dev/null || true)
if [[ "$MB" =~ \"count\":([0-9]+) ]] && [[ ${BASH_REMATCH[1]} -gt 0 ]]; then ok "$(printf '%-34s' "Metricbeat documents") ${BASH_REMATCH[1]}"
else fail "$(printf '%-34s' "Metricbeat documents") none yet - docker compose logs --tail=50 metricbeat metricbeat-setup"; RC=1; fi

step "Rules & alerts"
q "Recording rules evaluating"   'cg:threshold:cpu_high_percent'
q "Firing alerts"                'ALERTS{alertstate="firing"}' 0
step "Logs (ELK)"
q "Elasticsearch cluster status"  'elasticsearch_cluster_health_status{color="green"} == 1 or elasticsearch_cluster_health_status{color="yellow"} == 1'
q "Kibana / Logstash / Filebeat"  'probe_success{service=~"kibana|logstash|filebeat"}'
CNT=$(compose exec -T elasticsearch curl -s -u "elastic:$(env_get ELASTIC_PASSWORD x)" "http://localhost:9200/codeguardian-logs-*/_count" 2>/dev/null || true)
if [[ "$CNT" =~ \"count\":([0-9]+) ]] && [[ ${BASH_REMATCH[1]} -gt 0 ]]; then
  ok "$(printf '%-34s' "Log documents in Elasticsearch") ${BASH_REMATCH[1]}"
  SVC=$(compose exec -T elasticsearch curl -s -u "elastic:$(env_get ELASTIC_PASSWORD x)" -H 'Content-Type: application/json' \
    "http://localhost:9200/codeguardian-logs-*/_search?size=0" -d '{"aggs":{"s":{"terms":{"field":"service.name","size":30}}}}' 2>/dev/null \
    | python3 -c 'import json,sys; print(", ".join(b["key"] for b in json.load(sys.stdin)["aggregations"]["s"]["buckets"]))' 2>/dev/null || true)
  ok "$(printf '%-34s' "Services with logs") ${SVC:-?}"
else
  fail "$(printf '%-34s' "Log documents in Elasticsearch") none yet - wait 1-2 min, then: docker compose logs --tail=50 filebeat logstash"; RC=1
fi

if [[ " $* " == *" --rules "* ]]; then
  step "promtool alert unit tests"
  docker run --rm -v "$MON_DIR/prometheus:/etc/prometheus:ro" -w /etc/prometheus/tests --entrypoint promtool \
    "prom/prometheus:$(env_get PROMETHEUS_VERSION v3.16.0)" test rules alerts-test.yml || RC=1
fi
if [[ " $* " == *" --test-alert "* ]]; then
  step "Sending a synthetic test alert to Alertmanager"
  NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ); END=$(date -u -d '+5 min' +%Y-%m-%dT%H:%M:%SZ)
  curl -fsS -XPOST -H 'Content-Type: application/json' "http://127.0.0.1:$(env_get ALERTMANAGER_PORT 9093)/api/v2/alerts" \
    -d "[{\"labels\":{\"alertname\":\"CodeGuardianTestAlert\",\"severity\":\"warning\",\"service\":\"verify-script\"},\"annotations\":{\"summary\":\"Test alert from verify-monitoring.sh - safe to ignore\"},\"startsAt\":\"$NOW\",\"endsAt\":\"$END\"}]" \
    && ok "Test alert sent - check http://localhost:9093 and your configured email/Slack/Teams within ~1 minute"
fi
echo; [[ $RC -eq 0 ]] && ok "Verification passed" || fail "Some checks failed - see docs/troubleshooting.md"
exit $RC
