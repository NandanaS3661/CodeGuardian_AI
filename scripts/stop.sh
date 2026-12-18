#!/usr/bin/env bash
# Stop the app + monitoring (containers are kept; data volumes are kept).
# Usage: ./scripts/stop.sh            -> stop everything
#        ./scripts/stop.sh --down     -> remove containers too (volumes/data are still kept)
source "$(dirname "$0")/lib.sh"
if [[ "${1:-}" == "--down" ]]; then compose down; else compose stop; fi
ok "Stopped. Start again with ./scripts/deploy.sh  (or: cd $REPO_DIR && docker compose up -d)"
warn "Containers stopped with 'stop' are NOT restarted at reboot unless you installed the systemd unit."
