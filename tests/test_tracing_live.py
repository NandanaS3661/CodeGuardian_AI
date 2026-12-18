"""LIVE tracing test - the same zero-code injection the Docker override uses, run for real:

1. pip-installs tracing/otel-requirements.txt exactly like tracing/install-otel.sh (first/last split)
2. starts real uvicorn services with ONLY  PYTHONPATH=tracing/boot  (no code changes in the services)
3. sends real HTTP requests orchestrator -> agent and agent -> OpenAI-compatible API
4. decodes the OTLP the services export and asserts: one trace across services, correct parent/child,
   error spans, /health excluded, trace ID on log records, real LLM token metrics, no prompt content.

Needs network access to PyPI (skipped otherwise). The host Python here already ships an older
opentelemetry-api (pulled in by FastAPI) - the exact situation that the first/last split solves.
"""
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APPS = ROOT / "tests" / "tracing_apps"
pytest.importorskip("uvicorn")
pytest.importorskip("httpx")
pytest.importorskip("openai")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def otel_dir(tmp_path_factory):
    base = tmp_path_factory.mktemp("otel")
    v = "%d.%d" % sys.version_info[:2]
    site = base / f"site-{v}"
    arch = platform.machine()
    res = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-cache-dir", "--disable-pip-version-check",
                          "--target", str(site), "--python-version", v, "--implementation", "cp",
                          "--platform", f"manylinux2014_{arch}", "--platform", f"manylinux_2_28_{arch}", "--only-binary=:all:",
                          "-r", str(ROOT / "tracing" / "otel-requirements.txt")], capture_output=True, text=True)
    if res.returncode != 0:
        pytest.skip("cannot download OpenTelemetry packages: " + res.stderr[-300:])
    (site / "first").mkdir()
    (site / "last").mkdir()
    for item in list(site.iterdir()):
        if item.name in ("first", "last"):
            continue
        dest = "first" if item.name == "opentelemetry" or item.name.startswith("opentelemetry_") else "last"
        shutil.move(str(item), str(site / dest / item.name))
    return base


def wait(url):
    for _ in range(80):
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError(f"{url} did not start")


@pytest.fixture(scope="module")
def run(otel_dir, tmp_path_factory):
    out = tmp_path_factory.mktemp("otlp") / "otlp.jsonl"
    ports = {k: free_port() for k in ("rx", "a", "b", "llm", "agent")}
    site = otel_dir / ("site-%d.%d" % sys.version_info[:2])
    base_env = {**os.environ, "NO_PROXY": "*", "no_proxy": "*"}
    procs = [subprocess.Popen([sys.executable, str(APPS / "otlp_receiver.py"), str(ports["rx"]), str(site), str(out)], env=base_env)]
    otel = {**base_env, "PYTHONPATH": str(ROOT / "tracing" / "boot"), "CG_OTEL_DIR": str(otel_dir),
            "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{ports['rx']}", "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_TRACES_EXPORTER": "otlp", "OTEL_METRICS_EXPORTER": "otlp", "OTEL_METRIC_EXPORT_INTERVAL": "1000",
            "OTEL_LOGS_EXPORTER": "none", "OTEL_BSP_SCHEDULE_DELAY": "300", "OTEL_PYTHON_ASGI_EXCLUDE_SPANS": "send,receive",
            "OTEL_PYTHON_FASTAPI_EXCLUDED_URLS": "health,metrics", "OTEL_SEMCONV_STABILITY_OPT_IN": "http",
            "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": "false"}

    def uv(module, port, name, extra=None):
        env = {**otel, "OTEL_SERVICE_NAME": name, **(extra or {})} if name else base_env
        return subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--port", str(port)], cwd=APPS, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    procs += [uv("svc_b:app", ports["b"], "scanner-agent"),
              uv("svc_a:app", ports["a"], "orchestrator", {"B_PORT": str(ports["b"])}),
              uv("fake_llm:app", ports["llm"], None),
              uv("llm_agent:app", ports["agent"], "report-generator-agent", {"FAKE_LLM_PORT": str(ports["llm"])})]
    try:
        for p in ("a", "b", "llm"):
            wait(f"http://127.0.0.1:{ports[p]}/docs")
        wait(f"http://127.0.0.1:{ports['agent']}/docs")
        post = lambda url: json.loads(urllib.request.urlopen(urllib.request.Request(url, method="POST"), timeout=10).read())
        ok = post(f"http://127.0.0.1:{ports['a']}/scan")
        failed = post(f"http://127.0.0.1:{ports['a']}/scan?fail=true")
        urllib.request.urlopen(f"http://127.0.0.1:{ports['b']}/health", timeout=5)
        llm = post(f"http://127.0.0.1:{ports['agent']}/tasks")
        time.sleep(4)
    finally:
        logs = []
        for p in reversed(procs):
            p.terminate()
            try:
                o, _ = p.communicate(timeout=10)
                logs.append((o or b"").decode(errors="replace"))
            except Exception:
                p.kill()
    rows = [json.loads(l) for l in out.read_text().splitlines()] if out.exists() else []
    return {"ok": ok, "failed": failed, "llm": llm, "rows": rows, "logs": "\n".join(logs)}


