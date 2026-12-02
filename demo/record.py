"""Generate the public recorded example from a fresh, isolated fixture run.

DEMO_TEST_DSN must point to a dedicated local PostgreSQL database.
Only events and citations for a newly-created fictional workspace are exported.
"""
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from deep_agents_harness.controller import Controller

ROOT = Path(__file__).resolve().parents[1]


def prepare(connect, workspace, owner):
    with connect() as db:
        if db.execute("SELECT to_regnamespace('research')").fetchone()[0] is None:
            db.execute((ROOT / "contracts/db_schema.sql").read_text())
        db.execute("INSERT INTO research.workspaces VALUES (%s,%s)", (workspace, owner))


def export(controller, owner, run_id):
    path = f"/internal/runs/{run_id}"
    events = controller.dispatch("GET", path + "/events", owner, {})["events"]
    with controller.sql() as cur:
        cur.execute("SELECT doc_id,chunk_id FROM chunks WHERE run_id=%s ORDER BY doc_id,chunk_id", (run_id,))
        keys = cur.fetchall()
    evidence = {}
    for doc, chunk in keys:
        item = controller.dispatch("GET", f"{path}/evidence/{doc}/{chunk}", owner, {})
        evidence[f"[{doc}:{chunk}]"] = {"page_num": item["page_num"], "evidence": item["evidence"]}
    statuses = {e["payload"]["status"] for e in events if e["kind"] == "report.ready"}
    edges = [event for event in events if event["kind"] == "edge.add"]
    complete = events and events[-1]["kind"] == "run.state" and events[-1]["payload"]["state"] == "completed"
    if not (evidence and edges and complete and statuses == {"supported", "INSUFFICIENT_EVIDENCE"}):
        raise RuntimeError("The recorded research run is incomplete")
    payload = {"run_id": run_id, "events": events, "evidence": evidence}
    target = ROOT / "web_app/public/recorded-run.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(events)} events and {len(evidence)} passages saved to {target}")

class RecordedTransport:
    """Fixed synthetic responses for the two questions in this demonstration."""
    def catalog(self, timeout):
        from nemotron_router.capabilities import Capability
        return {key: Capability(16384, frozenset({"text"})) for key in ("fixture-nano", "fixture-ultra")}

    def complete(self, payload, timeout):
        import re
        from openshell_bridge.worker import PASSAGE, URL
        task = payload["messages"][-1]["content"]
        model = payload["model"]
        if model == "fixture-nano":
            result = dict(doc_id="fixture", title="Recorded retrieval study", url=URL,
                          relevance_score=1, raw_snippets=[PASSAGE])
        elif task.startswith("Repeat the comparison"):
            result = dict(status="INSUFFICIENT_EVIDENCE", verified_evidence=[], analytical_synthesis=[],
                          missing=["The recorded corpus contains no accuracy result for long documents."])
        else:
            anchor = re.search(r"\[[a-z0-9_-]+:[a-z0-9_-]+\]", task).group()
            result = dict(status="supported", verified_evidence=[dict(text='"'+PASSAGE+'"', anchors=[anchor])],
                          analytical_synthesis=[dict(limitation="Coverage of long documents is unknown.",
                          conditions="Same retrieval settings, long documents", evidence=[anchor],
                          proposed_test="Repeat the comparison on long documents.",
                          falsifying_result="Retrieval fails to improve accuracy in the long-document group.")], missing=[])
        return {"model": model, "usage":{"prompt_tokens":60,"completion_tokens":30},
                "choices":[{"message":{"content":json.dumps(result)}}]}


def main():
    from time import monotonic
    from urllib.parse import urlparse
    from deep_agents_harness.runtime import Worker
    from nemotron_router.router import Router
    from openshell_bridge import Bridge
    dsn = os.environ["DEMO_TEST_DSN"]
    if urlparse(dsn).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Use a dedicated local test database for this recorded run")
    def connect():
        return psycopg.connect(dsn)
    owner, workspace = uuid4(), uuid4()
    prepare(connect, workspace, owner)
    controller = Controller(connect, lambda *_: None, lambda *_: None, "Cite the supporting passage.")
    run = controller.start(owner, {"workspace_id":str(workspace), "request_id":str(uuid4()),
                                  "question":"Does retrieval improve accuracy on short documents?"})["run_id"]

    def usage(operation, event):
        if event is None:
            raise RuntimeError("The fixed example returned no usage record")
        with controller.sql() as cur:
            cur.execute("SELECT 1 FROM runs WHERE run_id=%s FOR UPDATE", (run,))
            controller.event(cur,run,"usage.logged",event)

    router = Router({"nano":"fixture-nano","ultra":"fixture-ultra"}, RecordedTransport(), usage,
                    lambda payload: len(json.dumps(payload)), deadline=monotonic()+600)
    worker = Worker(controller, router, Bridge())
    if worker.run_next() != run:
        raise RuntimeError("Use a dedicated demo database with an empty worker queue")
    export(controller, owner, run)


if __name__ == "__main__":
    main()
