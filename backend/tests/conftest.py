import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_tmp = tempfile.mkdtemp(prefix="ema-tests-")
os.environ["DATA_DIR"] = _tmp
os.environ["SAMPLE_DATA_DIR"] = str(ROOT / "sample_data")
os.environ["EVALUATION_DIR"] = str(ROOT / "evaluation")
os.environ["MODEL_PROVIDER"] = "local"
os.environ["ANONYMIZED_TELEMETRY"] = "False"

import pytest
from fastapi.testclient import TestClient

from app.main import app

VIEWER = {"X-API-Key": "demo-viewer-key-change-me"}
OPERATOR = {"X-API-Key": "demo-operator-key-change-me"}
ADMIN = {"X-API-Key": "demo-admin-key-change-me"}


@pytest.fixture(scope="session")
def client() -> TestClient:
    return TestClient(app)