def spans(run):
    return [r for r in run["rows"] if r["kind"] == "span"]


def test_services_still_work(run):
    assert run["ok"]["downstream"] == 200 and run["failed"]["downstream"] == 500 and run["llm"]["usage"] == 168
    assert "Traceback" not in run["logs"], run["logs"][-2000:]


def test_one_trace_across_services_with_parent_links(run):
    sp = spans(run)
    orch_server = [s for s in sp if s["service"] == "orchestrator" and s["span_kind"] == 2 and s["name"] == "POST /scan"]
    assert orch_server, sp
    trace = orch_server[0]["trace"]
    in_trace = [s for s in sp if s["trace"] == trace]
    client = next(s for s in in_trace if s["service"] == "orchestrator" and s["span_kind"] == 3)
    agent = next(s for s in in_trace if s["service"] == "scanner-agent" and s["span_kind"] == 2)
    assert client["parent"] == orch_server[0]["span"]
    assert agent["parent"] == client["span"]          # context propagated over HTTP (W3C traceparent)
    assert not [s for s in in_trace if "http send" in s["name"] or "http receive" in s["name"]]


def test_errors_recorded_and_health_excluded(run):
    sp = spans(run)
    assert any(s["service"] == "scanner-agent" and s["status"] == 2 for s in sp)   # STATUS_CODE_ERROR
    assert not [s for s in sp if "health" in s["name"]]


def test_trace_id_on_log_records(run):
    sp = spans(run)
    agent_traces = {s["trace"] for s in sp if s["service"] == "scanner-agent"}
    assert run["ok"]["body"]["otelTraceID_on_logrecord"] in agent_traces


def test_real_llm_token_metrics_without_prompt_content(run):
    m = [r for r in run["rows"] if r["kind"] == "metric" and r["name"] == "gen_ai.client.token.usage"]
    by_type = {r["attrs"]["gen_ai.token.type"]: r["sum"] for r in m}
    assert by_type.get("input") == 123 and by_type.get("output") == 45
    assert all(r["attrs"]["gen_ai.request.model"] == "gpt-4.1" for r in m)
    llm_span = next(s for s in spans(run) if s["attrs"].get("gen_ai.request.model") == "gpt-4.1")
    assert llm_span["service"] == "report-generator-agent" and llm_span["name"] == "chat gpt-4.1"
    agent_task = next(s for s in spans(run) if s["service"] == "report-generator-agent" and s["name"] == "POST /tasks")
    assert llm_span["parent"] == agent_task["span"]     # the LLM call is a child span of the agent task
    assert "secret source code" not in json.dumps(run["rows"])

