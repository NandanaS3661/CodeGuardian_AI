"""HTTP middleware, /metrics, /health and /ready against a real FastAPI app."""
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from cg_monitoring import add_readiness_check, health_registry, setup_monitoring


def make_app(existing_health=False):
    app = FastAPI()
    if existing_health:
        @app.get("/health")
        def own_health():
            return {"status": "mine"}

    @app.get("/scans/{scan_id}")
    def get_scan(scan_id: str):
        if scan_id == "explode":
            raise HTTPException(status_code=503)
        return {"id": scan_id}

    @app.get("/crash")
    def crash():
        raise RuntimeError("unhandled")

    setup_monitoring(app, service_name="test-service")
    return app


def test_metrics_endpoint_is_valid_prometheus_text():
    client = TestClient(make_app())
    client.get("/scans/repo-12345")
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    families = {f.name for f in text_string_to_metric_families(resp.text)}
    assert "cg_http_requests" in families
    assert "cg_service_info" in families


def test_route_template_used_not_raw_path(sample):
    client = TestClient(make_app())
    before = sample("cg_http_requests_total", service="test-service", method="GET", route="/scans/{scan_id}", status_code="200")
    client.get("/scans/my-private-repo")
    assert sample("cg_http_requests_total", service="test-service", method="GET", route="/scans/{scan_id}", status_code="200") == before + 1
    assert "my-private-repo" not in client.get("/metrics").text


def test_5xx_and_unhandled_exceptions_are_counted(sample):
    client = TestClient(make_app(), raise_server_exceptions=False)
    b503 = sample("cg_http_requests_total", service="test-service", method="GET", route="/scans/{scan_id}", status_code="503")
    b500 = sample("cg_http_requests_total", service="test-service", method="GET", route="/crash", status_code="500")
    e0 = sample("cg_errors_total", service="test-service", component="http", error_type="runtimeerror")
    assert client.get("/scans/explode").status_code == 503
    assert client.get("/crash").status_code == 500
    assert sample("cg_http_requests_total", service="test-service", method="GET", route="/scans/{scan_id}", status_code="503") == b503 + 1
    assert sample("cg_http_requests_total", service="test-service", method="GET", route="/crash", status_code="500") == b500 + 1
    assert sample("cg_errors_total", service="test-service", component="http", error_type="runtimeerror") == e0 + 1


def test_unknown_paths_collapse_to_unmatched(sample):
    client = TestClient(make_app())
    before = sample("cg_http_requests_total", service="test-service", method="GET", route="unmatched", status_code="404")
    client.get("/totally/random/path/123")
    assert sample("cg_http_requests_total", service="test-service", method="GET", route="unmatched", status_code="404") == before + 1


def test_trace_id_propagated():
    client = TestClient(make_app())
    r = client.get("/scans/x", headers={"x-trace-id": "abcdef1234567890"})
    assert r.headers["x-trace-id"] == "abcdef1234567890"
    r2 = client.get("/scans/x", headers={"traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"})
    assert r2.headers["x-trace-id"] == "4bf92f3577b34da6a3ce929d0e0e4736"


def test_existing_health_endpoint_is_reused():
    client = TestClient(make_app(existing_health=True))
    assert client.get("/health").json() == {"status": "mine"}


def test_liveness_and_readiness():
    health_registry.clear()
    client = TestClient(make_app())
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").status_code == 200

    add_readiness_check("analysis_mcp", lambda: False)
    add_readiness_check("optional_cache", lambda: False, critical=False)
    r = client.get("/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["checks"]["analysis_mcp"]["ok"] is False
    assert body["checks"]["optional_cache"]["critical"] is False

    def raises():
        raise ConnectionError("password=hunter2 at http://user:pw@host")
    health_registry.clear()
    add_readiness_check("db", raises)
    r = client.get("/ready")
    assert "hunter2" not in r.text and r.json()["checks"]["db"]["error"] == "ConnectionError"
    health_registry.clear()
