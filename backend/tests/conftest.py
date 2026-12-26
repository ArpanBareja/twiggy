import os

# Must be set before the app (and its engine) is imported.
# Default: in-memory SQLite. CI also runs the suite on Postgres via TEST_DATABASE_URL.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite://")
os.environ["SIM_SPEED"] = "1"
os.environ["JWT_SECRET"] = "test-secret-0123456789-0123456789-abcdef"
os.environ["OPENAI_API_KEY"] = "test-key"  # never the real key: tests use a scripted model

import json  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
import time_machine  # noqa: E402
import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.domain.hours import IST  # noqa: E402
from app.limiter import limiter  # noqa: E402
from app.main import app, create_app  # noqa: E402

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


@pytest.fixture
def mcp(client):
    """Call an MCP tool over raw HTTP JSON-RPC. Returns (ok, body)."""

    def _call(auth: dict[str, str], tool: str, **args) -> tuple[bool, dict]:
        r = client.post(
            "/mcp",
            headers={**auth, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": args},
            },
        )
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        body = result.get("structuredContent")
        if body is None:  # errors: a refusal is JSON, rejected arguments are plain text
            text = result["content"][0]["text"]
            body = json.loads(text) if text.startswith("{") else {"text": text}
        return not result.get("isError", False), body

    return _call


@pytest.fixture(scope="session")
def live_server(client):
    """A real uvicorn server on a free port, for tests that use the MCP SDK client over HTTP."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)
