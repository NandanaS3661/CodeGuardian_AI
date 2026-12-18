#!/usr/bin/env python3
"""Generate elk/kibana/saved-objects.ndjson (Kibana data view, saved searches,
Lens visualizations and the "CodeGuardian AI - Log Observability" dashboard).

The output file is committed; the kibana-setup container imports it automatically
via Kibana's saved-objects import API (which migrates objects to the running
Kibana version). Run this script only after changing a visualization here:

    python3 scripts/build_kibana_objects.py

Field names match the Logstash pipeline (elk/logstash/pipeline/codeguardian.conf):
  service.name, log.level, trace.id, cg.agent, cg.event, cg.error_code, cg.scan_id,
  cg.duration_ms, container.name, message
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "elk" / "kibana" / "saved-objects.ndjson"
DV = "codeguardian-logs"
MDV = "codeguardian-metrics"   # data view over metricbeat-* (host + container metrics)
LENS_MV = "8.9.0"        # Lens state format written below; Kibana migrates it on import
SEARCH_MV = "8.0.0"
DASH_MV = "8.9.0"

COLUMNS = ["service.name", "log.level", "message", "error.type", "trace.id", "trace.otel_id", "cg.scan_id", "cg.task_id"]


# --------------------------------------------------------------------------- helpers
def data_view() -> dict:
    return {"type": "index-pattern", "id": DV, "attributes": {
        "title": "codeguardian-logs-*", "name": "CodeGuardian logs", "timeFieldName": "@timestamp",
        "fieldFormatMap": json.dumps({"cg.duration_ms": {"id": "number", "params": {"pattern": "0,0.[00]"}}})},
        "references": [], "coreMigrationVersion": "8.8.0", "typeMigrationVersion": "8.0.0"}


def metrics_data_view() -> dict:
    return {"type": "index-pattern", "id": MDV, "attributes": {
        "title": "metricbeat-*", "name": "CodeGuardian metrics (Metricbeat)", "timeFieldName": "@timestamp"},
        "references": [], "coreMigrationVersion": "8.8.0", "typeMigrationVersion": "8.0.0"}


def search(sid: str, title: str, kql: str, description: str = "", columns=None) -> dict:
    source = {"query": {"query": kql, "language": "kuery"}, "filter": [],
              "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index"}
    return {"type": "search", "id": sid, "attributes": {
        "title": title, "description": description, "columns": columns or COLUMNS, "sort": [["@timestamp", "desc"]],
        "grid": {}, "hideChart": False, "isTextBasedQuery": False,
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(source)}},
        "references": [{"name": "kibanaSavedObjectMeta.searchSourceJSON.index", "type": "index-pattern", "id": DV}],
        "coreMigrationVersion": "8.8.0", "typeMigrationVersion": SEARCH_MV}


def col_count(label="Log lines"):
    return {"label": label, "customLabel": True, "dataType": "number", "operationType": "count", "isBucketed": False,
            "scale": "ratio", "sourceField": "___records___", "params": {"emptyAsNull": True}}


def col_time():
    return {"label": "@timestamp", "dataType": "date", "operationType": "date_histogram", "sourceField": "@timestamp",
            "isBucketed": True, "scale": "interval",
            "params": {"interval": "auto", "includeEmptyRows": True, "dropPartials": False}}


def col_terms(field, order_col, size=10, label=None):
    return {"label": label or f"Top {size} values of {field}", "customLabel": bool(label), "dataType": "string",
            "operationType": "terms", "sourceField": field, "isBucketed": True, "scale": "ordinal",
            "params": {"size": size, "orderBy": {"type": "column", "columnId": order_col}, "orderDirection": "desc",
                       "otherBucket": True, "missingBucket": False, "parentFormat": {"id": "terms"},
                       "include": [], "exclude": [], "includeIsRegex": False, "excludeIsRegex": False}}


def col_max_date(field, label):
    return {"label": label, "customLabel": True, "dataType": "date", "operationType": "max", "sourceField": field,
            "isBucketed": False, "scale": "ratio", "params": {"emptyAsNull": True}}


def col_avg(field, label):
    return {"label": label, "customLabel": True, "dataType": "number", "operationType": "average", "sourceField": field,
            "isBucketed": False, "scale": "ratio", "params": {"emptyAsNull": True}}


def lens(lid: str, title: str, vis_type: str, columns: dict, order: list, visualization: dict, kql: str = "",
         description: str = "", dv: str = DV) -> dict:
    state = {
        "datasourceStates": {"formBased": {"layers": {"L1": {"columns": columns, "columnOrder": order,
                                                            "incompleteColumns": {}, "sampling": 1}}}},
        "visualization": visualization,
        "query": {"query": kql, "language": "kuery"},
        "filters": [], "internalReferences": [], "adHocDataViews": {},
    }
    return {"type": "lens", "id": lid, "attributes": {"title": title, "description": description,
                                                      "visualizationType": vis_type, "state": state},
            "references": [{"type": "index-pattern", "id": dv, "name": "indexpattern-datasource-layer-L1"}],
            "coreMigrationVersion": "8.8.0", "typeMigrationVersion": LENS_MV}


FMT = {"percent": {"id": "percent", "params": {"decimals": 1}}, "bytes": {"id": "bytes", "params": {"decimals": 1}},
       "number": {"id": "number", "params": {"decimals": 2}}}


def col_op(op, field, label, fmt=None):
    c = {"label": label, "customLabel": True, "dataType": "number", "operationType": op, "sourceField": field,
         "isBucketed": False, "scale": "ratio", "params": {"emptyAsNull": True}}
    if op == "unique_count":
        c["params"] = {"emptyAsNull": False}
    if fmt:
        c["params"]["format"] = FMT[fmt]
    return c


def m_metric(lid, title, op, field, label, fmt=None, kql="", color=None):
    vis = {"layerId": "L1", "layerType": "data", "metricAccessor": "C1"}
    if color:
        vis["color"] = color
    return lens(lid, title, "lnsMetric", {"C1": col_op(op, field, label, fmt)}, ["C1"], vis, kql, dv=MDV)


def m_xy(lid, title, metrics, split=None, kql="", series="line"):
    """metrics: list of (op, field, label, fmt)."""
    cols = {"T": col_time()}
    acc = []
    for i, (op, field, label, fmt) in enumerate(metrics, start=1):
        cols[f"C{i}"] = col_op(op, field, label, fmt)
        acc.append(f"C{i}")
    order = ["T"] + acc
    layer = {"layerId": "L1", "accessors": acc, "position": "top", "seriesType": series, "showGridlines": False,
             "layerType": "data", "xAccessor": "T"}
    if split:
        cols["S"] = col_terms(split, "C1", 15)
        order = ["S"] + order
        layer["splitAccessor"] = "S"
    vis = {"legend": {"isVisible": True, "position": "right"}, "valueLabels": "hide", "fittingFunction": "None",
           "preferredSeriesType": series, "layers": [layer]}
    return lens(lid, title, "lnsXY", cols, order, vis, kql, dv=MDV)


def m_table(lid, title, fields, metrics, kql=""):
    cols, order = {}, []
    first_metric = "C1"
    for i, f in enumerate(fields):
        cols[f"S{i}"] = col_terms(f, first_metric, 25, label=f)
        order.append(f"S{i}")
    for i, (op, field, label, fmt) in enumerate(metrics, start=1):
        cols[f"C{i}"] = col_op(op, field, label, fmt) if op != "count" else col_count(label)
        order.append(f"C{i}")
    vis = {"layerId": "L1", "layerType": "data", "columns": [{"columnId": c} for c in order]}
    return lens(lid, title, "lnsDatatable", cols, order, vis, kql, dv=MDV)


def metric(lid, title, kql, label, color=None):
    vis = {"layerId": "L1", "layerType": "data", "metricAccessor": "C1"}
    if color:
        vis["color"] = color
    return lens(lid, title, "lnsMetric", {"C1": col_count(label)}, ["C1"], vis, kql)


def xy(lid, title, kql, split_field, series="bar_stacked", label="Log lines"):
    cols = {"T": col_time(), "C1": col_count(label)}
    order = ["T", "C1"]
    layer = {"layerId": "L1", "accessors": ["C1"], "position": "top", "seriesType": series, "showGridlines": False,
             "layerType": "data", "xAccessor": "T"}
    if split_field:
        cols["S"] = col_terms(split_field, "C1")
        order = ["S", "T", "C1"]
        layer["splitAccessor"] = "S"
    vis = {"legend": {"isVisible": True, "position": "right"}, "valueLabels": "hide", "fittingFunction": "None",
           "preferredSeriesType": series, "layers": [layer], "axisTitlesVisibilitySettings": {"x": False, "yLeft": True, "yRight": True}}
    return lens(lid, title, "lnsXY", cols, order, vis, kql)


def bar_by(lid, title, kql, field, size=10, label="Log lines"):
    cols = {"S": col_terms(field, "C1", size), "C1": col_count(label)}
    vis = {"legend": {"isVisible": False, "position": "right"}, "valueLabels": "show", "fittingFunction": "None",
           "preferredSeriesType": "bar_horizontal",
           "layers": [{"layerId": "L1", "accessors": ["C1"], "position": "top", "seriesType": "bar_horizontal",
                       "showGridlines": False, "layerType": "data", "xAccessor": "S"}]}
    return lens(lid, title, "lnsXY", cols, ["S", "C1"], vis, kql)


def donut(lid, title, kql, field, size=10):
    cols = {"S": col_terms(field, "C1", size), "C1": col_count()}
    vis = {"shape": "donut", "layers": [{"layerId": "L1", "primaryGroups": ["S"], "metrics": ["C1"],
                                         "numberDisplay": "percent", "categoryDisplay": "default",
                                         "legendDisplay": "default", "nestedLegend": False, "layerType": "data"}]}
    return lens(lid, title, "lnsPie", cols, ["S", "C1"], vis, kql)


def table(lid, title, kql, fields, with_avg=None, with_last_seen=False):
    cols, order = {}, []
    for i, f in enumerate(fields):
        cid = f"S{i}"
        cols[cid] = col_terms(f, "C1", 20, label=f)
        order.append(cid)
    cols["C1"] = col_count("Count")
    order.append("C1")
    if with_avg:
        cols["A1"] = col_avg(*with_avg)
        order.append("A1")
    if with_last_seen:
        cols["M1"] = col_max_date("@timestamp", "Last log line")
        order.append("M1")
    vis = {"layerId": "L1", "layerType": "data", "columns": [{"columnId": c} for c in order]}
    return lens(lid, title, "lnsDatatable", cols, order, vis, kql)


ERR = 'log.level : ("ERROR" or "CRITICAL")'
WARN = 'log.level : "WARNING"'
AGENTS = 'service.name : *agent*'
AGENT_FAIL = f'{AGENTS} and ({ERR} or message : "failed")'


def dashboard(did, title, description, layout, time_from="now-24h"):
    """layout: list of (ref_type, ref_id, x, y, w, h) on Kibana's 48-column grid."""
    panels, refs = [], []
    for i, (rtype, rid, x, y, w, h) in enumerate(layout, start=1):
        pid = f"p{i}"
        panels.append({"version": DASH_MV, "type": rtype, "gridData": {"x": x, "y": y, "w": w, "h": h, "i": pid},
                       "panelIndex": pid, "embeddableConfig": {"enhancements": {}}, "panelRefName": f"panel_{pid}"})
        refs.append({"name": f"panel_{pid}", "type": rtype, "id": rid})
    return {"type": "dashboard", "id": did, "attributes": {
        "title": title, "description": description,
        "panelsJSON": json.dumps(panels),
        "optionsJSON": json.dumps({"useMargins": True, "syncColors": False, "syncCursor": True, "syncTooltips": False,
                                   "hidePanelTitles": False}),
        "timeRestore": True, "timeFrom": time_from, "timeTo": "now",
        "refreshInterval": {"pause": False, "value": 30000},
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"}, "filter": []})}},
        "references": refs, "coreMigrationVersion": "8.8.0", "typeMigrationVersion": DASH_MV}


def build() -> list[dict]:
    objs = [data_view(), metrics_data_view()]
    objs += [
        search("cg-search-all", "CodeGuardian - All logs", "", "Every container log line, newest first"),
        search("cg-search-errors", "CodeGuardian - Errors", ERR, "ERROR and CRITICAL lines from all services"),
        search("cg-search-warnings", "CodeGuardian - Warnings", WARN),
        search("cg-search-agent-logs", "CodeGuardian - Agent execution logs", AGENTS,
               columns=["service.name", "log.level", "cg.skill", "message", "cg.task_id", "cg.scan_id", "trace.id"]),
        search("cg-search-agent-failures", "CodeGuardian - Failed agent tasks", AGENT_FAIL,
               columns=["service.name", "cg.skill", "message", "error.type", "error.message", "cg.task_id", "cg.scan_id", "trace.id"]),
        search("cg-search-lifecycle", "CodeGuardian - Service start / stop events",
               'message : ("Application startup complete" or "Started server process" or "Shutting down" or "Finished server process")',
               columns=["service.name", "message", "container.name"]),
        search("cg-search-trace", "CodeGuardian - Logs with trace / scan IDs",
               "trace.id : * or trace.otel_id : * or cg.scan_id : *",
               "Filter with e.g.  trace.id : \"<id>\"  or  cg.scan_id : \"<id>\"  in the search bar",
               columns=["trace.id", "trace.otel_id", "cg.scan_id", "cg.task_id", "service.name", "log.level", "message"]),
    ]
    objs += [
        # overview
        metric("cg-lens-total", "Log lines", "", "Log lines"),
        metric("cg-lens-errors", "Errors", ERR, "Errors", "#E7664C"),
        metric("cg-lens-warnings", "Warnings", WARN, "Warnings", "#D6BF57"),
        metric("cg-lens-services", "Log lines from agents", AGENTS, "Agent log lines", "#6092C0"),
        xy("cg-lens-volume-level", "Log volume by level", "", "log.level"),
        donut("cg-lens-level-share", "Errors / warnings / info share", "", "log.level"),
        bar_by("cg-lens-logs-service", "Service activity (log lines by service)", "", "service.name", 15),
        xy("cg-lens-activity-service", "Service activity over time", "", "service.name", series="line"),
        # errors
        xy("cg-lens-errors-service", "Errors over time by service", ERR, "service.name", label="Errors"),
        bar_by("cg-lens-errors-by-service", "Errors grouped by service", ERR, "service.name", label="Errors"),
        donut("cg-lens-errors-by-level", "Errors grouped by level", f"{ERR} or {WARN}", "log.level"),
        table("cg-lens-error-types", "Top exception types", f"{ERR} and error.type : *", ["service.name", "error.type"]),
        # agents
        metric("cg-lens-agent-fail", "Failed agent task log events", AGENT_FAIL, "Failed agent tasks", "#E7664C"),
        xy("cg-lens-agent-activity", "Agent activity over time", AGENTS, "service.name"),
        bar_by("cg-lens-agent-errors", "Failures by agent", AGENT_FAIL, "service.name", label="Failures"),
        table("cg-lens-agent-skills", "Agent log lines by skill", f"{AGENTS} and cg.skill : *", ["service.name", "cg.skill"]),
        xy("cg-lens-agent-fail-time", "Failed agent tasks over time", AGENT_FAIL, "service.name", label="Failures"),
        # availability
        table("cg-lens-last-seen", "Last log line per service (silent service = possibly down)", "", ["service.name"], with_last_seen=True),
        xy("cg-lens-startups", "Service (re)starts over time",
           'message : ("Application startup complete" or "Started server process")', "service.name", label="Starts"),
        xy("cg-lens-shutdowns", "Service shutdowns over time",
           'message : ("Shutting down" or "Finished server process")', "service.name", label="Shutdowns"),
        # traces
        table("cg-lens-top-traces", "Most active trace IDs", "trace.id : *", ["trace.id", "service.name"]),
        table("cg-lens-top-otel-traces", "OpenTelemetry trace IDs (open in Grafana Tempo)", "trace.otel_id : *", ["trace.otel_id", "service.name"]),
        table("cg-lens-top-scans", "Scan IDs", "cg.scan_id : *", ["cg.scan_id", "service.name"]),
    ]
    # ---- monitoring in Kibana (Metricbeat: host + containers)
    objs += [
        m_metric("cg-mb-cpu", "Host CPU (avg)", "average", "system.cpu.total.norm.pct", "CPU", "percent"),
        m_metric("cg-mb-mem", "Host memory used (avg)", "average", "system.memory.actual.used.pct", "Memory", "percent"),
        m_metric("cg-mb-containers", "Containers reporting", "unique_count", "container.name", "Containers",
                 kql="docker.cpu.total.pct : *"),
        m_metric("cg-mb-unhealthy", "Unhealthy containers", "unique_count", "container.name", "Unhealthy",
                 kql='docker.healthcheck.status : "unhealthy"', color="#E7664C"),
        m_xy("cg-mb-cpu-time", "Host CPU % over time", [("average", "system.cpu.total.norm.pct", "CPU", "percent")]),
        m_xy("cg-mb-mem-time", "Host memory % over time", [("average", "system.memory.actual.used.pct", "Memory", "percent")]),
        m_xy("cg-mb-net", "Host network: inbound vs outbound (bytes per interval)",
             [("sum", "host.network.ingress.bytes", "Inbound (received)", "bytes"),
              ("sum", "host.network.egress.bytes", "Outbound (transmitted)", "bytes")], series="bar"),
        m_xy("cg-mb-load", "Load average", [("average", "system.load.1", "1 min", "number"),
                                             ("average", "system.load.5", "5 min", "number"),
                                             ("average", "system.load.15", "15 min", "number")]),
        m_xy("cg-mb-ccpu", "CPU per container (% of all cores)", [("average", "docker.cpu.total.norm.pct", "CPU", "percent")],
             split="container.name"),
        m_xy("cg-mb-cmem", "Memory per container", [("average", "docker.memory.usage.total", "Memory", "bytes")],
             split="container.name"),
        m_xy("cg-mb-cnet-in", "Network RECEIVED per container (bytes/s)", [("average", "docker.network.in.bytes", "In", "bytes")],
             split="container.name"),
        m_xy("cg-mb-cnet-out", "Network TRANSMITTED per container (bytes/s)", [("average", "docker.network.out.bytes", "Out", "bytes")],
             split="container.name"),
        m_table("cg-mb-health", "Container health status (Docker healthchecks)", ["container.name", "docker.healthcheck.status"],
                [("max", "docker.healthcheck.failingstreak", "Failing streak", None)], kql="docker.healthcheck.status : *"),
        m_table("cg-mb-disk", "Disk usage by mount point", ["system.filesystem.mount_point"],
                [("max", "system.filesystem.used.pct", "Used", "percent"), ("max", "system.filesystem.total", "Size", "bytes")]),
    ]
    L = "lens"
    objs += [
        dashboard("codeguardian-logs-overview", "CodeGuardian AI - 1. Application Overview",
                  "All CodeGuardian container logs (Filebeat -> Logstash -> Elasticsearch).", [
            (L, "cg-lens-total", 0, 0, 12, 7), (L, "cg-lens-errors", 12, 0, 12, 7), (L, "cg-lens-warnings", 24, 0, 12, 7),
            (L, "cg-lens-services", 36, 0, 12, 7),
            (L, "cg-lens-volume-level", 0, 7, 32, 13), (L, "cg-lens-level-share", 32, 7, 16, 13),
            (L, "cg-lens-activity-service", 0, 20, 32, 13), (L, "cg-lens-logs-service", 32, 20, 16, 13),
            ("search", "cg-search-all", 0, 33, 48, 16)]),
        dashboard("codeguardian-logs-agents", "CodeGuardian AI - 2. Agent Execution Logs",
                  "Logs of the Scanner, Code Validation, Report Generator, Report Validation and PR Gate agents.", [
            (L, "cg-lens-agent-activity", 0, 0, 32, 13), (L, "cg-lens-agent-skills", 32, 0, 16, 13),
            ("search", "cg-search-agent-logs", 0, 13, 48, 18)]),
        dashboard("codeguardian-logs-agent-failures", "CodeGuardian AI - 3. Failed Agent Tasks",
                  "Agent log lines at ERROR/CRITICAL level or reporting a failed task, with exception details.", [
            (L, "cg-lens-agent-fail", 0, 0, 12, 8), (L, "cg-lens-agent-fail-time", 12, 0, 36, 13),
            (L, "cg-lens-agent-errors", 0, 8, 12, 13),
            ("search", "cg-search-agent-failures", 0, 21, 48, 18)]),
        dashboard("codeguardian-logs-errors", "CodeGuardian AI - 4. Application Errors",
                  "Errors and warnings from every service, grouped by service, level and exception type.", [
            (L, "cg-lens-errors", 0, 0, 12, 7), (L, "cg-lens-warnings", 12, 0, 12, 7),
            (L, "cg-lens-errors-by-level", 24, 0, 24, 14),
            (L, "cg-lens-errors-service", 0, 7, 24, 14), (L, "cg-lens-errors-by-service", 0, 21, 24, 13),
            (L, "cg-lens-error-types", 24, 14, 24, 20),
            ("search", "cg-search-errors", 0, 34, 48, 16), ("search", "cg-search-warnings", 0, 50, 48, 12)]),
        dashboard("codeguardian-logs-availability", "CodeGuardian AI - 5. Service Availability",
                  "Which services are logging, when they last logged, and when they started or stopped.", [
            (L, "cg-lens-last-seen", 0, 0, 20, 16), (L, "cg-lens-startups", 20, 0, 28, 8),
            (L, "cg-lens-shutdowns", 20, 8, 28, 8),
            ("search", "cg-search-lifecycle", 0, 16, 48, 14)]),
        dashboard("codeguardian-logs-trace-search", "CodeGuardian AI - 6. Trace ID and Scan ID Log Search",
                  "Find every log line of one request or scan. Type in the search bar: trace.id : \"<id>\"  or  "
                  "trace.otel_id : \"<id from Grafana Tempo>\"  or  cg.scan_id : \"<id>\"", [
            (L, "cg-lens-top-traces", 0, 0, 16, 14), (L, "cg-lens-top-otel-traces", 16, 0, 16, 14),
            (L, "cg-lens-top-scans", 32, 0, 16, 14),
            ("search", "cg-search-trace", 0, 14, 48, 20)], time_from="now-6h"),
        dashboard("codeguardian-infrastructure", "CodeGuardian AI - 7. Infrastructure & Containers (Metricbeat)",
                  "Monitoring inside Kibana: VM CPU, memory, load, disk, network in/out and per-container CPU, memory, "
                  "network and health (Metricbeat). Elastic's own '[Metricbeat System]' and '[Metricbeat Docker]' "
                  "dashboards are also installed.", [
            (L, "cg-mb-cpu", 0, 0, 12, 7), (L, "cg-mb-mem", 12, 0, 12, 7), (L, "cg-mb-containers", 24, 0, 12, 7),
            (L, "cg-mb-unhealthy", 36, 0, 12, 7),
            (L, "cg-mb-cpu-time", 0, 7, 24, 12), (L, "cg-mb-mem-time", 24, 7, 24, 12),
            (L, "cg-mb-net", 0, 19, 24, 12), (L, "cg-mb-load", 24, 19, 24, 12),
            (L, "cg-mb-ccpu", 0, 31, 24, 13), (L, "cg-mb-cmem", 24, 31, 24, 13),
            (L, "cg-mb-cnet-in", 0, 44, 24, 13), (L, "cg-mb-cnet-out", 24, 44, 24, 13),
            (L, "cg-mb-health", 0, 57, 24, 14), (L, "cg-mb-disk", 24, 57, 24, 14)], time_from="now-1h"),
    ]
    return objs


def main() -> None:
    objs = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objs), encoding="utf-8")
    kinds = {}
    for o in objs:
        kinds[o["type"]] = kinds.get(o["type"], 0) + 1
    print(f"wrote {OUT.relative_to(OUT.parents[2])}: {kinds}")


if __name__ == "__main__":
    main()
