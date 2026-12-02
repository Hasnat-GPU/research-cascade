"""Trusted host process: serves the controller over HTTP and runs the research worker.

Start: python -m demo.host (from the repository root, on Linux, Python 3.12).

Environment
  HOST_DSN            PostgreSQL connection for the trusted backend role.
  HOST_CREDENTIAL     Service credential shared only with the web proxy (X-Host-Credential).
  SUPABASE_URL        Identity service base URL. The host asks it who owns each bearer token.
  SUPABASE_ANON_KEY   Public API key sent with that identity request.
  HOST_PORT           Listening port (default 8787).
  RESEARCH_MODELS     "fixture" (default): deterministic local responses, no provider call.
                      "nebius": live inference. Also needs NEBIUS_API_KEY and NEBIUS_MODELS,
                      a JSON object such as
                      {"nano": {"id": "...", "context_tokens": 32768, "modalities": ["text"]},
                       "ultra": {"id": "...", "context_tokens": 32768, "modalities": ["text"]}}

The Nebius key is removed from the process environment as soon as it is read. Only the
router's transport object holds it. Tool workers start with an empty environment.
"""
import hashlib
import hmac
import json
import logging
import os
import re
from pathlib import Path
import threading
from json import JSONDecodeError
from socketserver import ThreadingMixIn
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import UUID
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import psycopg

from deep_agents_harness.controller import Controller
from deep_agents_harness.runtime import Worker
from nemotron_router.capabilities import Capability, NebiusTransport
from nemotron_router.router import Router
from openshell_bridge import Bridge, Transport
from openshell_bridge.worker import PASSAGE, URL

log = logging.getLogger("research-host")

STRATEGY = "Cite the supporting passage."
FIXTURE_MODE = "fixture models (deterministic, local)"
LIVE_MODE = "live Nebius inference"
# Markers a local test writes into its question to select a deterministic behaviour.
BUDGET = "[fixture: budget]"
PROVIDER_FAILURE = "[fixture: provider failure]"
FOLLOW_UP = "Repeat the comparison on long documents."
UNRESOLVED = "The fixture corpus contains no accuracy result for long documents."


class FixtureModels:
    """Deterministic stand-in for the inference provider. Local tests only; never billed."""
    models = {"nano": "fixture-nano", "ultra": "fixture-ultra"}

    def catalog(self, timeout):
        return {model: Capability(16384, frozenset({"text"})) for model in self.models.values()}

    def complete(self, payload, timeout):
        task = payload["messages"][-1]["content"]
        question = task.split("\n", 1)[0]
        if PROVIDER_FAILURE in question:
            raise ConnectionError("Fixture provider failure")
        if payload["model"] == "fixture-nano":
            result = dict(doc_id="fixture", title="Fixture retrieval study", url=URL,
                          relevance_score=1, raw_snippets=[PASSAGE])
        elif question.startswith(FOLLOW_UP):
            result = dict(status="INSUFFICIENT_EVIDENCE", verified_evidence=[],
                          analytical_synthesis=[], missing=[UNRESOLVED])
        else:
            anchor = re.search(r"\[[a-z0-9_-]+:[a-z0-9_-]+\]", task).group()
            if BUDGET in question:
                # Two new, distinct follow-ups from every node: the graph outgrows 12 nodes.
                branch = hashlib.sha256(question.encode()).hexdigest()[:8]
                proposals = [dict(limitation=f"{BUDGET} Limitation {k} of branch {branch}",
                                  conditions=f"Fixture branch {branch}-{k}", evidence=[anchor],
                                  proposed_test=f"{BUDGET} Test {k} of branch {branch}",
                                  falsifying_result=f"Branch {branch}-{k} shows no difference.")
                             for k in ("a", "b")]
            else:
                proposals = [dict(limitation="Coverage of long documents is unknown.",
                                  conditions="Same retrieval settings, long documents", evidence=[anchor],
                                  proposed_test=FOLLOW_UP,
                                  falsifying_result="Retrieval fails to improve accuracy in the long-document group.")]
            result = dict(status="supported", verified_evidence=[dict(text='"' + PASSAGE + '"', anchors=[anchor])],
                          analytical_synthesis=proposals, missing=[])
        return {"model": payload["model"], "usage": {"prompt_tokens": 60, "completion_tokens": 30},
                "choices": [{"message": {"content": json.dumps(result)}}]}


def count_tokens(payload):
    # Conservative: one token per serialized character, never fewer than the provider counts.
    return len(json.dumps(payload))


def models_from_environment(env):
    """Return (mode label, role->model ID, transport). Removes the Nebius key from env."""
    if env.get("RESEARCH_MODELS", "fixture") == "fixture":
        env.pop("NEBIUS_API_KEY", None)
        return FIXTURE_MODE, dict(FixtureModels.models), FixtureModels()
    if env["RESEARCH_MODELS"] != "nebius":
        raise ValueError("RESEARCH_MODELS must be fixture or nebius")
    key = env.pop("NEBIUS_API_KEY", "")
    if not key:
        raise ValueError("NEBIUS_API_KEY is required for live inference")
    spec = json.loads(env["NEBIUS_MODELS"])
    capabilities = {item["id"]: Capability(int(item["context_tokens"]), frozenset(item["modalities"]))
                    for item in spec.values()}
    return LIVE_MODE, {role: item["id"] for role, item in spec.items()}, NebiusTransport(key, capabilities)


