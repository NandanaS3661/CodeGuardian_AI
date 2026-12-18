"""Live test: start a real uvicorn server, drive real requests, scrape /metrics over TCP and
parse it with the Prometheus text parser - the same path Prometheus uses in production."""
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families

pytest.importorskip("uvicorn")
pytest.importorskip("langgraph")
ROOT = Path(__file__).resolve().parents[1]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def server():
    port = free_port()
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'instrumentation'}:{ROOT / 'tests'}"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "live_app:app", "--host", "127.0.0.1", "--port", str(port)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(base + "/health", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    yield base, proc
    proc.terminate()
    proc.wait(5)


def test_scrape_after_real_scans(server):
    base, proc = server
    for i in range(3):
        req = urllib.request.Request(f"{base}/scans/scan-{i}", method="POST")
        assert urllib.request.urlopen(req, timeout=10).status == 200
    resp = urllib.request.urlopen(base + "/metrics", timeout=5)
    ctype = resp.headers["Content-Type"]
    body = resp.read().decode()
    assert ctype.startswith("text/plain")
    samples = {}
    for fam in text_string_to_metric_families(body):
        for s in fam.samples:
            samples[(s.name, tuple(sorted(s.labels.items())))] = s.value

    def get(name, **labels):
        return samples.get((name, tuple(sorted(labels.items()))), 0)

    assert get("cg_scans_total", service="orchestrator", mode="pr", status="success") == 3
    assert get("cg_agent_executions_total", service="orchestrator", agent="scanner", status="success") == 3
    assert get("cg_llm_tokens_total", service="orchestrator", agent="scanner", deployment="gpt-4.1", token_type="prompt") == 150
    assert get("cg_pr_decisions_total", service="orchestrator", decision="pass") == 3
    assert get("cg_http_requests_total", service="orchestrator", method="POST", route="/scans/{scan_id}", status_code="200") == 3
    assert get("cg_service_info", service="orchestrator", version="unknown", environment="dev") == 1
    assert "scan-1" not in body


def test_health_and_ready_over_http(server):
    base, _ = server
    assert urllib.request.urlopen(base + "/health", timeout=3).status == 200
    assert urllib.request.urlopen(base + "/ready", timeout=3).status == 200


def test_json_logs_emitted(server):
    base, proc = server
    urllib.request.urlopen(urllib.request.Request(f"{base}/scans/log-check", method="POST"), timeout=10)
    proc.terminate()
    out = proc.communicate(timeout=10)[0].decode()
    import json
    events = [json.loads(l) for l in out.splitlines() if l.startswith("{")]
    finished = [e for e in events if e.get("event") == "scan.finished"]
    assert finished and finished[-1]["scan_id"] == "log-check" and finished[-1]["service"] == "orchestrator"
    assert "duration_ms" in finished[-1] and "trace_id" in finished[-1]
