#!/usr/bin/env python3
"""Generate the CodeGuardian Grafana dashboards (JSON) from code.

Why generated: one place defines colours, thresholds, units, variables and links,
so all custom dashboards stay consistent. The JSON output is committed in
grafana/dashboards/ and is what Grafana provisions - you do NOT need to run this
script to deploy. Run it only after changing a panel here:

    python3 scripts/build_dashboards.py

Every panel queries Prometheus (or Elasticsearch for log panels). No static numbers.
Community dashboard used as-is: grafana/dashboards/infrastructure/node-exporter-full.json
(Node Exporter Full, rfmoz/grafana-dashboards, Apache-2.0) - this script only adds a tag
and the refresh interval to it.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "grafana" / "dashboards" / "codeguardian"
INFRA = ROOT / "grafana" / "dashboards" / "infrastructure" / "node-exporter-full.json"

PROM = {"type": "prometheus", "uid": "prometheus"}
ES = {"type": "elasticsearch", "uid": "elasticsearch"}
KIBANA_URL = "http://localhost:5601"   # through the SSH tunnel (see README)

GREEN, AMBER, RED, BLUE, PURPLE = "green", "orange", "red", "blue", "purple"
NET_FILTER = 'device!~"lo|veth.*|docker.*|br-.*|virbr.*|cni.*|flannel.*"'
FS_FILTER = 'fstype!~"tmpfs|overlay|squashfs|ramfs|nsfs|fuse.*",mountpoint="/"'
APP = 'job="codeguardian-apps"'


# =============================================================================
# Building blocks
# =============================================================================
def steps(*pairs):
    """steps(GREEN, (AMBER, 70), (RED, 90)) -> threshold steps."""
    out = [{"color": pairs[0], "value": None}]
    for color, value in pairs[1:]:
        out.append({"color": color, "value": value})
    return {"mode": "absolute", "steps": out}


PCT_STEPS = steps(GREEN, (AMBER, 70), (RED, 85))
GOOD_HIGH = steps(RED, (AMBER, 0.9), (GREEN, 0.99))  # ratios where higher is better


def tgt(expr, legend="", ref="A", instant=False, fmt="time_series", ds=PROM, hide=False):
    t = {"refId": ref, "datasource": ds, "expr": expr, "legendFormat": legend or "__auto",
         "range": not instant, "instant": instant, "format": fmt, "editorMode": "code"}
    if hide:
        t["hide"] = True
    return t


def base(ptype, title, targets, unit=None, desc="", thresholds=None, mappings=None, decimals=None,
         vmin=None, vmax=None, color_mode="thresholds", overrides=None, custom=None, options=None,
         transformations=None, ds=PROM, no_value=None):
    defaults = {"color": {"mode": color_mode}, "thresholds": thresholds or steps(GREEN), "mappings": mappings or []}
    if unit:
        defaults["unit"] = unit
    if decimals is not None:
        defaults["decimals"] = decimals
    if vmin is not None:
        defaults["min"] = vmin
    if vmax is not None:
        defaults["max"] = vmax
    if custom:
        defaults["custom"] = custom
    if no_value is not None:
        defaults["noValue"] = no_value
    p = {"type": ptype, "title": title, "description": desc, "datasource": ds, "targets": targets,
         "fieldConfig": {"defaults": defaults, "overrides": overrides or []}, "options": options or {}}
    if transformations:
        p["transformations"] = transformations
    return p


def stat(title, expr, unit="short", desc="", thresholds=None, mappings=None, decimals=None, graph=False,
         color="background", legend="", no_value="0", text_mode="auto", instant=True):
    return base("stat", title, [tgt(expr, legend, instant=instant)], unit, desc, thresholds, mappings, decimals,
                no_value=no_value,
                options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                         "colorMode": color, "graphMode": "area" if graph else "none", "justifyMode": "center",
                         "textMode": text_mode, "orientation": "auto", "wideLayout": True, "showPercentChange": False})


def gauge(title, expr, unit="percent", desc="", thresholds=PCT_STEPS, vmin=0, vmax=100, decimals=1):
    return base("gauge", title, [tgt(expr, instant=True)], unit, desc, thresholds, decimals=decimals, vmin=vmin, vmax=vmax,
                options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                         "showThresholdMarkers": True, "showThresholdLabels": False, "orientation": "auto",
                         "minVizHeight": 75, "minVizWidth": 75, "sizing": "auto"})


def ts(title, targets, unit="short", desc="", stack=False, fill=15, overrides=None, thresholds=None,
       threshold_style="off", vmin=None, vmax=None, decimals=None, legend_calcs=("mean", "max", "lastNotNull"),
       draw="line", color_mode="palette-classic"):
    custom = {"drawStyle": draw, "lineInterpolation": "smooth", "lineWidth": 2, "fillOpacity": fill,
              "gradientMode": "opacity", "showPoints": "never", "spanNulls": True, "axisBorderShow": False,
              "stacking": {"mode": "normal" if stack else "none", "group": "A"},
              "thresholdsStyle": {"mode": threshold_style}, "barAlignment": 0, "axisPlacement": "auto"}
    return base("timeseries", title, targets, unit, desc, thresholds or steps(GREEN), decimals=decimals, vmin=vmin,
                vmax=vmax, color_mode=color_mode, overrides=overrides, custom=custom,
                options={"legend": {"displayMode": "table", "placement": "bottom", "showLegend": True,
                                    "calcs": list(legend_calcs)},
                         "tooltip": {"mode": "multi", "sort": "desc"}})


def bargauge(title, expr, unit="short", desc="", thresholds=None, legend="", vmax=None, decimals=None,
             display="gradient", color_mode="thresholds"):
    return base("bargauge", title, [tgt(expr, legend, instant=True)], unit, desc, thresholds or steps(BLUE),
                decimals=decimals, vmin=0, vmax=vmax, color_mode=color_mode,
                options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                         "orientation": "horizontal", "displayMode": display, "showUnfilled": True,
                         "valueMode": "color", "namePlacement": "auto", "sizing": "auto", "minVizHeight": 16,
                         "maxVizHeight": 300})


def table(title, targets, desc="", rename=None, hide=("Time",), overrides=None, unit=None, sort_by=None,
          merge=True, thresholds=None, mappings=None):
    transformations = []
    if merge and len(targets) > 1:
        transformations.append({"id": "merge", "options": {}})
    excl = {h: True for h in hide}
    transformations.append({"id": "organize", "options": {"excludeByName": excl, "renameByName": rename or {},
                                                           "indexByName": {}}})
    opts = {"showHeader": True, "cellHeight": "sm", "footer": {"show": False, "reducer": ["sum"], "fields": ""}}
    if sort_by:
        opts["sortBy"] = [{"displayName": sort_by, "desc": True}]
    return base("table", title, targets, unit, desc, thresholds, mappings, overrides=overrides,
                custom={"align": "auto", "cellOptions": {"type": "auto"}, "inspect": False, "filterable": True},
                options=opts, transformations=transformations)


def heatmap(title, expr, desc="", unit="s"):
    return base("heatmap", title, [tgt(expr, "{{le}}", fmt="heatmap")], unit, desc,
                options={"calculate": False, "cellGap": 1, "color": {"mode": "scheme", "scheme": "Oranges",
                                                                      "steps": 64, "exponent": 0.5, "fill": "dark-orange",
                                                                      "scale": "exponential", "reverse": False},
                         "yAxis": {"axisPlacement": "left", "unit": unit}, "rowsFrame": {"layout": "auto"},
                         "tooltip": {"mode": "single", "yHistogram": True, "showColorScale": True},
                         "legend": {"show": True}, "exemplars": {"color": "rgba(255,0,255,0.7)"},
                         "filterValues": {"le": 1e-9}, "cellValues": {"unit": "short"}})


def piechart(title, expr, legend, desc="", unit="short"):
    return base("piechart", title, [tgt(expr, legend, instant=True)], unit, desc, color_mode="palette-classic",
                options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                         "pieType": "donut", "displayLabels": ["name", "percent"],
                         "legend": {"displayMode": "table", "placement": "right", "showLegend": True,
                                    "values": ["value", "percent"]},
                         "tooltip": {"mode": "single", "sort": "none"}})


def state_timeline(title, expr, legend, desc=""):
    return base("state-timeline", title, [tgt(expr, legend)], None, desc, steps(RED, (GREEN, 1)),
                mappings=[{"type": "value", "options": {"0": {"text": "DOWN", "color": RED, "index": 0},
                                                         "1": {"text": "UP", "color": GREEN, "index": 1}}}],
                custom={"fillOpacity": 80, "lineWidth": 0, "spanNulls": False},
                options={"showValue": "auto", "rowHeight": 0.85, "mergeValues": True, "alignValue": "left",
                         "legend": {"showLegend": False}, "tooltip": {"mode": "single"}})


def text(title, content, transparent=True):
    p = {"type": "text", "title": title, "options": {"mode": "markdown", "content": content,
                                                     "code": {"language": "plaintext", "showLineNumbers": False}}}
    p["transparent"] = transparent
    return p


def es_target(query, metrics, bucket_aggs, ref="A", alias=""):
    return {"refId": ref, "datasource": ES, "query": query, "alias": alias, "metrics": metrics,
            "bucketAggs": bucket_aggs, "timeField": "@timestamp"}


def logs(title, query, desc=""):
    """Grafana logs panel backed by Elasticsearch (Lucene query)."""
    return {"type": "logs", "title": title, "description": desc, "datasource": ES,
            "targets": [es_target(query, [{"id": "1", "type": "logs", "settings": {"limit": "500"}}], [])],
            "options": {"showTime": True, "showLabels": False, "showCommonLabels": False, "wrapLogMessage": True,
                        "prettifyLogMessage": False, "enableLogDetails": True, "dedupStrategy": "none",
                        "sortOrder": "Descending", "enableInfiniteScrolling": True}}


def es_count_by(field, query, size=10):
    return es_target(query, [{"id": "1", "type": "count"}],
                     [{"id": "2", "type": "terms", "field": field,
                       "settings": {"size": str(size), "order": "desc", "orderBy": "_count", "min_doc_count": "1"}},
                      {"id": "3", "type": "date_histogram", "field": "@timestamp",
                       "settings": {"interval": "auto", "min_doc_count": "0", "trimEdges": "0"}}])


UPDOWN = [{"type": "value", "options": {"0": {"text": "DOWN", "color": RED, "index": 0},
                                         "1": {"text": "UP", "color": GREEN, "index": 1}}}]


def color_cell(field, mode="color-background"):
    return {"matcher": {"id": "byName", "options": field},
            "properties": [{"id": "custom.cellOptions", "value": {"type": mode, "mode": "basic"}}]}


def field_prop(field, **props):
    return {"matcher": {"id": "byName", "options": field},
            "properties": [{"id": k.replace("__", "."), "value": v} for k, v in props.items()]}


def series_color(regex, color, negative=False):
    props = [{"id": "color", "value": {"mode": "fixed", "fixedColor": color}}]
    if negative:
        props.append({"id": "custom.transform", "value": "negative-Y"})
    return {"matcher": {"id": "byRegexp", "options": regex}, "properties": props}


# =============================================================================
# Layout + dashboard
# =============================================================================
class Layout:
    def __init__(self):
        self.panels, self.x, self.y, self.row_h, self.next_id = [], 0, 0, 0, 1

    def row(self, title, collapsed=False):
        self.newline()
        self.panels.append({"type": "row", "title": title, "collapsed": collapsed, "id": self.next_id,
                            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}, "panels": []})
        self.next_id += 1
        self.y += 1

    def newline(self):
        if self.x:
            self.y += self.row_h
            self.x, self.row_h = 0, 0

    def add(self, panel, w, h):
        if self.x + w > 24:
            self.newline()
        panel["id"] = self.next_id
        panel["gridPos"] = {"h": h, "w": w, "x": self.x, "y": self.y}
        self.next_id += 1
        self.panels.append(panel)
        self.x += w
        self.row_h = max(self.row_h, h)
        return panel


def var_query(name, label, query, multi=True, include_all=True, hide=0):
    return {"name": name, "label": label, "type": "query", "datasource": PROM, "query": query, "definition": query,
            "refresh": 2, "includeAll": include_all, "multi": multi, "allValue": ".*" if include_all else None,
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]} if include_all else {},
            "sort": 1, "regex": "", "hide": hide, "options": [], "skipUrlSync": False}


def var_interval():
    return {"name": "window", "label": "Window", "type": "custom", "query": "5m,15m,1h,6h,24h",
            "current": {"selected": True, "text": "1h", "value": "1h"}, "includeAll": False, "multi": False,
            "options": [{"selected": v == "1h", "text": v, "value": v} for v in ["5m", "15m", "1h", "6h", "24h"]],
            "hide": 0, "skipUrlSync": False,
            "description": "Window used by 'last N' totals and percentiles."}


LINKS = [
    {"type": "dashboards", "tags": ["codeguardian"], "asDropdown": False, "includeVars": False, "keepTime": True,
     "title": "CodeGuardian dashboards", "icon": "external link", "targetBlank": False, "tooltip": ""},
]


def dashboard(uid, title, layout, variables=(), tags=(), desc="", time_from="now-6h", refresh="10s"):
    return {
        "uid": uid, "title": title, "description": desc, "tags": ["codeguardian", *tags],
        "editable": True, "graphTooltip": 1, "timezone": "browser", "schemaVersion": 41, "version": 1,
        "refresh": refresh, "time": {"from": time_from, "to": "now"}, "fiscalYearStartMonth": 0, "liveNow": False,
        "timepicker": {"refresh_intervals": ["5s", "10s", "30s", "1m", "5m", "15m"]},
        "templating": {"list": list(variables)},
        "annotations": {"list": [
            {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
             "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
            {"name": "Critical alerts", "datasource": PROM, "enable": True, "iconColor": RED,
             "expr": 'ALERTS{alertstate="firing",severity="critical"}', "step": "60s",
             "titleFormat": "{{alertname}}", "textFormat": "{{service}}{{agent}}{{name}}",
             "tagKeys": "severity,category", "useValueForTime": False}]},
        "links": LINKS, "panels": layout.panels,
    }


# =============================================================================
# Shared expressions
# =============================================================================
CPU = '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval])))'
MEM = '100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))'
DISK = f'100 * (1 - sum(node_filesystem_avail_bytes{{{FS_FILTER}}}) / sum(node_filesystem_size_bytes{{{FS_FILTER}}}))'
NET_IN = f'sum(rate(node_network_receive_bytes_total{{{NET_FILTER}}}[$__rate_interval]))'
NET_OUT = f'sum(rate(node_network_transmit_bytes_total{{{NET_FILTER}}}[$__rate_interval]))'
RUNNING = 'count(time() - container_last_seen{name!=""} < 60) or vector(0)'
STOPPED = ('count((time() - max by (name) (max_over_time(container_last_seen{name!="",name!="cg-cpu-demo",compose_service!~".+-setup|.+-dashboards|otel-python-init"}[1h]))) > 60) or vector(0)')
NETWORK_OVERRIDES = [series_color("(?i).*inbound.*|.*receive.*|.*rx.*", GREEN),
                     series_color("(?i).*outbound.*|.*transmit.*|.*tx.*", BLUE, negative=True)]

STATUS_MAP = [{"type": "range", "options": {"from": 0.999, "to": 1.0, "result": {"text": "HEALTHY", "color": GREEN, "index": 0}}},
              {"type": "range", "options": {"from": 0.5, "to": 0.999, "result": {"text": "DEGRADED", "color": AMBER, "index": 1}}},
              {"type": "range", "options": {"from": 0, "to": 0.5, "result": {"text": "DOWN", "color": RED, "index": 2}}}]


# =============================================================================
# 2. Docker containers
# =============================================================================
def docker_containers():
    L = Layout()
    C = 'name=~"$container"'
    L.row("Overview")
    L.add(stat("Running containers", RUNNING, thresholds=steps(BLUE)), 4, 4)
    L.add(stat("Stopped / failed (1h)", STOPPED, thresholds=steps(GREEN, (RED, 1))), 4, 4)
    L.add(stat("Total container CPU", f'sum(rate(container_cpu_usage_seconds_total{{{C}}}[$__rate_interval])) * 100', "percent",
               desc="Sum over selected containers, % of ONE core.", graph=True, thresholds=steps(BLUE)), 4, 4)
    L.add(stat("Total container memory", f'sum(container_memory_working_set_bytes{{{C}}})', "bytes", graph=True,
               thresholds=steps(BLUE)), 4, 4)
    L.add(stat("Containers RX", f'sum(rate(container_network_receive_bytes_total{{{C}}}[$__rate_interval]))', "Bps", graph=True,
               thresholds=steps(GREEN)), 4, 4)
    L.add(stat("Containers TX", f'sum(rate(container_network_transmit_bytes_total{{{C}}}[$__rate_interval]))', "Bps", graph=True,
               thresholds=steps(BLUE)), 4, 4)

    L.row("CPU")
    L.add(ts("CPU usage per container (% of one core)", [tgt(f'sum by (name) (rate(container_cpu_usage_seconds_total{{{C}}}[$__rate_interval])) * 100', "{{name}}")],
             "percent"), 16, 8)
    L.add(bargauge("CPU now (% of one core)", f'sort_desc(sum by (name) (rate(container_cpu_usage_seconds_total{{{C}}}[2m])) * 100)',
                   "percent", legend="{{name}}", thresholds=steps(GREEN, (AMBER, 70), (RED, 90)), decimals=1), 8, 8)
    L.add(ts("CPU throttling", [tgt(f'sum by (name) (rate(container_cpu_cfs_throttled_seconds_total{{{C}}}[$__rate_interval]))', "{{name}}")],
             "s", desc="Seconds per second the container was throttled by its CPU limit (0 if no limit)."), 24, 6)

    L.row("Memory")
    L.add(ts("Memory working set per container", [tgt(f'sum by (name) (container_memory_working_set_bytes{{{C}}})', "{{name}}")],
             "bytes"), 16, 8)
    L.add(bargauge("Memory % of limit", f'sort_desc(100 * sum by (name) (container_memory_working_set_bytes{{{C}}}) / sum by (name) (container_spec_memory_limit_bytes{{{C}}} > 0))',
                   "percent", legend="{{name}}", thresholds=PCT_STEPS, vmax=100, decimals=1), 8, 8)

    L.row("Network (inbound vs outbound)")
    L.add(ts("Network RECEIVED per container (inbound)", [tgt(f'sum by (name) (rate(container_network_receive_bytes_total{{{C}}}[$__rate_interval]))', "{{name}}")],
             "Bps"), 12, 8)
    L.add(ts("Network TRANSMITTED per container (outbound)", [tgt(f'sum by (name) (rate(container_network_transmit_bytes_total{{{C}}}[$__rate_interval]))', "{{name}}")],
             "Bps"), 12, 8)
    L.add(table("Network totals over range", [
        tgt(f'sum by (name) (increase(container_network_receive_bytes_total{{{C}}}[$__range]))', ref="A", instant=True, fmt="table"),
        tgt(f'sum by (name) (increase(container_network_transmit_bytes_total{{{C}}}[$__range]))', ref="B", instant=True, fmt="table"),
        tgt(f'sum by (name) (increase(container_network_receive_errors_total{{{C}}}[$__range]) + increase(container_network_transmit_errors_total{{{C}}}[$__range]))', ref="C", instant=True, fmt="table")],
        rename={"name": "Container", "Value #A": "Inbound", "Value #B": "Outbound", "Value #C": "Errors"},
        overrides=[field_prop("Inbound", unit="bytes"), field_prop("Outbound", unit="bytes"), field_prop("Errors", decimals=0)],
        sort_by="Inbound"), 24, 7)

    L.row("Disk & lifecycle")
    L.add(ts("Filesystem reads / writes", [
        tgt(f'sum by (name) (rate(container_fs_reads_bytes_total{{{C}}}[$__rate_interval]))', "read {{name}}"),
        tgt(f'sum by (name) (rate(container_fs_writes_bytes_total{{{C}}}[$__rate_interval]))', "write {{name}}", "B")], "Bps"), 12, 8)
    L.add(table("Uptime, restarts, OOM", [
        tgt(f'time() - max by (name, image) (container_start_time_seconds{{{C}}})', ref="A", instant=True, fmt="table"),
        tgt(f'sum by (name) (changes(container_start_time_seconds{{{C}}}[$__range]))', ref="B", instant=True, fmt="table"),
        tgt(f'sum by (name) (increase(container_oom_events_total{{{C}}}[$__range]))', ref="C", instant=True, fmt="table")],
        rename={"name": "Container", "image": "Image", "Value #A": "Uptime", "Value #B": "Restarts", "Value #C": "OOM kills"},
        overrides=[field_prop("Uptime", unit="s", decimals=0),
                   field_prop("Restarts", decimals=0, thresholds=steps(GREEN, (AMBER, 1), (RED, 3))), color_cell("Restarts", "color-text"),
                   field_prop("OOM kills", decimals=0, thresholds=steps(GREEN, (RED, 1))), color_cell("OOM kills", "color-text")]), 12, 8)
    return dashboard("cg-docker-containers", "CodeGuardian AI — Docker Containers", L,
                     [var_query("container", "Container", 'label_values(container_last_seen{name!=""}, name)')],
                     tags=("containers",), desc="Per-container CPU, memory, network, disk and lifecycle from cAdvisor.")


# ---- metric names exposed by the CodeGuardian application itself
#      (packages/shared/codeguardian_shared/service.py and a2a.py)
HTTP_TOTAL = "codeguardian_http_requests_total"          # labels: service, method, endpoint, status
HTTP_DUR = "codeguardian_http_request_duration_seconds"   # labels: service, method, endpoint
HTTP_INFLIGHT = "codeguardian_http_requests_in_progress"  # labels: service
TASKS = "codeguardian_agent_tasks_total"                  # labels: agent, skill, state (completed|failed)
TASK_DUR = "codeguardian_agent_task_duration_seconds"     # labels: agent, skill
TASKS_INFLIGHT = "codeguardian_agent_tasks_in_progress"   # labels: agent, skill
# ---- trace-derived metrics (Tempo metrics-generator) and LLM metrics (OpenTelemetry OpenAI instrumentation)
SPAN_CALLS = "traces_spanmetrics_calls_total"             # labels: service, span_name, span_kind, status_code
SPAN_LAT = "traces_spanmetrics_latency_bucket"
SG_REQ = "traces_service_graph_request_total"             # labels: client, server
SG_FAIL = "traces_service_graph_request_failed_total"
SG_LAT = "traces_service_graph_request_server_seconds_bucket"
TEMPO = {"type": "tempo", "uid": "tempo"}
GRAFANA_PUBLIC = "http://localhost:3000"


def tempo_target(query, ref="A", query_type="traceql", limit=20):
    return {"refId": ref, "datasource": TEMPO, "queryType": query_type, "query": query, "limit": limit,
            "tableType": "traces", "filters": []}


# =============================================================================
# 0. Home / command centre
# =============================================================================
def home():
    L = Layout()
    L.add(text("", """
