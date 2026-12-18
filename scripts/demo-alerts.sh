#!/usr/bin/env bash
# Trigger REAL alerts on purpose to demonstrate Slack notifications. Nothing is faked:
# the conditions really happen on the VM and Prometheus detects them.
#
#   ./scripts/demo-alerts.sh slack-test       -> send one test message through Alertmanager to Slack (~15 s)
#   ./scripts/demo-alerts.sh container        -> start a throw-away container, then STOP it -> "ContainerDown" (~2 min)
#   ./scripts/demo-alerts.sh container <svc>  -> stop one of YOUR compose services instead (start it again with: docker compose start <svc>)
#   ./scripts/demo-alerts.sh cpu [minutes]    -> load every CPU core for N minutes (default 6) -> "HostHighCpuUtilisation" (>80 %, ~4 min)
#   ./scripts/demo-alerts.sh cleanup          -> remove the demo containers (alerts then show RESOLVED in Slack)
source "$(dirname "$0")/lib.sh"
AM="http://127.0.0.1:$(env_get ALERTMANAGER_PORT 9093)"

case "${1:-}" in
  slack-test)
    NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ); END=$(date -u -d '+3 min' +%Y-%m-%dT%H:%M:%SZ)
    curl -fsS -XPOST -H 'Content-Type: application/json' "$AM/api/v2/alerts" -d "[{
      \"labels\":{\"alertname\":\"CodeGuardianSlackTest\",\"severity\":\"critical\",\"service\":\"demo\"},
      \"annotations\":{\"summary\":\"Test notification from CodeGuardian monitoring\",\"description\":\"If you can read this in Slack, alert delivery works.\"},
      \"startsAt\":\"$NOW\",\"endsAt\":\"$END\"}]" && ok "Test alert sent. It should appear in your Slack channel within ~15 seconds."
    ;;
  container)
    if [[ -n "${2:-}" ]]; then
      compose stop "$2"; ok "Stopped service '$2'. Expect 'ContainerDown' (and 'CodeGuardianServiceDown' if it is instrumented) in Slack in ~2 minutes."
      echo "   Bring it back with:  cd $REPO_DIR && docker compose start $2   (Slack then shows RESOLVED)"
    else
      docker rm -f cg-alert-demo >/dev/null 2>&1 || true
      docker run -d --name cg-alert-demo --label cg.demo=true busybox:1.37 sleep 3600 >/dev/null
      echo "Started demo container 'cg-alert-demo'. Waiting 45 s so cAdvisor/Prometheus record it ..."
      sleep 45
      docker stop cg-alert-demo >/dev/null
      ok "Stopped 'cg-alert-demo'. Expect 'ContainerDown' in Slack in ~2 minutes."
      echo "   Then run: ./scripts/demo-alerts.sh cleanup   (Slack shows RESOLVED within ~1 hour of removal or immediately if restarted: docker start cg-alert-demo)"
    fi
    ;;
  cpu)
    MIN="${2:-6}"; CORES=$(nproc)
    docker rm -f cg-cpu-demo >/dev/null 2>&1 || true
    docker run -d --rm --name cg-cpu-demo --label cg.demo=true busybox:1.37 \
      sh -c "for i in \$(seq 1 $CORES); do timeout $((MIN*60)) sh -c 'while :; do :; done' & done; wait" >/dev/null
    ok "Loading $CORES cores for $MIN minutes (container 'cg-cpu-demo'). Expect 'HostHighCpuUtilisation' (>80 %) in Slack after ~4 minutes."
    echo "   Watch it live: Grafana home -> CPU gauge.  Stop early: docker rm -f cg-cpu-demo"
    ;;
  cleanup)
    docker rm -f cg-alert-demo cg-cpu-demo >/dev/null 2>&1 || true
    ok "Demo containers removed."
    ;;
  *)
    sed -n '2,12p' "$0"; exit 1 ;;
esac
