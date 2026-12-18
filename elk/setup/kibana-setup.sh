#!/usr/bin/env bash
# =============================================================================
# One-shot Kibana setup (container "kibana-setup"; re-running is safe).
# Imports the CodeGuardian data view, saved searches, Lens visualizations and six dashboards
# ("CodeGuardian AI - 1. Application Overview" ... "6. Trace ID and Scan ID Log Search"),
# and makes the data view the default one.
# =============================================================================
set -euo pipefail
KB="http://kibana:5601"
AUTH="elastic:${ELASTIC_PASSWORD:?ELASTIC_PASSWORD not set}"

echo "Waiting for Kibana ..."
for i in $(seq 1 120); do
  status=$(curl -s -u "$AUTH" "$KB/api/status" | grep -o '"level":"[a-z]*"' | head -1 || true)
  [[ "$status" == '"level":"available"' ]] && break
  [[ $i -eq 120 ]] && { echo "Kibana did not become available"; exit 1; }
  sleep 5
done

code=$(curl -s -o /tmp/import.json -w '%{http_code}' -u "$AUTH" -X POST "$KB/api/saved_objects/_import?overwrite=true" \
  -H 'kbn-xsrf: codeguardian' --form file=@/setup/saved-objects.ndjson)
echo "Import HTTP $code: $(head -c 600 /tmp/import.json)"
if [[ "$code" != 200 ]] || ! grep -q '"success":true' /tmp/import.json; then
  echo "WARNING: some saved objects failed to import. Import elk/kibana/saved-objects.ndjson manually:"
  echo "         Kibana -> Stack Management -> Saved objects -> Import"
  exit 1
fi

curl -s -o /dev/null -u "$AUTH" -X POST "$KB/api/data_views/default" -H 'kbn-xsrf: codeguardian' \
  -H 'Content-Type: application/json' -d '{"data_view_id":"codeguardian-logs","force":true}' || true
echo "Kibana setup complete. Open Kibana -> Dashboards -> 'CodeGuardian AI - 1. Application Overview' (6 dashboards)."
