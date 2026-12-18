#!/usr/bin/env bash
# Shared helpers for the CodeGuardian monitoring scripts.
set -euo pipefail
MON_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="$(cd "$MON_DIR/.." && pwd)"
if [[ -t 1 ]]; then G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; B=$'\e[1m'; N=$'\e[0m'; else G=; Y=; R=; B=; N=; fi
ok()   { echo "${G}✔${N} $*"; }
warn() { echo "${Y}!${N} $*"; }
fail() { echo "${R}✘${N} $*"; }
die()  { fail "$*"; exit 1; }
step() { echo; echo "${B}==> $*${N}"; }
env_get() { # env_get KEY DEFAULT  (reads codeguardian-monitoring/.env)
  local v
  v="$(grep -E "^$1=" "$MON_DIR/.env" 2>/dev/null | tail -1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//')"
  echo "${v:-$2}"
}
compose() {
  # COMPOSE_PROFILES (e.g. "https" for Caddy) lives in codeguardian-monitoring/.env, but Compose only
  # reads profiles from the project environment - so export it here.
  local profiles; profiles="$(env_get COMPOSE_PROFILES "${COMPOSE_PROFILES:-}")"
  (cd "$REPO_DIR" && COMPOSE_PROFILES="$profiles" docker compose "$@")
}
prom_url() { echo "http://127.0.0.1:$(env_get PROMETHEUS_PORT 9090)"; }
prom_query() { # prom_query 'expr'  -> prints JSON
  curl -fsS --max-time 10 --data-urlencode "query=$1" "$(prom_url)/api/v1/query"
}

if [[ ! -f "$REPO_DIR/docker-compose.yml" ]] || grep -q 'cg.monitoring.component' "$REPO_DIR/docker-compose.yml"; then
  fail "codeguardian-monitoring must be inside your CodeGuardian AI project folder (next to its docker-compose.yml)."
  echo "   This copy is at: $MON_DIR"; exit 1
fi