<div style="display:flex;align-items:center;gap:18px;padding:4px 8px">
  <div style="font-size:34px">🛡️</div>
  <div>
    <div style="font-size:22px;font-weight:700">CodeGuardian AI &mdash; Observability Command Center</div>
    <div style="opacity:.75">Metrics (Prometheus) &middot; Logs (ELK) &middot; Traces (OpenTelemetry + Tempo) &middot; Alerts (Alertmanager &rarr; Slack)</div>
  </div>
</div>

**Dashboards:** [Platform Health](/d/cg-platform-health) &middot; [Infrastructure (VM)](/d/rYdddlPWk) &middot; [Docker Containers](/d/cg-docker-containers) &middot; [Agent Performance](/d/cg-agent-performance) &middot; [Traces](/d/cg-traces) &middot; [LLM Usage &amp; Cost](/d/cg-llm-usage) &middot; [Errors &amp; Logs](/d/cg-errors-logs) &middot; **Kibana: [logs]({KIBANA}/app/dashboards#/view/codeguardian-logs-overview) &middot; [infrastructure & containers]({KIBANA}/app/dashboards#/view/codeguardian-infrastructure)**
""".replace("{KIBANA}", KIBANA_URL)), 24, 4)

    L.row("Platform status")
    L.add(stat("Overall platform", 'avg(up)', "percentunit", mappings=STATUS_MAP, thresholds=GOOD_HIGH,
               desc="Share of ALL Prometheus targets (app services + monitoring) that are UP. 100% = HEALTHY, 50-99% = DEGRADED, <50% = DOWN.",
               no_value="NO DATA"), 4, 4)
    L.add(stat("Services", f'count(up{{{APP}}})', desc="CodeGuardian services Prometheus scrapes (config/services.yml).",
               thresholds=steps(BLUE)), 3, 4)
    L.add(stat("Healthy", f'sum(up{{{APP}}}) or vector(0)', thresholds=steps(GREEN)), 3, 4)
    L.add(stat("Unhealthy", f'count(up{{{APP}}} == 0) or vector(0)', thresholds=steps(GREEN, (RED, 1))), 3, 4)
    L.add(stat("Running containers", RUNNING, thresholds=steps(BLUE)), 3, 4)
    L.add(stat("Stopped / failed", STOPPED, desc="Containers seen in the last hour that are no longer running.",
               thresholds=steps(GREEN, (RED, 1))), 3, 4)
    L.add(stat("Firing alerts", 'count(ALERTS{alertstate="firing"}) or vector(0)', thresholds=steps(GREEN, (AMBER, 1), (RED, 3)),
               desc="Also delivered to Slack #codeguardian-alerts when configured."), 3, 4)
    L.add(stat("Restarts (range)", 'sum(changes(container_start_time_seconds{name!=""}[$__range])) or vector(0)',
               thresholds=steps(GREEN, (AMBER, 1), (RED, 5))), 2, 4)

    L.row("Ubuntu VM resources")
    L.add(gauge("CPU", CPU, desc="Alert fires above 80 % for 3 minutes."), 4, 6)
    L.add(gauge("Memory", MEM), 4, 6)
    L.add(gauge("Disk / used", DISK, thresholds=steps(GREEN, (AMBER, 75), (RED, 85))), 4, 6)
    L.add(ts("Network traffic (inbound ↑ / outbound ↓)",
             [tgt(NET_IN, "Inbound (received)"), tgt(NET_OUT, "Outbound (transmitted)", "B")], "Bps",
             desc="VM network from Node Exporter (physical interfaces only). Outbound is drawn below zero.",
             overrides=NETWORK_OVERRIDES), 12, 6)

    L.row("Application & agents")
    L.add(stat("HTTP requests/s", f'sum(rate({HTTP_TOTAL}[5m]))', "reqps", graph=True, instant=False, thresholds=steps(BLUE), decimals=2), 4, 5)
    L.add(stat("HTTP 5xx rate", f'sum(rate({HTTP_TOTAL}{{status=~"5.."}}[5m])) / sum(rate({HTTP_TOTAL}[5m]))',
               "percentunit", thresholds=steps(GREEN, (AMBER, 0.01), (RED, 0.05)), no_value="no traffic", decimals=2), 4, 5)
    L.add(stat("Agent tasks (range)", f'sum(increase({TASKS}[$__range])) or vector(0)', thresholds=steps(BLUE), decimals=0), 4, 5)
    L.add(stat("Failed agent tasks (range)", f'sum(increase({TASKS}{{state="failed"}}[$__range])) or vector(0)',
               thresholds=steps(GREEN, (RED, 1)), decimals=0), 4, 5)
    L.add(gauge("Agent task success rate", f'sum(increase({TASKS}{{state="completed"}}[$__range])) / sum(increase({TASKS}[$__range]))',
                unit="percentunit", thresholds=GOOD_HIGH, vmax=1), 4, 5)
    L.add(stat("Slowest agent (p95)",
               f'topk(1, histogram_quantile(0.95, sum by (agent, le) (rate({TASK_DUR}_bucket[$__range]))))',
               "s", legend="{{agent}}", text_mode="value_and_name", thresholds=steps(GREEN, (AMBER, 60), (RED, 300)),
               no_value="no data"), 4, 5)
    L.add(table("Agent summary (selected range)", [
        tgt(f'sum by (agent) (increase({TASKS}[$__range]))', ref="A", instant=True, fmt="table"),
        tgt(f'sum by (agent) (increase({TASKS}{{state="failed"}}[$__range])) / sum by (agent) (increase({TASKS}[$__range]))', ref="B", instant=True, fmt="table"),
        tgt(f'histogram_quantile(0.95, sum by (agent, le) (rate({TASK_DUR}_bucket[$__range])))', ref="C", instant=True, fmt="table"),
        tgt(f'sum by (agent) ({TASKS_INFLIGHT})', ref="D", instant=True, fmt="table"),
    ], rename={"agent": "Agent", "Value #A": "Tasks", "Value #B": "Failure rate", "Value #C": "p95 duration", "Value #D": "Running now"},
        overrides=[field_prop("Failure rate", unit="percentunit", decimals=1, thresholds=steps(GREEN, (AMBER, 0.05), (RED, 0.2))),
                   color_cell("Failure rate", "color-text"), field_prop("p95 duration", unit="s", decimals=2),
                   field_prop("Tasks", decimals=0), field_prop("Running now", decimals=0)], sort_by="Tasks"), 12, 8)
    L.add(table("Firing alerts", [tgt('ALERTS{alertstate="firing"}', instant=True, fmt="table")],
                desc="Live alerts evaluated by Prometheus (also routed to Alertmanager and Slack).",
                hide=("Time", "Value", "__name__", "alertstate", "job", "instance"),
                rename={"alertname": "Alert", "severity": "Severity", "category": "Category"},
                overrides=[{"matcher": {"id": "byName", "options": "Severity"},
                            "properties": [{"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
                                           {"id": "mappings", "value": [{"type": "value", "options": {
                                               "critical": {"color": RED, "index": 0}, "warning": {"color": AMBER, "index": 1}}}]}]}]),
          12, 8)

    L.row("LLM usage (real token counts from the OpenAI / Azure OpenAI SDK)")
    L.add(stat("LLM tokens (range)", 'sum(increase(gen_ai_client_token_usage_sum[$__range])) or vector(0)', thresholds=steps(PURPLE), decimals=0), 6, 4)
    L.add(stat("LLM calls (range)", 'sum(increase(gen_ai_client_operation_duration_seconds_count[$__range])) or vector(0)', thresholds=steps(BLUE), decimals=0), 6, 4)
    L.add(stat("LLM p95 latency", 'histogram_quantile(0.95, sum by (le) (rate(gen_ai_client_operation_duration_seconds_bucket[$__range])))',
               "s", thresholds=steps(GREEN, (AMBER, 10), (RED, 30)), no_value="no LLM calls", decimals=2), 6, 4)
    L.add(stat("Estimated LLM cost (range)", 'sum by (currency) (increase_cost_placeholder)', "none",
               legend="{{currency}}", text_mode="value_and_name", decimals=4, thresholds=steps(BLUE),
               desc="tokens x YOUR prices from config/llm-pricing.json. Empty until prices are set.", no_value="pricing not set"), 6, 4)
    L.panels[-1]["targets"][0]["expr"] = 'sum by (currency) (sum_over_time(cg:llm_cost:rate5m[$__range:5m]) * 300)'

    L.row("Log pipeline (ELK) & tracing")
    ES_STATUS = [{"type": "value", "options": {"2": {"text": "GREEN", "color": GREEN, "index": 0},
                                                "1": {"text": "YELLOW", "color": AMBER, "index": 1},
                                                "0": {"text": "RED", "color": RED, "index": 2}}}]
    L.add(stat("Elasticsearch",
               '2 * max(elasticsearch_cluster_health_status{color="green"}) + max(elasticsearch_cluster_health_status{color="yellow"})',
               mappings=ES_STATUS, thresholds=steps(RED, (AMBER, 1), (GREEN, 2)), no_value="NO DATA"), 3, 4)
    for svc in ("logstash", "kibana", "filebeat"):
        L.add(stat(svc.capitalize(), f'max(probe_success{{job="codeguardian-health",service="{svc}"}})', mappings=UPDOWN,
                   thresholds=steps(RED, (GREEN, 1)), no_value="NO DATA"), 3, 4)
    L.add(stat("Tempo", 'max(up{job="tempo"})', mappings=UPDOWN, thresholds=steps(RED, (GREEN, 1)), no_value="NO DATA"), 3, 4)
    L.add(stat("Log lines indexed/s", 'sum(rate(elasticsearch_indices_indexing_index_total[5m]))', "ops", thresholds=steps(BLUE),
               graph=True, instant=False, decimals=1), 3, 4)
    L.add(stat("Spans received/s", 'sum(rate(traces_spanmetrics_calls_total[5m]))', "ops", thresholds=steps(BLUE),
               graph=True, instant=False, decimals=1, no_value="no traces yet"), 6, 4)

    L.row("Service health")
    L.add(table("Service health", [
        tgt(f'up{{{APP}}}', ref="A", instant=True, fmt="table"),
        tgt('probe_success{job="codeguardian-health",tier!="monitoring"}', ref="B", instant=True, fmt="table"),
        tgt(f'sum by (service) (rate({HTTP_TOTAL}[5m]))', ref="C", instant=True, fmt="table"),
        tgt(f'sum by (service) (rate({HTTP_TOTAL}{{status=~"5.."}}[5m])) / sum by (service) (rate({HTTP_TOTAL}[5m]))', ref="D", instant=True, fmt="table"),
        tgt(f'histogram_quantile(0.95, sum by (service, le) (rate({HTTP_DUR}_bucket[5m])))', ref="E", instant=True, fmt="table"),
    ], hide=("Time", "job", "instance", "__name__", "tier"),
        rename={"service": "Service", "Value #A": "Metrics", "Value #B": "/health", "Value #C": "Req/s",
                "Value #D": "5xx rate", "Value #E": "p95 latency"},
        overrides=[field_prop("Metrics", mappings=UPDOWN), color_cell("Metrics"),
                   field_prop("/health", mappings=UPDOWN), color_cell("/health"),
                   field_prop("Req/s", unit="reqps", decimals=2),
                   field_prop("5xx rate", unit="percentunit", decimals=1, thresholds=steps(GREEN, (AMBER, 0.01), (RED, 0.05))),
                   color_cell("5xx rate", "color-text"),
                   field_prop("p95 latency", unit="s", decimals=3, thresholds=steps(GREEN, (AMBER, 1), (RED, 5))),
                   color_cell("p95 latency", "color-text")]), 24, 9)
    return dashboard("cg-home", "CodeGuardian AI — Command Center", L, tags=("home",), time_from="now-24h",
                     desc="Landing page: platform status, VM resources, agents, LLM, logs, traces and alerts.")


# =============================================================================
# 1. Platform health
# =============================================================================
def platform_health():
    L = Layout()
    S = 'service=~"$service"'
    L.row("Availability")
    L.add(stat("Platform", 'avg(up)', "percentunit", mappings=STATUS_MAP, thresholds=GOOD_HIGH, no_value="NO DATA"), 4, 4)
    L.add(stat("Total services", f'count(up{{{APP},{S}}})', thresholds=steps(BLUE)), 4, 4)
    L.add(stat("Healthy services", f'sum(up{{{APP},{S}}}) or vector(0)', thresholds=steps(GREEN)), 4, 4)
    L.add(stat("Unhealthy services", f'count(up{{{APP},{S}}} == 0) or vector(0)', thresholds=steps(GREEN, (RED, 1))), 4, 4)
    L.add(stat("Health probes passing", f'sum(probe_success{{job="codeguardian-health",tier!="monitoring",{S}}}) / count(probe_success{{job="codeguardian-health",tier!="monitoring",{S}}})',
               "percentunit", thresholds=GOOD_HIGH, no_value="no probes"), 4, 4)
    L.add(stat("Availability (range)", f'avg(avg_over_time(up{{{APP},{S}}}[$__range]))', "percentunit", decimals=2,
               thresholds=steps(RED, (AMBER, 0.99), (GREEN, 0.999)), desc="Average share of time services were UP in the selected range."), 4, 4)
    L.add(state_timeline("Service availability over time (/metrics reachable)", f'up{{{APP},{S}}}', "{{service}}"), 12, 8)
    L.add(table("Prometheus target health", [tgt('up', instant=True, fmt="table")],
                hide=("Time", "__name__", "tier"),
                rename={"job": "Job", "instance": "Instance", "service": "Service", "Value": "State"},
                overrides=[field_prop("State", mappings=UPDOWN), color_cell("State")]), 12, 8)
    L.add(state_timeline("Health endpoint (/health) probes", f'probe_success{{job="codeguardian-health",{S}}}', "{{service}}"), 12, 7)
    L.add(ts("Health endpoint response time", [tgt(f'probe_duration_seconds{{job="codeguardian-health",{S}}}', "{{service}}")],
             "s", thresholds=steps(GREEN, (AMBER, 1), (RED, 3)), threshold_style="dashed"), 12, 7)

    L.row("Host resources (Node Exporter)")
    L.add(gauge("CPU", CPU), 4, 6)
    L.add(gauge("Memory", MEM), 4, 6)
    L.add(gauge("Disk / used", DISK, thresholds=steps(GREEN, (AMBER, 75), (RED, 85))), 4, 6)
    L.add(ts("CPU and memory over time", [tgt(CPU, "CPU %"), tgt(MEM, "Memory %", "B")], "percent", vmin=0, vmax=100,
             thresholds=steps(GREEN, (AMBER, 70), (RED, 80)), threshold_style="dashed"), 12, 6)
    L.add(ts("Network received (inbound)", [tgt(f'sum by (device) (rate(node_network_receive_bytes_total{{{NET_FILTER}}}[$__rate_interval]))', "{{device}} in")],
             "Bps", overrides=[series_color(".*", GREEN)]), 12, 7)
    L.add(ts("Network transmitted (outbound)", [tgt(f'sum by (device) (rate(node_network_transmit_bytes_total{{{NET_FILTER}}}[$__rate_interval]))', "{{device}} out")],
             "Bps", overrides=[series_color(".*", BLUE)]), 12, 7)

    L.row("HTTP traffic (codeguardian_http_*)")
    L.add(ts("Request rate by service", [tgt(f'sum by (service) (rate({HTTP_TOTAL}{{{S}}}[$__rate_interval]))', "{{service}}")],
             "reqps"), 8, 8)
    L.add(ts("Error rate (5xx %) by service", [tgt(
        f'sum by (service) (rate({HTTP_TOTAL}{{{S},status=~"5.."}}[$__rate_interval])) / sum by (service) (rate({HTTP_TOTAL}{{{S}}}[$__rate_interval]))',
        "{{service}}")], "percentunit", thresholds=steps(GREEN, (AMBER, 0.01), (RED, 0.05)), threshold_style="line+area",
        vmin=0), 8, 8)
    L.add(ts("Latency p50 / p95 by service", [
        tgt(f'histogram_quantile(0.95, sum by (service, le) (rate({HTTP_DUR}_bucket{{{S}}}[$__rate_interval])))', "p95 {{service}}"),
        tgt(f'histogram_quantile(0.50, sum by (service, le) (rate({HTTP_DUR}_bucket{{{S}}}[$__rate_interval])))', "p50 {{service}}", "B")],
        "s"), 8, 8)
    L.add(ts("HTTP status codes", [tgt(f'sum by (status) (rate({HTTP_TOTAL}{{{S}}}[$__rate_interval]))', "{{status}}")],
             "reqps", stack=True, fill=40, overrides=[series_color("2..", GREEN), series_color("3..", BLUE),
                                                       series_color("4..", AMBER), series_color("5..", RED)]), 8, 8)
    L.add(bargauge("Requests by endpoint (range)", f'topk(15, sum by (service, endpoint) (increase({HTTP_TOTAL}{{{S}}}[$__range])))',
                   legend="{{service}} {{endpoint}}", decimals=0), 8, 8)
    L.add(ts("In-flight requests", [tgt(f'sum by (service) ({HTTP_INFLIGHT}{{{S}}})', "{{service}}")], "short"), 8, 8)

    L.row("Containers (cAdvisor)")
    L.add(stat("Running containers", RUNNING, thresholds=steps(BLUE)), 6, 4)
    L.add(stat("Stopped / failed (1h)", STOPPED, thresholds=steps(GREEN, (RED, 1))), 6, 4)
    L.add(stat("Restarts (range)", 'sum(changes(container_start_time_seconds{name!=""}[$__range])) or vector(0)',
               thresholds=steps(GREEN, (AMBER, 1), (RED, 5))), 6, 4)
    L.add(stat("OOM kills (range)", 'sum(increase(container_oom_events_total{name!=""}[$__range])) or vector(0)',
               thresholds=steps(GREEN, (RED, 1))), 6, 4)
    L.add(ts("CPU by container (% of one core)", [tgt('sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[$__rate_interval])) * 100', "{{name}}")],
             "percent", thresholds=steps(GREEN, (RED, 80)), threshold_style="dashed"), 12, 8)
    L.add(ts("Memory by container (working set)", [tgt('sum by (name) (container_memory_working_set_bytes{name!=""})', "{{name}}")],
             "bytes"), 12, 8)
    L.add(table("Container uptime & restarts", [
        tgt('time() - max by (name, compose_service) (container_start_time_seconds{name!=""})', ref="A", instant=True, fmt="table"),
        tgt('sum by (name, compose_service) (changes(container_start_time_seconds{name!=""}[$__range]))', ref="B", instant=True, fmt="table")],
        rename={"name": "Container", "compose_service": "Compose service", "Value #A": "Uptime", "Value #B": "Restarts (range)"},
        overrides=[field_prop("Uptime", unit="s", decimals=0),
                   field_prop("Restarts (range)", decimals=0, thresholds=steps(GREEN, (AMBER, 1), (RED, 3))),
                   color_cell("Restarts (range)", "color-text")], sort_by="Restarts (range)"), 24, 8)
    return dashboard("cg-platform-health", "CodeGuardian AI — Platform Health", L,
                     [var_query("service", "Service", "label_values(up{job=\"codeguardian-apps\"}, service)")],
                     tags=("platform",), desc="Availability, health checks, host CPU/memory/disk/network, HTTP traffic, containers.")


# =============================================================================
# 3. Agent performance (codeguardian_agent_* from a2a.py + trace-derived call metrics)
# =============================================================================
def agent_performance():
    L = Layout()
    A, K = 'agent=~"$agent"', 'skill=~"$skill"'
    F = f"{A},{K}"
    L.row("Agent task totals (codeguardian_agent_tasks_*)")
    L.add(stat("Total agent executions (range)", f'sum(increase({TASKS}{{{F}}}[$__range])) or vector(0)', thresholds=steps(BLUE), decimals=0), 4, 5)
    L.add(stat("Successful tasks", f'sum(increase({TASKS}{{{F},state="completed"}}[$__range])) or vector(0)', thresholds=steps(GREEN), decimals=0), 4, 5)
    L.add(stat("Failed tasks", f'sum(increase({TASKS}{{{F},state="failed"}}[$__range])) or vector(0)', thresholds=steps(GREEN, (RED, 1)), decimals=0), 4, 5)
    L.add(stat("In progress now", f'sum({TASKS_INFLIGHT}{{{F}}}) or vector(0)', thresholds=steps(BLUE), decimals=0), 4, 5)
    L.add(gauge("Failure rate", f'sum(increase({TASKS}{{{F},state="failed"}}[$__range])) / sum(increase({TASKS}{{{F}}}[$__range]))',
                "percentunit", thresholds=steps(GREEN, (AMBER, 0.05), (RED, 0.2)), vmax=1), 4, 5)
    L.add(stat("Tasks / hour", f'sum(increase({TASKS}{{{F}}}[1h])) or vector(0)', graph=True, instant=False, thresholds=steps(BLUE), decimals=0), 4, 5)

    L.row("Who is slow? Who fails?")
    L.add(stat("Slowest agent (p95)", f'topk(1, histogram_quantile(0.95, sum by (agent, le) (rate({TASK_DUR}_bucket{{{F}}}[$window]))))',
               "s", legend="{{agent}}", text_mode="value_and_name", thresholds=steps(GREEN, (AMBER, 60), (RED, 300)), no_value="no data"), 6, 5)
    L.add(stat("Most failing agent", f'topk(1, sum by (agent) (increase({TASKS}{{{F},state="failed"}}[$window]))) > 0',
               legend="{{agent}}", text_mode="value_and_name", thresholds=steps(AMBER, (RED, 5)), no_value="none 🎉", decimals=0), 6, 5)
    L.add(stat("Slowest skill (p95)", f'topk(1, histogram_quantile(0.95, sum by (agent, skill, le) (rate({TASK_DUR}_bucket{{{F}}}[$window]))))',
               "s", legend="{{agent}} · {{skill}}", text_mode="value_and_name", thresholds=steps(GREEN, (AMBER, 60), (RED, 300)), no_value="no data"), 12, 5)
    L.add(bargauge("Slowest agents — p95 task duration (window)", f'sort_desc(histogram_quantile(0.95, sum by (agent, le) (rate({TASK_DUR}_bucket{{{F}}}[$window]))))',
                   "s", legend="{{agent}}", thresholds=steps(GREEN, (AMBER, 60), (RED, 300)), decimals=2), 8, 9)
    L.add(bargauge("Agent-wise task distribution (range)", f'sort_desc(sum by (agent) (increase({TASKS}{{{F}}}[$__range])))',
                   legend="{{agent}}", decimals=0), 8, 9)
    L.add(bargauge("Failure rate by agent (window)", f'sort_desc(sum by (agent) (increase({TASKS}{{{F},state="failed"}}[$window])) / sum by (agent) (increase({TASKS}{{{F}}}[$window])))',
                   "percentunit", legend="{{agent}}", thresholds=steps(GREEN, (AMBER, 0.05), (RED, 0.2)), vmax=1, decimals=1), 8, 9)
    L.add(ts("Agent execution duration p50 / p95", [
        tgt(f'histogram_quantile(0.95, sum by (agent, le) (rate({TASK_DUR}_bucket{{{F}}}[$__rate_interval])))', "p95 {{agent}}"),
        tgt(f'histogram_quantile(0.50, sum by (agent, le) (rate({TASK_DUR}_bucket{{{F}}}[$__rate_interval])))', "p50 {{agent}}", "B")],
        "s"), 12, 8)
    L.add(heatmap("Task duration distribution", f'sum by (le) (increase({TASK_DUR}_bucket{{{F}}}[$__rate_interval]))'), 12, 8)
    L.add(ts("Tasks / min by agent and state", [tgt(f'sum by (agent, state) (rate({TASKS}{{{F}}}[$__rate_interval])) * 60', "{{agent}} {{state}}")],
             "short", overrides=[series_color(".* failed", RED)]), 12, 8)
    L.add(ts("Tasks currently running", [tgt(f'sum by (agent) ({TASKS_INFLIGHT}{{{F}}})', "{{agent}}")], "short"), 12, 8)
    L.add(table("Per skill (range)", [
        tgt(f'sum by (agent, skill) (increase({TASKS}{{{F},state="completed"}}[$__range]))', ref="A", instant=True, fmt="table"),
        tgt(f'sum by (agent, skill) (increase({TASKS}{{{F},state="failed"}}[$__range]))', ref="B", instant=True, fmt="table"),
        tgt(f'histogram_quantile(0.95, sum by (agent, skill, le) (rate({TASK_DUR}_bucket{{{F}}}[$__range])))', ref="C", instant=True, fmt="table")],
        rename={"agent": "Agent", "skill": "Skill", "Value #A": "Completed", "Value #B": "Failed", "Value #C": "p95"},
        overrides=[field_prop("p95", unit="s", decimals=2), field_prop("Completed", decimals=0),
                   field_prop("Failed", decimals=0, thresholds=steps(GREEN, (RED, 1))), color_cell("Failed", "color-text")],
        sort_by="Completed"), 24, 8)

    L.row("Calls between services (from traces: Orchestrator → agents → MCP)")
    L.add(table("Service-to-service calls (range)", [
        tgt(f'sum by (client, server) (increase({SG_REQ}[$__range]))', ref="A", instant=True, fmt="table"),
        tgt(f'sum by (client, server) (increase({SG_FAIL}[$__range]))', ref="B", instant=True, fmt="table"),
        tgt(f'histogram_quantile(0.95, sum by (client, server, le) (rate({SG_LAT}[$__range])))', ref="C", instant=True, fmt="table")],
        desc="Built by Tempo from real spans. MCP servers and agents appear as 'server'.",
        rename={"client": "Caller", "server": "Called service", "Value #A": "Calls", "Value #B": "Failed", "Value #C": "p95"},
        overrides=[field_prop("p95", unit="s", decimals=3), field_prop("Calls", decimals=0),
                   field_prop("Failed", decimals=0, thresholds=steps(GREEN, (RED, 1))), color_cell("Failed", "color-text")],
        sort_by="Calls"), 12, 9)
    L.add(ts("Call latency p95 by called service", [tgt(f'histogram_quantile(0.95, sum by (server, le) (rate({SG_LAT}[$__rate_interval])))', "{{server}}")],
             "s"), 12, 9)
    return dashboard("cg-agent-performance", "CodeGuardian AI — Agent Performance", L,
                     [var_query("agent", "Agent", f"label_values({TASKS}, agent)"),
                      var_query("skill", "Skill", f"label_values({TASKS}, skill)"),
                      var_interval()],
                     tags=("agents",), desc="Agent executions, successes, failures, duration, slowest agents and inter-service calls.")


# =============================================================================
# 4. LLM usage & cost (OpenTelemetry gen_ai metrics)
# =============================================================================
def llm_usage():
    L = Layout()
    F = 'gen_ai_request_model=~"$model",service_name=~"$llm_service"'
    TOK = "gen_ai_client_token_usage"
    DUR = "gen_ai_client_operation_duration_seconds"
    L.add(text("", "Token counts come from the **OpenTelemetry OpenAI instrumentation** (OpenAI and Azure OpenAI Python SDK, "
                   "incl. LangChain `ChatOpenAI`/`AzureChatOpenAI`), injected into each service — the real `usage` returned "
                   "by every API call. Prompts are never recorded. **Cost** = tokens × the prices YOU enter in "
                   "`config/llm-pricing.json` (nothing assumed). For Azure, *model* is the deployment name.", False), 24, 3)
    L.row("Summary")
    L.add(stat("Total tokens (range)", f'sum(increase({TOK}_sum{{{F}}}[$__range])) or vector(0)', thresholds=steps(PURPLE), decimals=0), 4, 5)
    L.add(stat("Prompt (input) tokens", f'sum(increase({TOK}_sum{{{F},gen_ai_token_type="input"}}[$__range])) or vector(0)', thresholds=steps(BLUE), decimals=0), 4, 5)
    L.add(stat("Completion (output) tokens", f'sum(increase({TOK}_sum{{{F},gen_ai_token_type=~"output|completion"}}[$__range])) or vector(0)', thresholds=steps(GREEN), decimals=0), 4, 5)
    L.add(stat("LLM calls", f'sum(increase({DUR}_count{{{F}}}[$__range])) or vector(0)', thresholds=steps(BLUE), decimals=0), 4, 5)
    L.add(stat("LLM errors", f'sum(increase({DUR}_count{{{F},error_type!=""}}[$__range])) or vector(0)',
               thresholds=steps(GREEN, (AMBER, 1), (RED, 10)), decimals=0, desc="Includes HTTP 429 rate limits and timeouts (see table below)."), 4, 5)
    L.add(stat("Estimated cost (range)", 'sum by (currency) (sum_over_time(cg:llm_cost:rate5m[$__range:5m]) * 300)', "none",
               legend="{{currency}}", text_mode="value_and_name", decimals=4, thresholds=steps(BLUE), no_value="pricing not set"), 4, 5)
    L.row("Tokens")
    L.add(ts("Tokens / min by model", [tgt(f'sum by (gen_ai_request_model) (rate({TOK}_sum{{{F}}}[$__rate_interval])) * 60', "{{gen_ai_request_model}}")],
             "short", stack=True, fill=35), 12, 8)
    L.add(ts("Input vs output tokens / min", [tgt(f'sum by (gen_ai_token_type) (rate({TOK}_sum{{{F}}}[$__rate_interval])) * 60', "{{gen_ai_token_type}}")],
             "short", stack=True, fill=35, overrides=[series_color("input", BLUE), series_color("output|completion", GREEN)]), 12, 8)
    L.add(bargauge("Tokens by service / agent (range)", f'sort_desc(sum by (service_name) (increase({TOK}_sum{{{F}}}[$__range])))',
                   legend="{{service_name}}", thresholds=steps(PURPLE), decimals=0), 12, 8)
    L.add(bargauge("Tokens by model (range)", f'sort_desc(sum by (gen_ai_request_model) (increase({TOK}_sum{{{F}}}[$__range])))',
                   legend="{{gen_ai_request_model}}", thresholds=steps(BLUE), decimals=0), 12, 8)
    L.row("Latency & errors")
    L.add(ts("LLM latency p50 / p95 by model", [
        tgt(f'histogram_quantile(0.95, sum by (gen_ai_request_model, le) (rate({DUR}_bucket{{{F}}}[$__rate_interval])))', "p95 {{gen_ai_request_model}}"),
        tgt(f'histogram_quantile(0.50, sum by (gen_ai_request_model, le) (rate({DUR}_bucket{{{F}}}[$__rate_interval])))', "p50 {{gen_ai_request_model}}", "B")],
        "s"), 12, 8)
    L.add(table("LLM errors by type (range)", [
        tgt(f'sum by (service_name, gen_ai_request_model, error_type) (increase({DUR}_count{{{F},error_type!=""}}[$__range])) > 0', instant=True, fmt="table")],
        rename={"service_name": "Service", "gen_ai_request_model": "Model", "error_type": "Error (e.g. RateLimitError = HTTP 429)", "Value": "Count"},
        overrides=[field_prop("Count", decimals=0)], sort_by="Count"), 12, 8)
    L.row("Estimated cost")
    L.add(ts("Estimated cost per hour by model", [tgt('sum by (model, currency) (cg:llm_cost:rate5m) * 3600', "{{model}} ({{currency}})")],
             "none", decimals=4), 12, 8)
    L.add(table("Cost by service & model (range)", [
        tgt('sum by (service_name, model, currency) (sum_over_time(cg:llm_cost:rate5m[$__range:5m]) * 300)', instant=True, fmt="table")],
        rename={"service_name": "Service", "model": "Model", "currency": "Currency", "Value": "Estimated cost"},
        overrides=[field_prop("Estimated cost", decimals=4)], sort_by="Estimated cost"), 12, 8)
    return dashboard("cg-llm-usage", "CodeGuardian AI — LLM Usage & Cost", L,
                     [var_query("model", "Model / deployment", "label_values(gen_ai_client_token_usage_sum, gen_ai_request_model)"),
                      var_query("llm_service", "Service", "label_values(gen_ai_client_token_usage_sum, service_name)")],
                     tags=("llm",), desc="Real LLM token usage, latency and errors from the OpenAI/Azure OpenAI SDK; configurable cost.")


# =============================================================================
# 5. Errors & logs
# =============================================================================
def errors_logs():
    L = Layout()
    S = 'service=~"$service"'
    L.row("Error counts (Prometheus)")
    L.add(stat("HTTP 5xx (range)", f'sum(increase({HTTP_TOTAL}{{{S},status=~"5.."}}[$__range])) or vector(0)', thresholds=steps(GREEN, (AMBER, 1), (RED, 20)), decimals=0), 6, 5)
    L.add(stat("Failed agent tasks (range)", f'sum(increase({TASKS}{{state="failed"}}[$__range])) or vector(0)', thresholds=steps(GREEN, (RED, 1)), decimals=0), 6, 5)
    L.add(stat("Failed service-to-service calls (range)", f'sum(increase({SG_FAIL}[$__range])) or vector(0)', thresholds=steps(GREEN, (AMBER, 1), (RED, 10)), decimals=0,
               desc="From traces: failed calls Orchestrator → agents → MCP servers."), 6, 5)
    L.add(stat("LLM errors (range)", 'sum(increase(gen_ai_client_operation_duration_seconds_count{error_type!=""}[$__range])) or vector(0)',
               thresholds=steps(GREEN, (AMBER, 1), (RED, 10)), decimals=0), 6, 5)
    L.add(ts("HTTP 5xx / min by service", [tgt(f'sum by (service) (rate({HTTP_TOTAL}{{{S},status=~"5.."}}[$__rate_interval])) * 60', "{{service}}")], "short"), 12, 8)
    L.add(ts("Failed agent tasks / min by agent", [tgt(f'sum by (agent) (rate({TASKS}{{state="failed"}}[$__rate_interval])) * 60', "{{agent}}")], "short"), 12, 8)
    L.add(table("Error spans by service and operation (range, from traces)", [
        tgt(f'sum by (service, span_name) (increase({SPAN_CALLS}{{status_code="STATUS_CODE_ERROR"}}[$__range])) > 0', instant=True, fmt="table")],
        rename={"service": "Service", "span_name": "Operation", "Value": "Errors"},
        overrides=[field_prop("Errors", decimals=0)], sort_by="Errors"), 24, 7)

    L.row("Logs (ELK: Filebeat → Logstash → Elasticsearch)")
    L.add(text("", "Log panels query **Elasticsearch** (`codeguardian-logs-*`). Use the **Log query** box at the top for Lucene filters, "
                   "e.g. `service.name:orchestrator`, `log.level:ERROR`, `cg.scan_id:abc123`, `trace.otel_id:4bf9…`. "
                   f"Kibana: [Application Errors]({KIBANA_URL}/app/dashboards#/view/codeguardian-logs-errors) · "
                   f"[Failed Agent Tasks]({KIBANA_URL}/app/dashboards#/view/codeguardian-logs-agent-failures) · "
                   f"[Trace/Scan search]({KIBANA_URL}/app/dashboards#/view/codeguardian-logs-trace-search) · "
                   "[Traces in Grafana](/d/cg-traces)", False), 24, 3)
    L.add(stat("Error log lines (range)", "", "short", thresholds=steps(GREEN, (AMBER, 1), (RED, 50)), decimals=0, no_value="0"), 6, 5)
    L.panels[-1]["datasource"] = ES
    L.panels[-1]["targets"] = [es_target('log.level:(ERROR OR CRITICAL) AND ($logquery)', [{"id": "1", "type": "count"}],
                                         [{"id": "2", "type": "date_histogram", "field": "@timestamp", "settings": {"interval": "auto"}}])]
    L.panels[-1]["options"]["reduceOptions"]["calcs"] = ["sum"]
    L.add(stat("Warning log lines (range)", "", "short", thresholds=steps(GREEN, (AMBER, 10)), decimals=0, no_value="0"), 6, 5)
    L.panels[-1]["datasource"] = ES
    L.panels[-1]["targets"] = [es_target('log.level:WARNING AND ($logquery)', [{"id": "1", "type": "count"}],
                                         [{"id": "2", "type": "date_histogram", "field": "@timestamp", "settings": {"interval": "auto"}}])]
    L.panels[-1]["options"]["reduceOptions"]["calcs"] = ["sum"]
    L.add(ts("Errors by service (log lines)", [es_count_by("service.name", 'log.level:(ERROR OR CRITICAL) AND ($logquery)')], "short",
             draw="bars", stack=True, fill=70), 12, 10)
    L.panels[-1]["datasource"] = ES
    L.add(ts("Log volume by level", [es_count_by("log.level", '$logquery')], "short", draw="bars",
             stack=True, fill=70, overrides=[series_color("ERROR|CRITICAL", RED), series_color("WARNING", AMBER),
                                              series_color("INFO", GREEN), series_color("DEBUG", BLUE)]), 12, 5)
    L.panels[-1]["datasource"] = ES
    L.add(ts("Errors by agent service (log lines)", [es_count_by("service.name", 'log.level:(ERROR OR CRITICAL) AND service.name:*agent* AND ($logquery)')], "short",
             draw="bars", stack=True, fill=70), 12, 8)
    L.panels[-1]["datasource"] = ES
    L.add(ts("Errors by exception type", [es_count_by("error.type", 'error.type:* AND ($logquery)')], "short", draw="bars", stack=True, fill=70), 12, 8)
    L.panels[-1]["datasource"] = ES
    L.add(logs("Recent errors", 'log.level:(ERROR OR CRITICAL) AND ($logquery)',
               desc="Newest first. Expand a line for service.name, error.type, cg.scan_id, cg.task_id, trace.id and trace.otel_id."), 24, 14)
    L.add(logs("All logs", '$logquery'), 24, 12)
    search = {"name": "logquery", "label": "Log query (Lucene)", "type": "textbox", "query": "*",
              "current": {"text": "*", "value": "*"}, "hide": 0, "options": [{"selected": True, "text": "*", "value": "*"}],
              "skipUrlSync": False, "description": "Elasticsearch Lucene query applied to the log panels, e.g. service.name:orchestrator"}
    return dashboard("cg-errors-logs", "CodeGuardian AI — Errors & Logs", L,
                     [var_query("service", "Service", f"label_values({HTTP_TOTAL}, service)"), search],
                     tags=("errors",), time_from="now-3h",
                     desc="HTTP, agent, inter-service and LLM failures (Prometheus) plus searchable container logs (Elasticsearch).")


# =============================================================================
# 6. Traces (Tempo)
# =============================================================================
def traces():
    L = Layout()
    SV = 'service=~"$tservice"'
    L.add(text("", "Every request through an instrumented service is traced with **OpenTelemetry** and stored in **Tempo**. "
                   "Click a trace ID below to open the full waterfall (Orchestrator → agents → MCP servers); "
                   "from a span, **Logs for this span** jumps to the matching Elasticsearch log lines (`trace.otel_id`). "
                   "Free search: *Explore → Tempo → Search / TraceQL*.", False), 24, 3)
    L.row("Service map & RED metrics (Tempo metrics-generator)")
    node = {"type": "nodeGraph", "title": "Service graph (who calls whom)", "datasource": TEMPO,
            "targets": [{"refId": "A", "datasource": TEMPO, "queryType": "serviceMap", "serviceMapQuery": ""}],
            "options": {}, "fieldConfig": {"defaults": {}, "overrides": []}}
    L.add(node, 12, 12)
    L.add(table("Slowest operations — p95 (window)", [
        tgt(f'topk(15, histogram_quantile(0.95, sum by (service, span_name, le) (rate({SPAN_LAT}{{{SV},span_kind=~"SPAN_KIND_SERVER|SPAN_KIND_CONSUMER"}}[$window]))))',
            instant=True, fmt="table")],
        rename={"service": "Service", "span_name": "Operation", "Value": "p95"},
        overrides=[field_prop("p95", unit="s", decimals=3, thresholds=steps(GREEN, (AMBER, 2), (RED, 10))), color_cell("p95", "color-text")],
        sort_by="p95", desc="Which service/endpoint causes the delay."), 12, 12)
    L.add(ts("Requests / s by service (server spans)", [tgt(f'sum by (service) (rate({SPAN_CALLS}{{{SV},span_kind="SPAN_KIND_SERVER"}}[$__rate_interval]))', "{{service}}")],
             "reqps"), 8, 8)
    L.add(ts("Error spans / s by service", [tgt(f'sum by (service) (rate({SPAN_CALLS}{{{SV},status_code="STATUS_CODE_ERROR"}}[$__rate_interval]))', "{{service}}")],
             "short", overrides=[series_color(".*", RED)]), 8, 8)
    L.add(ts("p95 duration by service (server spans)", [tgt(f'histogram_quantile(0.95, sum by (service, le) (rate({SPAN_LAT}{{{SV},span_kind="SPAN_KIND_SERVER"}}[$__rate_interval])))', "{{service}}")],
             "s"), 8, 8)
    L.row("Recent traces")
    for title, q in (("Recent traces", '{ resource.service.name =~ "$tservice" }'),
                     ("Failed traces (any span with error)", '{ resource.service.name =~ "$tservice" && status = error }'),
                     ("Slow traces (> 5 s)", '{ resource.service.name =~ "$tservice" && duration > 5s }')):
        p = {"type": "table", "title": title, "datasource": TEMPO, "targets": [tempo_target(q)],
             "options": {"showHeader": True, "cellHeight": "sm"}, "fieldConfig": {"defaults": {}, "overrides": []}}
        L.add(p, 24, 9)
    tservice = var_query("tservice", "Service", f"label_values({SPAN_CALLS}, service)")
    return dashboard("cg-traces", "CodeGuardian AI — Traces", L, [tservice, var_interval()], tags=("tracing",),
                     time_from="now-1h", desc="Distributed traces (OpenTelemetry → Tempo): service graph, slow and failed operations, trace search.")


# =============================================================================
def tag_infrastructure() -> None:
    d = json.loads(INFRA.read_text(encoding="utf-8"))
    tags = set(d.get("tags") or [])
    d["tags"] = sorted(tags | {"codeguardian", "infrastructure"})
    d["refresh"] = "30s"
    links = [l for l in d.get("links") or [] if l.get("title") != "CodeGuardian dashboards"]
    d["links"] = links + LINKS
    INFRA.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    files = {
        "home.json": home(),
        "platform-health.json": platform_health(),
        "docker-containers.json": docker_containers(),
        "agent-performance.json": agent_performance(),
        "llm-usage.json": llm_usage(),
        "errors-and-logs.json": errors_logs(),
        "traces.json": traces(),
    }
    for name, dash in files.items():
        (OUT / name).write_text(json.dumps(dash, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote grafana/dashboards/codeguardian/{name}  ({sum(p['type'] != 'row' for p in dash['panels'])} panels)")
    if INFRA.exists():
        tag_infrastructure()
        print("tagged grafana/dashboards/infrastructure/node-exporter-full.json")


if __name__ == "__main__":
    main()
