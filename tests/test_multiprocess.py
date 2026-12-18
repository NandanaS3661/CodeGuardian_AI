"""prometheus_client multiprocess mode (gunicorn/uvicorn --workers N) works with the shared definitions."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CODE = """
import os
from cg_monitoring import track_scan
from cg_monitoring.metrics import metrics_payload
with track_scan("full"):
    pass
body, ctype = metrics_payload()
print(body.decode())
"""


def test_multiprocess_mode(tmp_path):
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path), "PYTHONPATH": str(ROOT / "instrumentation"),
           "CG_SERVICE_NAME": "mp-service"}
    out = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, check=True).stdout
    assert 'cg_scans_total{mode="full",service="mp-service",status="success"} 1.0' in out
    assert list(tmp_path.iterdir()), "multiprocess db files should be written"
