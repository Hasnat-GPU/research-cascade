"""Host process checks. HOST_TEST_ADMIN_DSN must name a disposable PostgreSQL 16 server;
each test session creates and drops its own database. All credentials here are synthetic."""
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

import nemotron_router.capabilities as capabilities
import openshell_bridge.bridge as bridge_module
from demo.host import FixtureModels, Host, Identity, models_from_environment
from openshell_bridge import Bridge

ROOT = Path(__file__).resolve().parents[2]
SECRET = "synthetic-nebius-key-" + uuid4().hex


@pytest.fixture(scope="module")
def connect():
    admin_dsn = os.getenv("HOST_TEST_ADMIN_DSN")
    if not admin_dsn:
        pytest.skip("Set HOST_TEST_ADMIN_DSN to a disposable PostgreSQL 16 server")
    name = "host_test_" + uuid4().hex
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
    try:
        def factory():
            return psycopg.connect(admin_dsn, dbname=name)
        with factory() as conn:
            conn.execute((ROOT / "contracts/db_schema.sql").read_text(encoding="utf-8"))
        yield factory
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def identity_service():
    user = str(uuid4())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/auth/v1/user" and self.headers["Authorization"] == "Bearer good-token"
            body = json.dumps({"id": user} if ok else {"msg": "invalid"}).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", user
    server.shutdown()


def test_identity_needs_host_credential_and_accepted_token(identity_service):
    url, user = identity_service
    check = Identity("synthetic-host-credential-000001", url, "synthetic-anon")
    assert check("synthetic-host-credential-000001", "Bearer good-token") == user
    assert check("wrong-host-credential-0000000001", "Bearer good-token") is None
    assert check("synthetic-host-credential-000001", "Bearer forged-token") is None
    assert check("synthetic-host-credential-000001", "") is None
    down = Identity("synthetic-host-credential-000001", "http://127.0.0.1:9", "synthetic-anon", timeout=1)
    assert down("synthetic-host-credential-000001", "Bearer good-token") is None


def test_fixture_mode_drops_any_provider_key():
    env = {"NEBIUS_API_KEY": SECRET}
    mode, models, transport = models_from_environment(env)
    assert "fixture" in mode and isinstance(transport, FixtureModels) and env == {}


def test_nebius_key_stays_in_router(connect, monkeypatch, caplog, capfd):
    caplog.set_level("DEBUG")
    ids = {"nano": "nebius-nano-id", "ultra": "nebius-ultra-id"}
    env = {"RESEARCH_MODELS": "nebius", "NEBIUS_API_KEY": SECRET, "NEBIUS_MODELS": json.dumps(
        {role: {"id": model, "context_tokens": 16384, "modalities": ["text"]} for role, model in ids.items()})}
    mode, models, transport = models_from_environment(env)
    assert mode == "live Nebius inference" and models == ids and "NEBIUS_API_KEY" not in env

    # No network: the provider connection is replaced; its answers come from the fixture models.
    fixture, authorizations = FixtureModels(), []

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.tokenfactory.nebius.com"

        def request(self, method, path, body, headers):
            authorizations.append(headers["Authorization"])
            self.reply = {"data": [{"id": m} for m in ids.values()]} if path == "/v1/models" else None
            if self.reply is None:
                payload = json.loads(body)
                local = {**payload, "model": "fixture-" + payload["model"].split("-")[1]}
                self.reply = {**fixture.complete(local, 1), "model": payload["model"]}

        def getresponse(self):
            reply = self.reply
            return type("Response", (), {"status": 200, "read": lambda self: json.dumps(reply).encode()})()

        def close(self):
            pass

    monkeypatch.setattr(capabilities, "HTTPSConnection", Connection)
    sandbox_envs = []
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        sandbox_envs.append(kwargs.get("env"))
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(bridge_module.subprocess, "Popen", popen)

    owner, workspace = str(uuid4()), str(uuid4())
    host = Host(connect, lambda *_: owner, mode, models, transport, bridge=Bridge())
    with host.controller.sql() as cur:
        cur.execute("INSERT INTO workspaces VALUES (%s,%s)", (workspace, owner))
    run = host.controller.start(owner, dict(workspace_id=workspace, request_id=str(uuid4()),
                                            question="Does retrieval improve accuracy on short documents?"))["run_id"]
    assert host.work_once() == run

    with host.controller.sql() as cur:
        cur.execute("SELECT state FROM runs WHERE run_id=%s", (run,))
        assert cur.fetchone()[0] == "completed"
        cur.execute("SELECT kind, payload FROM events WHERE run_id=%s ORDER BY seq", (run,))
        events = cur.fetchall()
        stored = [json.dumps(row, default=str) for table in ("events", "operation_journal", "documents", "chunks", "runs")
                  for row in cur.execute(f"SELECT * FROM {table}").fetchall()]
    assert {"model_id": ids["nano"], "role": "nano", "node_id": "root"} in [p for k, p in events if k == "route.used"]
    assert events[0][1]["reason"] == "live Nebius inference"
    assert authorizations and set(authorizations) == {"Bearer " + SECRET}  # only the router transport used it
    assert sandbox_envs and all(e == {} for e in sandbox_envs)  # tool workers inherit nothing
    out, err = capfd.readouterr()
    for text in [*stored, caplog.text, out, err]:
        assert SECRET not in text
    assert SECRET not in json.dumps(dict(os.environ))


def test_browser_configuration_has_no_provider_key():
    browser_sources = [ROOT / "demo/local/web.env"] + [
        path for folder in ("app", "components", "lib", "scripts")
        for path in (ROOT / "web_app" / folder).rglob("*") if path.is_file()]
    assert len(browser_sources) > 5
    for path in browser_sources:
        assert "NEBIUS_" not in path.read_text(encoding="utf-8", errors="ignore").upper(), path


def test_live_bridge_requires_explicit_launcher(tmp_path):
    from demo.host import live_bridge

    for value in ("", "relative-launcher", str(tmp_path / "missing")):
        with pytest.raises(ValueError, match="OPENSHELL_WORKER_LAUNCHER"):
            live_bridge({"OPENSHELL_WORKER_LAUNCHER": value})

    launcher = tmp_path / "launcher"
    launcher.touch(mode=0o700)
    bridge = live_bridge({"OPENSHELL_WORKER_LAUNCHER": str(launcher)})
    assert bridge.transport.launcher(bridge_module.POLICY) == [str(launcher), str(bridge_module.POLICY)]
