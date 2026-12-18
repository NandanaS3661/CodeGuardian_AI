#!/usr/bin/env bash
# Copy the shared cg_monitoring package into one or more service folders, for services whose
# Docker build context cannot reach codeguardian-monitoring/ (e.g. build: ./agents/scanner).
# Usage: ./scripts/vendor-instrumentation.sh ../agents/scanner ../agents/validator ../orchestrator
source "$(dirname "$0")/lib.sh"
[[ $# -gt 0 ]] || die "Give one or more service directories."
for d in "$@"; do
  [[ -d "$d" ]] || { fail "$d is not a directory"; continue; }
  rm -rf "$d/cg_monitoring"
  cp -R "$MON_DIR/instrumentation/cg_monitoring" "$d/cg_monitoring"
  find "$d/cg_monitoring" -name '__pycache__' -prune -exec rm -rf {} +
  if [[ -f "$d/requirements.txt" ]] && ! grep -qi '^prometheus-client' "$d/requirements.txt"; then
    echo 'prometheus-client>=0.20,<1' >> "$d/requirements.txt"; ok "$d/requirements.txt: added prometheus-client"
  fi
  ok "Copied cg_monitoring -> $d/cg_monitoring"
done
warn "Re-run this script after updating the instrumentation, then rebuild: docker compose up -d --build"
