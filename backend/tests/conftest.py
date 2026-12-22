import os

# Must be set before the app (and its engine) is imported.
# Default: in-memory SQLite. CI also runs the suite on Postgres via TEST_DATABASE_URL.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite://")
os.environ["SIM_SPEED"] = "1"
os.environ["JWT_SECRET"] = "test-secret-0123456789-0123456789-abcdef"

from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
import time_machine  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.domain.hours import IST  # noqa: E402
from app.limiter import limiter  # noqa: E402
from app.main import app  # noqa: E402

NOON_IST = datetime(2026, 12, 23, 13, 0, tzinfo=IST)


@pytest.fixture(autouse=True)
def lunchtime():
    """Run every test at 1 PM IST (all 111 open restaurants are open) unless a test travels elsewhere."""
    with time_machine.travel(NOON_IST, tick=True) as traveller:
        yield traveller


@pytest.fixture(scope="session")
def client():
    limiter.enabled = False
    with TestClient(app) as c:
        yield c


@pytest.fixture
def make_user(client):
    """Create an isolated eval user; returns auth headers."""

    def _make(**profile) -> dict[str, str]:
        r = client.post("/api/eval/token", json=profile)
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    return _make