class Identity:
    """Accepts a request only with the host credential and a bearer token the identity service accepts."""

    def __init__(self, credential, supabase_url, anon_key, timeout=5):
        if len(credential) < 24:
            raise ValueError("HOST_CREDENTIAL needs at least 24 characters")
        self.credential = credential.encode()
        self.endpoint = supabase_url.rstrip("/") + "/auth/v1/user"
        self.anon_key = anon_key
        self.timeout = timeout

    def __call__(self, host_credential, authorization):
        if not hmac.compare_digest(host_credential.encode(), self.credential):
            return None
        if not re.fullmatch(r"Bearer [^\s]+", authorization or ""):
            return None
        request = Request(self.endpoint, headers={"Authorization": authorization, "apikey": self.anon_key})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                user = json.loads(response.read(65536))
            return str(UUID(user["id"]))
        except (URLError, OSError, JSONDecodeError, KeyError, TypeError, ValueError):
            return None


class HostWorker(Worker):
    """Marks a run failed, with a visible reason, when an unexpected error stops its worker."""

    def _work(self, run):
        try:
            return super()._work(run)
        except Exception as exc:
            log.error("run %s stopped by %s", run, type(exc).__name__)
            with self.host.sql() as cur:
                cur.execute("SELECT state FROM runs WHERE run_id=%s FOR UPDATE", (run,))
                if cur.fetchone()[0] in ("queued", "running"):
                    cur.execute("UPDATE runs SET state='failed' WHERE run_id=%s", (run,))
                    self.host.event(cur, run, "run.state", dict(
                        state="failed", reason=f"Worker stopped by {type(exc).__name__}. Resume to retry."))
            return True


def live_bridge(env):
    """The trusted launcher receives the policy path and runs one live worker."""
    launcher = Path(env.get("OPENSHELL_WORKER_LAUNCHER", ""))
    if not launcher.is_absolute() or not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ValueError("Live research requires an executable absolute OPENSHELL_WORKER_LAUNCHER")
    return Bridge(Transport(lambda policy: [str(launcher), str(policy)]))


class Host:
    def __init__(self, connect, identity, mode, models, transport, bridge=None):
        self.controller = Controller(connect, identity, lambda *_: None, STRATEGY, mode=mode)
        self.models, self.transport = models, transport
        if bridge is None and mode == LIVE_MODE:
            bridge = live_bridge(os.environ)
        self.bridge = bridge if bridge is not None else Bridge()

    def usage(self, operation, event):
        if event is None:
            log.warning("usage unknown for operation %s", operation)
            return
        with self.controller.sql() as cur:
            cur.execute("SELECT 1 FROM runs WHERE run_id=%s FOR UPDATE", (event["run_id"],))
            self.controller.event(cur, event["run_id"], "usage.logged", event)

    def work_once(self):
        """Run one queued run to its end. Returns its ID, or None when the queue is empty."""
        router = Router(self.models, self.transport, self.usage, count_tokens, deadline=monotonic() + 600)
        return HostWorker(self.controller, router, self.bridge).run_next()

    def work_forever(self, stop):
        while not stop.is_set():
            try:
                if self.work_once() is None:
                    stop.wait(0.5)
            except Exception as exc:
                log.error("worker iteration failed: %s", type(exc).__name__)
                stop.wait(2)


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        # Method, path and status only. Headers (tokens, credentials) are never logged.
        if self.path == "/health":
            return
        log.info("%s %s", self.requestline.split(" HTTP/")[0], args[1] if len(args) > 1 else "")


class ThreadingServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def health(app):
    def wrapped(env, start_response):
        if env.get("PATH_INFO") == "/health":
            start_response("200 OK", [("Content-Type", "application/json")])
            return [b'{"status":"ok"}']
        return app(env, start_response)
    return wrapped


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    env = os.environ
    mode, models, transport = models_from_environment(env)
    dsn = env["HOST_DSN"]
    identity = Identity(env.pop("HOST_CREDENTIAL"), env["SUPABASE_URL"], env["SUPABASE_ANON_KEY"])
    host = Host(lambda: psycopg.connect(dsn), identity, mode, models, transport)
    stop = threading.Event()
    threading.Thread(target=host.work_forever, args=(stop,), daemon=True, name="worker").start()
    port = int(env.get("HOST_PORT", "8787"))
    server = make_server("0.0.0.0", port, health(host.controller), server_class=ThreadingServer,
                         handler_class=QuietHandler)
    log.info("controller listening on port %s, models: %s", port, mode)
    try:
        server.serve_forever()
    finally:
        stop.set()


if __name__ == "__main__":
    main()
