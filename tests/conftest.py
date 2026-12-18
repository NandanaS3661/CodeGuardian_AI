import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "instrumentation"))
os.environ.setdefault("CG_SERVICE_NAME", "test-service")

import pytest  # noqa: E402
from prometheus_client import REGISTRY  # noqa: E402


@pytest.fixture
def sample():
    """Read a current sample value (0.0 if absent) so tests can assert on deltas."""
    def _get(name, **labels):
        v = REGISTRY.get_sample_value(name, labels)
        return v or 0.0
    return _get


@pytest.fixture(scope="session")
def root():
    return ROOT
