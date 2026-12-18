#!/usr/bin/env python3
"""Render alertmanager/alertmanager.yml from the ALERT_* settings in .env.

Supported channels (configure any combination in .env):
  SLACK_WEBHOOK_URL, SLACK_CHANNEL   (preferred names; ALERT_SLACK_WEBHOOK_URL / ALERT_SLACK_CHANNEL also work)
  ALERT_EMAIL_TO, ALERT_EMAIL_FROM, ALERT_SMTP_HOST (host:port), ALERT_SMTP_USERNAME, ALERT_SMTP_PASSWORD
  ALERT_SLACK_WEBHOOK_URL, ALERT_SLACK_CHANNEL
  ALERT_TEAMS_WEBHOOK_URL      (Microsoft Teams "Workflows" webhook URL)
  ALERT_WEBHOOK_URL            (any generic HTTP endpoint receiving Alertmanager JSON)

Secrets (passwords, webhook URLs) are written to alertmanager/secrets/* with mode 600
and referenced via *_file settings, so alertmanager.yml itself contains no secrets.
Usage:  python3 scripts/configure_alerting.py [--env-file .env] [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # Ubuntu: sudo apt-get install -y python3-yaml
    sys.exit("PyYAML is required: sudo apt-get install -y python3-yaml")

ROOT = Path(__file__).resolve().parents[1]
CONTAINER_SECRETS = "/etc/alertmanager/secrets"


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    env.update({k: v for k, v in os.environ.items() if k.startswith(("ALERT_", "SLACK_"))})
    # SLACK_* (as documented) take precedence over the older ALERT_SLACK_* names
    if env.get("SLACK_WEBHOOK_URL"):
        env["ALERT_SLACK_WEBHOOK_URL"] = env["SLACK_WEBHOOK_URL"]
    if env.get("SLACK_CHANNEL"):
        ch = env["SLACK_CHANNEL"]
        env["ALERT_SLACK_CHANNEL"] = ch if ch.startswith("#") else "#" + ch
    return env


def write_secret(secrets_dir: Path, name: str, value: str, dry: bool) -> str:
    if not dry:
        secrets_dir.mkdir(parents=True, exist_ok=True)
        p = secrets_dir / name
        p.write_text(value, encoding="utf-8")
        os.chmod(p, 0o644)  # alertmanager runs as 'nobody' inside the container; dir is not world-listable
    return f"{CONTAINER_SECRETS}/{name}"


def build(env: dict[str, str], secrets_dir: Path, dry: bool) -> dict:
    grafana_url = env.get("GRAFANA_ROOT_URL", "http://localhost:3000").rstrip("/")
    receiver: dict = {"name": "default"}
    channels = []
    if env.get("ALERT_EMAIL_TO"):
        missing = [k for k in ("ALERT_EMAIL_FROM", "ALERT_SMTP_HOST") if not env.get(k)]
        if missing:
            sys.exit(f"Email alerts need: {', '.join(missing)}")
        email = {"to": env["ALERT_EMAIL_TO"], "from": env["ALERT_EMAIL_FROM"], "smarthost": env["ALERT_SMTP_HOST"],
                 "send_resolved": True, "require_tls": env.get("ALERT_SMTP_REQUIRE_TLS", "true").lower() != "false"}
        if env.get("ALERT_SMTP_USERNAME"):
            email["auth_username"] = env["ALERT_SMTP_USERNAME"]
            if env.get("ALERT_SMTP_PASSWORD"):
                email["auth_password_file"] = write_secret(secrets_dir, "smtp_password", env["ALERT_SMTP_PASSWORD"], dry)
        receiver["email_configs"] = [email]
        channels.append("email")
    if env.get("ALERT_SLACK_WEBHOOK_URL"):
        slack = {"api_url_file": write_secret(secrets_dir, "slack_webhook_url", env["ALERT_SLACK_WEBHOOK_URL"], dry),
                 "send_resolved": True,
                 "username": "CodeGuardian Alerts",
                 "icon_emoji": ":shield:",
                 "color": '{{ if eq .Status "firing" }}{{ if eq .CommonLabels.severity "critical" }}danger{{ else }}warning{{ end }}{{ else }}good{{ end }}',
                 "title": '{{ if eq .Status "firing" }}:rotating_light: FIRING{{ else }}:white_check_mark: RESOLVED{{ end }}'
                          ' [{{ .Alerts | len }}] {{ .CommonLabels.alertname }} ({{ .CommonLabels.severity }})',
                 "text": ('{{ range .Alerts }}*{{ .Annotations.summary }}*\n{{ .Annotations.description }}\n'
                          '• severity: `{{ .Labels.severity }}`\n'
                          '{{ if .Labels.name }}• container: `{{ .Labels.name }}`\n{{ end }}'
                          '{{ if .Labels.service }}• service: `{{ .Labels.service }}`\n{{ end }}'
                          '{{ if .Labels.agent }}• agent: `{{ .Labels.agent }}`\n{{ end }}'
                          '{{ if .Labels.instance }}• host/target: `{{ .Labels.instance }}`\n{{ end }}'
                          '• started: {{ .StartsAt.Format "2006-01-02 15:04:05 MST" }}'
                          '{{ if eq .Status "resolved" }} · resolved: {{ .EndsAt.Format "15:04:05 MST" }}{{ end }}\n'
                          '{{ if .Annotations.action }}• what to do: {{ .Annotations.action }}\n{{ end }}'
                          '• <{{ .GeneratorURL }}|Prometheus rule> · <' + grafana_url + '/d/cg-home|Grafana> '
                          '(links open through the SSH tunnel)\n\n{{ end }}')}
        if env.get("ALERT_SLACK_CHANNEL"):
            slack["channel"] = env["ALERT_SLACK_CHANNEL"]
        receiver["slack_configs"] = [slack]
        channels.append("slack")
    if env.get("ALERT_TEAMS_WEBHOOK_URL"):
        receiver["msteamsv2_configs"] = [{
            "webhook_url_file": write_secret(secrets_dir, "teams_webhook_url", env["ALERT_TEAMS_WEBHOOK_URL"], dry),
            "send_resolved": True}]
        channels.append("teams")
    if env.get("ALERT_WEBHOOK_URL"):
        receiver["webhook_configs"] = [{
            "url_file": write_secret(secrets_dir, "webhook_url", env["ALERT_WEBHOOK_URL"], dry),
            "send_resolved": True}]
        channels.append("webhook")

    config = {
        "global": {"resolve_timeout": "5m"},
        "route": {"receiver": "default", "group_by": ["alertname", "service", "agent", "severity"],
                  "group_wait": "30s", "group_interval": "5m", "repeat_interval": "4h",
                  "routes": [{"matchers": ['severity="critical"'], "receiver": "default", "group_wait": "10s",
                              "repeat_interval": "1h"}]},
        "receivers": [receiver],
        "inhibit_rules": [{"source_matchers": ['alertname="CodeGuardianServiceDown"'],
                           "target_matchers": ['alertname=~"HighApplicationErrorRate|CodeGuardianHealthCheckFailing"'],
                           "equal": ["service"]}],
    }
    print(f"Notification channels configured: {', '.join(channels) or 'none (alerts visible in Grafana only)'}")
    return config


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env-file", default=str(ROOT / ".env"))
    ap.add_argument("--output", default=str(ROOT / "alertmanager" / "alertmanager.yml"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    config = build(read_env(Path(args.env_file)), ROOT / "alertmanager" / "secrets", args.dry_run)
    text = "# GENERATED by scripts/configure_alerting.py - edit .env and re-run instead of editing here.\n"
    text += yaml.safe_dump(config, sort_keys=False, width=200, allow_unicode=True)
    if args.dry_run:
        print(text)
    else:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}. Apply with: ./scripts/restart.sh alertmanager")


if __name__ == "__main__":
    main()
