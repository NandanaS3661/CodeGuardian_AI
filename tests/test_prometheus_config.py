"""Static validation of Prometheus, Alertmanager, Loki and Compose configuration.

PromQL is parsed with promql-parser (the Rust parser used by GreptimeDB), so syntax errors
are caught here. On the VM, scripts/verify-monitoring.sh additionally runs the official
`promtool check config`, `promtool check rules` and `promtool test rules`.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import promql_parser
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
RULE_FILES = sorted((ROOT / "prometheus" / "rules").glob("*.yml"))
METRICS_SRC = (ROOT / "instrumentation" / "cg_monitoring" / "metrics.py").read_text()
DEFINED = set(re.findall(r'"(cg_[a-z0-9_]+)"', METRICS_SRC))


def _all_rules():
    for f in RULE_FILES:
        for g in yaml.safe_load(f.read_text())["groups"]:
            for r in g["rules"]:
                yield f.name, g["name"], r


def base_metric(name):
    for suffix in ("_bucket", "_count", "_sum", "_total", "_created"):
        if name.endswith(suffix) and name[: -len(suffix)] in DEFINED:
            return name[: -len(suffix)]
    return name


def test_prometheus_yml_structure():
    cfg = yaml.safe_load((ROOT / "prometheus" / "prometheus.yml").read_text())
    jobs = {j["job_name"]: j for j in cfg["scrape_configs"]}
    for required in ("prometheus", "node-exporter", "cadvisor", "codeguardian-apps", "codeguardian-health", "alertmanager"):
        assert required in jobs
    assert jobs["codeguardian-apps"]["honor_labels"] is True
    for j in jobs.values():
        timeout = j.get("scrape_timeout", cfg["global"]["scrape_timeout"])
        interval = j.get("scrape_interval", cfg["global"]["scrape_interval"])
        assert int(timeout[:-1]) <= int(interval[:-1]), j["job_name"]
    assert cfg["alerting"]["alertmanagers"][0]["static_configs"][0]["targets"] == ["alertmanager:9093"]


@pytest.mark.parametrize("fname,group,rule", list(_all_rules()), ids=lambda v: v if isinstance(v, str) else v.get("alert") or v.get("record"))
def test_rule_promql_parses(fname, group, rule):
    promql_parser.parse(rule["expr"])
    if "alert" in rule:
        assert rule["labels"]["severity"] in {"warning", "critical"}
        assert "summary" in rule["annotations"]


def test_required_alerts_present():
    alerts = {r["alert"] for _, _, r in _all_rules() if "alert" in r}
    required = {
        "CodeGuardianServiceDown", "PrometheusTargetDown", "HostHighCpuUtilisation", "HostHighMemoryUtilisation",
        "HostLowDiskSpace", "HostHighNetworkReceive", "HostHighNetworkTransmit", "HighApplicationErrorRate",
        "ContainerRestartingTooOften", "AgentTaskFailures", "HighAgentFailureRate", "AgentExecutionTooSlow",
        "CodeGuardianHealthCheckFailing", "ServiceCallFailures", "MonitoringComponentDown", "HighLlmFailureRate",
        "ContainerHighMemoryOfLimit", "ContainerHighMemoryAbsolute", "ContainerDown", "ContainerHighCpu",
        "ElasticsearchClusterRed", "LogPipelineComponentDown"}
    assert required <= alerts, required - alerts


def test_thresholds_used_are_defined():
    defined = {r["record"] for _, _, r in _all_rules() if r.get("record", "").startswith("cg:threshold:")}
    used = set()
    for _, _, r in _all_rules():
        used |= set(re.findall(r"cg:threshold:[a-z0-9_]+", r["expr"]))
    assert used <= defined, used - defined
    assert defined <= used, f"unused thresholds: {defined - used}"


def test_rules_only_reference_defined_app_metrics():
    for _, _, r in _all_rules():
        for name in re.findall(r"(?<![:\w])(cg_[a-z0-9_]+)\b", r["expr"]):
            assert base_metric(name) in DEFINED, (r.get("alert") or r.get("record"), name)


def test_alert_unit_test_file_references_exist():
    t = yaml.safe_load((ROOT / "prometheus" / "tests" / "alerts-test.yml").read_text())
    for rf in t["rule_files"]:
        assert (ROOT / "prometheus" / "tests" / rf).resolve().exists(), rf


def test_alertmanager_config():
    cfg = yaml.safe_load((ROOT / "alertmanager" / "alertmanager.yml").read_text())
    receivers = {r["name"] for r in cfg["receivers"]}
    assert cfg["route"]["receiver"] in receivers
    text = (ROOT / "alertmanager" / "alertmanager.yml").read_text()
    assert "password:" not in text.replace("auth_password_file", "")


def test_configure_alerting_renders_secrets_to_files(tmp_path):
    import sys
    env = tmp_path / ".env"
    env.write_text("ALERT_EMAIL_TO=a@b.c\nALERT_EMAIL_FROM=x@b.c\nALERT_SMTP_HOST=smtp:587\n"
                   "ALERT_SMTP_USERNAME=u\nALERT_SMTP_PASSWORD=pa55word!\nALERT_WEBHOOK_URL=https://hooks.example/abc\n")
    out = subprocess.run([sys.executable, str(ROOT / "scripts" / "configure_alerting.py"), "--env-file", str(env), "--dry-run"],
                         capture_output=True, text=True, check=True).stdout
    assert "pa55word!" not in out and "hooks.example" not in out
    assert "auth_password_file" in out and "url_file" in out


def test_elk_configs():
    elk = ROOT / "elk"
    fb = yaml.safe_load((elk / "filebeat" / "filebeat.yml").read_text())
    assert fb["output.logstash"]["hosts"] == ["logstash:5044"]
    assert fb["filebeat.inputs"][0]["paths"] == ["/var/lib/docker/containers/*/*.log"]
    yaml.safe_load((elk / "logstash" / "config" / "logstash.yml").read_text())
    conf = (elk / "logstash" / "pipeline" / "codeguardian.conf").read_text()
    code = re.sub(r"#.*", "", conf)
    code = re.sub(r"'[^']*'", "''", code)                      # ruby code block
    code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', code)         # strings
    code = re.sub(r"=~\s*/(?:[^/\\]|\\.)*/", "=~ //", code)  # regex literals
    assert code.count("{") == code.count("}")
    for needle in ("beats", "port => 5044", "codeguardian-logs-%{+YYYY.MM.dd}", "${LOGSTASH_INTERNAL_PASSWORD}", "gsub"):
        assert needle in conf
    tpl = json.loads((elk / "setup" / "index-template.json").read_text())
    assert tpl["template"]["settings"]["number_of_replicas"] == 0      # single node must stay green
    assert tpl["template"]["settings"]["index.lifecycle.name"] == "codeguardian-logs"
    props = tpl["template"]["mappings"]["properties"]
    for path in ("service.name", "log.level", "trace.id", "cg.agent", "cg.event", "cg.error_code", "cg.scan_id", "cg.duration_ms"):
        node = props
        for part in path.split("."):
            node = node[part] if part in node else node["properties"][part]
        assert "type" in node, path
    setup = (elk / "setup" / "es-setup.sh").read_text()
    for user in ("kibana_system", "logstash_internal", "grafana_reader", "es_exporter", "metricbeat_internal"):
        assert user in setup


def test_kibana_saved_objects_consistent():
    lines = (ROOT / "elk" / "kibana" / "saved-objects.ndjson").read_text().splitlines()
    objs = [json.loads(l) for l in lines]
    ids = {(o["type"], o["id"]) for o in objs}
    assert ("index-pattern", "codeguardian-logs") in ids
    assert ("dashboard", "codeguardian-logs-overview") in ids
    assert ("dashboard", "codeguardian-infrastructure") in ids and ("index-pattern", "codeguardian-metrics") in ids
    assert sum(o["type"] == "lens" for o in objs) >= 8
    for o in objs:
        for ref in o["references"]:
            assert (ref["type"], ref["id"]) in ids, (o["id"], ref)
    dash = next(o for o in objs if o["type"] == "dashboard")
    panels = json.loads(dash["attributes"]["panelsJSON"])
    ref_names = {r["name"] for r in dash["references"]}
    for p in panels:
        assert p["panelRefName"] in ref_names
        g = p["gridData"]
        assert g["x"] + g["w"] <= 48
    tpl = (ROOT / "elk" / "setup" / "index-template.json").read_text()
    for o in objs:
        if o["type"] != "lens":
            continue
        layer = o["attributes"]["state"]["datasourceStates"]["formBased"]["layers"]["L1"]
        assert set(layer["columnOrder"]) == set(layer["columns"])
        if o["references"][0]["id"] != "codeguardian-logs":
            continue   # Metricbeat fields come from Metricbeat's own template (verified against Elastic's source)
        for col in layer["columns"].values():
            f = col.get("sourceField")
            if f and f != "___records___":
                assert f.split(".")[-1] in tpl, (o["id"], f)


def test_no_monitoring_port_published_publicly():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    for name, svc in compose["services"].items():
        for port in svc.get("ports", []):
            if name == "caddy":
                continue  # optional HTTPS front door, profile "https" only
            assert str(port).startswith("127.0.0.1:"), (name, port)
        if name.endswith(("-setup", "-dashboards")) or name == "otel-python-init":
            assert svc.get("restart") == "no", name           # one-shot jobs
        else:
            assert svc.get("restart") == "unless-stopped", name
    for internal in ("logstash", "filebeat", "elasticsearch-exporter", "tempo", "otel-python-init", "metricbeat"):
        assert not compose["services"][internal].get("ports"), internal
    assert compose["services"]["caddy"]["profiles"] == ["https"]
    assert "172.17.0.1" in " ".join(compose["services"]["node-exporter"]["command"])


@pytest.mark.skipif(not shutil.which("docker"), reason="docker CLI not installed")
def test_compose_include_and_override_merge(tmp_path):
    """Copy the fixture repo + this folder, run discovery/apply, then `docker compose config`."""
    import sys
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "tests" / "fixtures" / "sample-repo", repo)
    (repo / ".env").write_text("")  # the fixture app references env_file: .env
    mon = repo / "codeguardian-monitoring"
    shutil.copytree(ROOT, mon, ignore=shutil.ignore_patterns("tests", ".pytest_cache", "__pycache__", ".env"))
    (mon / ".env").write_text("".join(f"{k}=test-only-value-1234567890\n" for k in (
        "GRAFANA_ADMIN_PASSWORD", "ELASTIC_PASSWORD", "KIBANA_SYSTEM_PASSWORD", "LOGSTASH_INTERNAL_PASSWORD",
        "GRAFANA_ES_PASSWORD", "ES_EXPORTER_PASSWORD", "KIBANA_ENCRYPTION_KEY", "METRICBEAT_INTERNAL_PASSWORD")))
    subprocess.run([sys.executable, str(mon / "scripts" / "discover_services.py")], check=True, capture_output=True)
    subprocess.run([sys.executable, str(mon / "scripts" / "discover_services.py"), "--apply"], check=True, capture_output=True)
    out = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=repo, check=True, capture_output=True, text=True)
    cfg = json.loads(out.stdout)
    svcs = cfg["services"]
    for s in ("prometheus", "grafana", "node-exporter", "cadvisor", "alertmanager", "elasticsearch", "logstash", "kibana",
              "filebeat", "es-setup", "kibana-setup", "elasticsearch-exporter", "metricbeat", "metricbeat-setup",
              "metricbeat-dashboards", "tempo", "otel-python-init", "orchestrator", "scanner-agent"):
        assert s in svcs, s
    # app services keep their own networks and only gain the Internet-less "monitoring" network
    assert set(svcs["scanner-agent"]["networks"]) == {"internal", "monitoring"}
    assert set(svcs["orchestrator"]["networks"]) == {"public", "internal", "egress", "monitoring"}
    assert cfg["networks"]["monitoring"]["internal"] is True and cfg["networks"]["internal"]["internal"] is True
    assert {"default", "monitoring"} <= set(svcs["prometheus"]["networks"])
    assert svcs["code-validation-agent"]["restart"] == "always"  # existing policy preserved
    assert svcs["orchestrator"]["environment"]["CG_SERVICE_NAME"] == "orchestrator"
    assert svcs["orchestrator"]["environment"]["LOG_LEVEL"] == "INFO"  # existing env preserved
    targets = json.loads((mon / "prometheus" / "targets" / "app-services.json").read_text())
    assert {t["labels"]["service"] for t in targets} == {"orchestrator", "scanner-agent", "code-validation-agent", "static-analysis-mcp"}
    assert next(t for t in targets if t["labels"]["service"] == "scanner-agent")["targets"] == ["scanner-agent:8001"]
    assert "postgres" not in json.dumps(targets)


@pytest.mark.skipif(not shutil.which("docker"), reason="docker CLI not installed")
def test_tracing_override_keeps_pythonpath_and_merges(tmp_path, monkeypatch):
    """Tracing branch of the generator (image inspection patched - no Docker daemon needed)."""
    import sys
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "tests" / "fixtures" / "sample-repo", repo)
    (repo / ".env").write_text("")
    mon = repo / "codeguardian-monitoring"
    shutil.copytree(ROOT, mon, ignore=shutil.ignore_patterns("tests", ".pytest_cache", "__pycache__", ".env"))
    (mon / ".env").write_text("".join(f"{k}=test-only-value-1234567890\n" for k in (
        "GRAFANA_ADMIN_PASSWORD", "ELASTIC_PASSWORD", "KIBANA_SYSTEM_PASSWORD", "LOGSTASH_INTERNAL_PASSWORD",
        "GRAFANA_ES_PASSWORD", "ES_EXPORTER_PASSWORD", "KIBANA_ENCRYPTION_KEY", "METRICBEAT_INTERNAL_PASSWORD")))
    subprocess.run([sys.executable, str(mon / "scripts" / "discover_services.py")], check=True, capture_output=True)
    sys.path.insert(0, str(mon / "scripts"))
    import importlib
    d = importlib.import_module("discover_services")
    monkeypatch.setattr(d, "image_config", lambda project, name, svc: (
        {"Env": ["NGINX_VERSION=1"], "Cmd": ["nginx"]} if name == "web" else
        {"Env": ["PYTHON_VERSION=3.12.8", "PYTHONPATH=/app/packages"], "Cmd": ["uvicorn", "main:app"]}))
    inv = yaml.safe_load((mon / "config" / "services.yml").read_text())
    ov, report = d.build_override(d.load_compose(repo / "docker-compose.yml"), inv, "codeguardian-monitoring", False)
    (repo / "docker-compose.override.yml").write_text(yaml.safe_dump(ov, sort_keys=False))
    cfg = json.loads(subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=repo, check=True,
                                    capture_output=True, text=True).stdout)
    orch = cfg["services"]["orchestrator"]
    assert orch["environment"]["PYTHONPATH"] == "/otel-boot:/app/packages"
    assert orch["environment"]["OTEL_SERVICE_NAME"] == "orchestrator"
    assert orch["environment"]["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] == "http://tempo:4318/v1/traces"
    assert orch["environment"]["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"
    assert {"otel-python-init", "tempo", "scanner-agent"} <= set(orch["depends_on"])
    assert {(v["source"], v["target"], v.get("read_only")) for v in orch["volumes"]} >= {("otel_python", "/otel", True)}
    assert "PYTHONPATH" not in (cfg["services"]["postgres"].get("environment") or {})


def test_llm_pricing_rules_generator(tmp_path):
    import sys
    work = tmp_path / "m"
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (work / "config" / "llm-pricing.json").write_text(json.dumps(
        {"currency": "USD", "deployments": {"gpt-4.1": {"prompt_per_1k": 0.5, "completion_per_1k": 1.5},
                                            "bad name!": {"prompt_per_1k": 1, "completion_per_1k": 1},
                                            "unpriced": {"prompt_per_1k": None, "completion_per_1k": None}}}))
    subprocess.run([sys.executable, str(work / "scripts" / "build_llm_pricing_rules.py")], check=True, capture_output=True)
    rules = yaml.safe_load((work / "prometheus" / "rules" / "llm-pricing.yml").read_text())["groups"][0]["rules"]
    for r in rules:
        promql_parser.parse(r["expr"])
    prices = [r["expr"] for r in rules if r["record"] == "cg:llm_price_per_token"]
    assert len(prices) == 2 and any("0.0005" in p for p in prices) and any("0.0015" in p for p in prices)
    assert any(r["record"] == "cg:llm_cost:rate5m" for r in rules)


@pytest.mark.skipif(not shutil.which("ruby"), reason="ruby not installed")
def test_logstash_ruby_field_mapping(tmp_path):
    """Run the real Ruby code from the Logstash pipeline against sample log shapes."""
    conf = (ROOT / "elk" / "logstash" / "pipeline" / "codeguardian.conf").read_text()
    code = re.search(r"ruby \{\s*code => '(.*?)'\s*\}", conf, re.S).group(1)
    (tmp_path / "code.rb").write_text(code)
    (tmp_path / "t.rb").write_text('''
require "json"
class Event
  def initialize(h); @h = h; end
  def path(p); x = p.scan(/\\[([^\\]]+)\\]/).flatten; x.empty? ? [p] : x; end
  def get(p); path(p).reduce(@h) { |a, k| a.is_a?(Hash) ? a[k] : nil }; end
  def set(p, v); k = path(p); l = k.pop; t = k.reduce(@h) { |a, x| a[x] ||= {} }; t[l] = v; end
  def remove(p); k = path(p); l = k.pop; t = k.reduce(@h) { |a, x| a[x] || {} }; t.delete(l); end
  def to_h; @h; end
end
code = File.read(ARGV[0])
out = JSON.parse(STDIN.read).map do |app|
  event = Event.new({"@metadata" => {"app" => app}, "message" => "raw"})
  eval(code)
  h = event.to_h.reject { |k, _| k == "@metadata" }
  h["_ts"] = event.get("[@metadata][app_ts]")
  h
end
puts JSON.generate(out)
''')
    samples = [
        {"level": "ERROR", "service": "scanner-agent", "trace_id": "abc", "scan_id": "s1", "task_id": "t9", "skill": "scan",
         "message": "skill scan failed", "exc_info": "Traceback...", "timestamp": "2026-12-17T10:00:00Z",
         "otelTraceID": "4bf92f", "route": "/tasks", "duration_ms": "12.5"},
        {"levelname": "WARNING", "name": "codeguardian.a2a", "msg": "slow"},
        {"weird": [1, 2]},
    ]
    res = subprocess.run(["ruby", str(tmp_path / "t.rb"), str(tmp_path / "code.rb")], input=json.dumps(samples),
                         capture_output=True, text=True, check=True)
    a, b, c = json.loads(res.stdout)
    assert a["log"]["level"] == "ERROR" and a["service"]["name"] == "scanner-agent"
    assert a["trace"] == {"id": "abc", "otel_id": "4bf92f"}
    assert a["cg"]["scan_id"] == "s1" and a["cg"]["task_id"] == "t9" and a["cg"]["skill"] == "scan"
    assert a["cg"]["duration_ms"] == 12.5 and a["cg"]["extra"] == {"route": "/tasks"}
    assert a["error"]["stack_trace"] == "Traceback..." and a["message"] == "skill scan failed"
    assert a["_ts"] == "2026-12-17T10:00:00Z"
    assert b["log"] == {"level": "WARNING", "logger": "codeguardian.a2a"} and b["message"] == "slow"
    assert c["cg"]["extra"] == {"weird": [1, 2]} and c["message"] == "raw"


def test_metricbeat_config():
    mb = yaml.safe_load((ROOT / "elk" / "metricbeat" / "metricbeat.yml").read_text())
    modules = {m["module"] for m in mb["metricbeat.modules"]}
    assert modules == {"system", "docker"}
    docker = next(m for m in mb["metricbeat.modules"] if m["module"] == "docker")
    assert {"container", "cpu", "memory", "network", "healthcheck"} <= set(docker["metricsets"])
    assert mb["setup.template.settings"]["index.number_of_replicas"] == 0
    assert "${MB_ES_PASSWORD}" in mb["output.elasticsearch"]["password"]
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    m = compose["services"]["metricbeat"]
    assert m["network_mode"] == "host" and "/proc:/hostfs/proc:ro" in m["volumes"]
    assert compose["services"]["elasticsearch"]["ports"] == ["127.0.0.1:${ES_PORT:-9200}:9200"]
