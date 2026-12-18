#!/usr/bin/env bash
# =============================================================================
# One-shot Elasticsearch setup (container "es-setup"; re-running is safe).
#  * waits for Elasticsearch
#  * sets the built-in kibana_system password
#  * creates least-privilege users: logstash_internal (write logs), grafana_reader
#    (read logs), es_exporter (cluster monitoring for Prometheus)
#  * creates the ILM retention policy and the index template for codeguardian-logs-*
# Passwords come from codeguardian-monitoring/.env - nothing is hard-coded.
# =============================================================================
set -euo pipefail
ES="http://elasticsearch:9200"
AUTH="elastic:${ELASTIC_PASSWORD:?ELASTIC_PASSWORD not set}"
RETENTION="${LOG_RETENTION_DAYS:-14}"
METRICS_RETENTION="${METRICS_RETENTION_DAYS:-7}"

for v in ELASTIC_PASSWORD KIBANA_SYSTEM_PASSWORD LOGSTASH_INTERNAL_PASSWORD GRAFANA_ES_PASSWORD ES_EXPORTER_PASSWORD METRICBEAT_INTERNAL_PASSWORD; do
  val="${!v:-}"
  if [[ ! "$val" =~ ^[A-Za-z0-9_-]{12,}$ ]]; then
    echo "ERROR: $v must be at least 12 characters of letters, digits, _ or - (run scripts/generate-secrets.sh)"; exit 1
  fi
done

call() { # call METHOD PATH [JSON]
  local method=$1 path=$2 body=${3:-}
  local code
  if [[ -n "$body" ]]; then
    code=$(curl -s -o /tmp/resp -w '%{http_code}' -u "$AUTH" -X "$method" "$ES$path" -H 'Content-Type: application/json' -d "$body")
  else
    code=$(curl -s -o /tmp/resp -w '%{http_code}' -u "$AUTH" -X "$method" "$ES$path")
  fi
  if [[ "$code" != 2* ]]; then echo "FAILED $method $path -> HTTP $code: $(head -c 400 /tmp/resp)"; exit 1; fi
  echo "ok  $method $path"
}

echo "Waiting for Elasticsearch ..."
for i in $(seq 1 90); do
  health=$(curl -s -u "$AUTH" "$ES/_cluster/health?wait_for_status=yellow&timeout=5s" || true)
  [[ "$health" == *'"status":"green"'* || "$health" == *'"status":"yellow"'* ]] && break
  [[ $i -eq 90 ]] && { echo "Elasticsearch did not become ready"; exit 1; }
  sleep 5
done

call POST "/_security/user/kibana_system/_password" "{\"password\":\"${KIBANA_SYSTEM_PASSWORD}\"}"

call PUT "/_security/role/codeguardian_logs_writer" '{
  "cluster": ["monitor"],
  "indices": [{"names": ["codeguardian-logs-*"], "privileges": ["create_index", "create_doc", "write", "view_index_metadata"]}]
}'
call PUT "/_security/user/logstash_internal" "{\"password\":\"${LOGSTASH_INTERNAL_PASSWORD}\",\"roles\":[\"codeguardian_logs_writer\"],\"full_name\":\"Logstash writer\"}"

call PUT "/_security/role/codeguardian_logs_reader" '{
  "cluster": ["monitor"],
  "indices": [{"names": ["codeguardian-logs-*", "metricbeat-*"], "privileges": ["read", "view_index_metadata"]}]
}'
call PUT "/_security/user/grafana_reader" "{\"password\":\"${GRAFANA_ES_PASSWORD}\",\"roles\":[\"codeguardian_logs_reader\"],\"full_name\":\"Grafana read-only\"}"

call PUT "/_security/role/codeguardian_es_exporter" '{
  "cluster": ["monitor"],
  "indices": [{"names": ["*"], "privileges": ["monitor"], "allow_restricted_indices": false}]
}'
call PUT "/_security/user/es_exporter" "{\"password\":\"${ES_EXPORTER_PASSWORD}\",\"roles\":[\"codeguardian_es_exporter\"],\"full_name\":\"Prometheus exporter\"}"

# Metricbeat (host + container metrics for Kibana): publishing privileges per Elastic's documentation.
call PUT "/_security/role/codeguardian_metricbeat_writer" '{
  "cluster": ["monitor", "read_ilm", "read_pipeline"],
  "indices": [{"names": ["metricbeat-*"], "privileges": ["create_doc", "view_index_metadata", "auto_configure"]}]
}'
call PUT "/_security/user/metricbeat_internal" "{\"password\":\"${METRICBEAT_INTERNAL_PASSWORD}\",\"roles\":[\"codeguardian_metricbeat_writer\"],\"full_name\":\"Metricbeat writer\"}"

# Metricbeat data-stream lifecycle: roll over daily, delete after METRICS_RETENTION_DAYS.
# (metricbeat-setup keeps an existing policy - setup.ilm.overwrite: false)
call PUT "/_ilm/policy/metricbeat" "{
  \"policy\": {\"phases\": {
    \"hot\": {\"min_age\": \"0ms\", \"actions\": {\"rollover\": {\"max_age\": \"1d\", \"max_primary_shard_size\": \"10gb\"}}},
    \"delete\": {\"min_age\": \"${METRICS_RETENTION}d\", \"actions\": {\"delete\": {}}}
  }}}"

call PUT "/_ilm/policy/codeguardian-logs" "{
  \"policy\": {\"phases\": {
    \"hot\": {\"min_age\": \"0ms\", \"actions\": {\"set_priority\": {\"priority\": 100}}},
    \"delete\": {\"min_age\": \"${RETENTION}d\", \"actions\": {\"delete\": {}}}
  }}}"

call PUT "/_index_template/codeguardian-logs" "$(cat /setup/index-template.json)"

echo "Elasticsearch setup complete (logs kept ${RETENTION} days, metrics ${METRICS_RETENTION} days)."
