#!/usr/bin/env bash
# Restart everything, or only the named services.
# Usage: ./scripts/restart.sh                 -> restart all
#        ./scripts/restart.sh prometheus      -> restart one (e.g. after editing rules)
#        ./scripts/restart.sh grafana alertmanager
source "$(dirname "$0")/lib.sh"
if [[ $# -gt 0 ]]; then compose restart "$@"; else compose restart; fi
ok "Restarted ${*:-all services}"
