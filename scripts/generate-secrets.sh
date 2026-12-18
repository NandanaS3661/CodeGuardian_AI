#!/usr/bin/env bash
# Fill every CHANGE_ME value in codeguardian-monitoring/.env with a strong random secret.
# Creates .env from .env.example if needed. Existing real values are NEVER overwritten.
#   ./scripts/generate-secrets.sh           -> everything random (use this on Azure)
#   ./scripts/generate-secrets.sh --local   -> same, but GRAFANA_ADMIN_PASSWORD=Grafana_password (local dev only)
# Secrets are not printed; read them with:  grep -E 'GRAFANA_ADMIN_PASSWORD|ELASTIC_PASSWORD' .env
source "$(dirname "$0")/lib.sh"
cd "$MON_DIR" || exit 1
[[ -f .env ]] || { cp .env.example .env; ok "Created .env from .env.example"; }
chmod 600 .env
n=0
if [[ "${1:-}" == "--local" ]] && grep -q '^GRAFANA_ADMIN_PASSWORD=CHANGE_ME' .env; then
  sed -i 's|^GRAFANA_ADMIN_PASSWORD=CHANGE_ME.*$|GRAFANA_ADMIN_PASSWORD=Grafana_password|' .env
  warn "GRAFANA_ADMIN_PASSWORD set to the LOCAL development value - change it before deploying to Azure."
fi
while IFS= read -r key; do
  len=24; [[ "$key" == "KIBANA_ENCRYPTION_KEY" ]] && len=40
  val=$(head -c 256 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9' | head -c "$len")
  sed -i "s|^${key}=CHANGE_ME.*$|${key}=${val}|" .env
  n=$((n+1)); ok "generated $key"
done < <(grep -E '^[A-Z_]+=CHANGE_ME' .env | cut -d= -f1)
[[ $n -eq 0 ]] && ok "No CHANGE_ME values left - nothing to do."
echo
echo "Your logins (keep them private):"
echo "  Grafana : user $(env_get GRAFANA_ADMIN_USER admin)   password = GRAFANA_ADMIN_PASSWORD in $MON_DIR/.env"
echo "  Kibana  : user elastic   password = ELASTIC_PASSWORD in $MON_DIR/.env"
echo "Show them with:  grep -E '^(GRAFANA_ADMIN_PASSWORD|ELASTIC_PASSWORD)=' $MON_DIR/.env"
