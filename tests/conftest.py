import sys
import pathlib
import tempfile
import os

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="trustdesk_test_")
_DB = pathlib.Path(_TMP) / "test_trustdesk.db"

os.environ["TRUSTDESK_DB_PATH"] = str(_DB)
os.environ["TRUSTDESK_LLM_PROVIDER"] = "local"
os.environ["TRUSTDESK_REQUIRE_AUTH"] = "true"
os.environ["TRUSTDESK_API_TOKEN"] = "test-token"

import pytest
from fastapi.testclient import TestClient

from app.database import reset_database, get_conn
from app.main import app


@pytest.fixture
def conn():
    reset_database(str(_DB))
    c = get_conn(str(_DB))
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def client():
    reset_database(str(_DB))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth():
    return {"Authorization": "Bearer test-token"}
