"""Grafana dashboard JSON validation: structure, datasources, PromQL syntax and metric names."""
import json
import re
from pathlib import Path

import promql_parser
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
DASH_FILES = sorted((ROOT / "grafana" / "dashboards").rglob("*.json"))
CUSTOM = [p for p in DASH_FILES if p.parent.name == "codeguardian"]
METRICS_SRC = (ROOT / "instrumentation" / "cg_monitoring" / "metrics.py").read_text()
DEFINED = set(re.findall(r'"(cg_[a-z0-9_]+)"', METRICS_SRC))
DS_UIDS = {d["uid"] for d in yaml.safe_load((ROOT / "grafana" / "provisioning" / "datasources" / "datasources.yml").read_text())["datasources"]}
GRAFANA_VARS = {"$__rate_interval": "1m", "$__range": "1h", "$__interval": "1m", "$window": "1h",
                "$service": ".*", "$agent": ".*", "$mode": ".*", "$container": ".*", "$deployment": ".*", "$logquery": "*",
                "${ds_prometheus}": "", "$job": "node", "$node": "x", "$nodename": "x", "$search": ""}


def panels(d):
    for p in d["panels"]:
        yield p
        yield from p.get("panels", [])


def substitute(expr):
    for k, v in sorted(GRAFANA_VARS.items(), key=lambda kv: -len(kv[0])):
        expr = expr.replace(k, v)
    return expr


def test_expected_dashboards_exist():
    names = {p.name for p in DASH_FILES}
    for n in ("home.json", "platform-health.json", "docker-containers.json", "agent-performance.json",
              "llm-usage.json", "errors-and-logs.json", "node-exporter-full.json"):
        assert n in names


def test_uids_unique():
    uids = [json.loads(p.read_text())["uid"] for p in DASH_FILES]
    assert len(uids) == len(set(uids))


@pytest.mark.parametrize("path", CUSTOM, ids=lambda p: p.name)
def test_custom_dashboard_structure(path):
    d = json.loads(path.read_text())
    assert d["refresh"] == "10s" and "codeguardian" in d["tags"]
    ids = [p["id"] for p in panels(d)]
    assert len(ids) == len(set(ids))
    for p in panels(d):
        g = p["gridPos"]
        assert 0 <= g["x"] and g["x"] + g["w"] <= 24, (p["title"], g)
        if p["type"] in ("row", "text"):
            continue
        assert p["datasource"]["uid"] in DS_UIDS, p["title"]
        if p["datasource"]["uid"] == "elasticsearch":
            for t in p["targets"]:
                assert t["metrics"] and "query" in t, p["title"]
        assert p["targets"], p["title"]
        for t in p["targets"]:
            assert t["datasource"]["uid"] in DS_UIDS


@pytest.mark.parametrize("path", CUSTOM, ids=lambda p: p.name)
def test_custom_dashboard_promql_valid_and_metrics_defined(path):
    d = json.loads(path.read_text())
    queries = [(p["title"], t["expr"]) for p in panels(d) for t in p.get("targets", []) if t["datasource"]["uid"] == "prometheus"]
    # ES Lucene queries: only check the fields they use exist in the index template
    tpl = (ROOT / "elk" / "setup" / "index-template.json").read_text()
    for p in panels(d):
        for t in p.get("targets", []):
            if t["datasource"]["uid"] == "elasticsearch":
                for field in re.findall(r"([a-z_]+(?:\.[a-z_]+)+):", t["query"]):
                    assert field.split(".")[-1] in tpl, (p["title"], field)
    queries += [(v["name"], v["query"]) for v in d["templating"]["list"] if v["type"] == "query"]
    queries += [(a["name"], a["expr"]) for a in d["annotations"]["list"] if "expr" in a]
    assert queries
    for title, expr in queries:
        expr = substitute(expr)
        if expr.startswith("label_values("):
            inner = re.match(r"label_values\((.*),\s*\w+\)$", expr).group(1)
            promql_parser.parse(inner)
            continue
        try:
            promql_parser.parse(expr)
        except Exception as exc:  # pragma: no cover - shows which panel failed
            raise AssertionError(f"{path.name} / {title}: {exc}\n{expr}")
        for name in re.findall(r"\b(cg_[a-z0-9_]+)\b", expr):
            base = re.sub(r"_(bucket|count|sum|total)$", "", name)
            assert name in DEFINED or base in DEFINED, f"{path.name}/{title}: unknown metric {name}"


def test_home_dashboard_is_default_and_links_all():
    home = json.loads((ROOT / "grafana" / "dashboards" / "codeguardian" / "home.json").read_text())
    md = next(p for p in home["panels"] if p["type"] == "text")["options"]["content"]
    for uid in ("cg-platform-health", "rYdddlPWk", "cg-docker-containers", "cg-agent-performance", "cg-llm-usage", "cg-errors-logs"):
        assert f"/d/{uid}" in md
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH: /var/lib/grafana/dashboards/codeguardian/home.json" in compose


def test_node_exporter_full_compatible_with_our_jobs():
    d = json.loads((ROOT / "grafana" / "dashboards" / "infrastructure" / "node-exporter-full.json").read_text())
    exprs = " ".join(t.get("expr", "") for p in panels(d) for t in p.get("targets", []))
    # metric names used by the community dashboard that node_exporter >= 1.x exposes
    for m in ("node_cpu_seconds_total", "node_memory_MemAvailable_bytes", "node_network_receive_bytes_total",
              "node_filesystem_avail_bytes", "node_load1"):
        assert m in exprs
    assert "codeguardian" in d["tags"]
    job_var = next(v for v in d["templating"]["list"] if v["name"] == "job")
    assert "node_uname_info" in json.dumps(job_var)


def test_no_static_numbers_in_custom_panels():
    """Every non-text panel must be backed by a query; text panels contain no metric values."""
    for path in CUSTOM:
        d = json.loads(path.read_text())
        for p in panels(d):
            if p["type"] == "text":
                assert not re.search(r"\b\d+(\.\d+)?\s?(%|ms|MB|GB)\b", p["options"]["content"]), path.name
