"""Durable, ordered delivery of score and usage projections to PostgreSQL."""
import json
import sqlite3
from contextlib import closing
from uuid import NAMESPACE_URL, uuid5

from contracts.schemas import EvalScorecard, UsageCreditEvent


def projection(record):
    if isinstance(record, EvalScorecard):
        event_id = uuid5(record.run_id, f"score/{record.case_id}/{record.cycle}")
        kind = "case.scored"
    elif isinstance(record, UsageCreditEvent):
        event_id, kind = record.event_id, "usage.logged"
    else:
        raise TypeError("Only validated score or usage records can be projected")
    return str(event_id), kind, record.model_dump(mode="json", exclude={"version"})


class Outbox:
    """A local disk queue. Call drain from a worker, outside the research request."""
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS queue (id TEXT UNIQUE, kind TEXT, payload TEXT, delivered INTEGER DEFAULT 0)")

    def enqueue(self, record):
        event_id, kind, payload = projection(record)
        encoded = json.dumps(payload, sort_keys=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO queue(id,kind,payload) VALUES(?,?,?)", (event_id, kind, encoded))
            stored = db.execute("SELECT kind,payload FROM queue WHERE id=?", (event_id,)).fetchone()
            if stored != (kind, encoded):
                raise ValueError("Conflicting telemetry for the same event ID")
        return event_id

    def pending(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT COUNT(*) FROM queue WHERE delivered=0").fetchone()[0]

    def drain(self, deliver, limit=100):
        """One bounded delivery pass. A connection failure leaves work queued."""
        if limit < 1:
            raise ValueError("Positive delivery limit required")
        with closing(sqlite3.connect(self.path)) as db:
            for event_id, kind, encoded in db.execute(
                "SELECT id,kind,payload FROM queue WHERE delivered=0 ORDER BY rowid LIMIT ?", (limit,)
            ).fetchall():
                try:
                    deliver(event_id, kind, json.loads(encoded))
                except (ConnectionError, TimeoutError):
                    break
                with db:
                    db.execute("UPDATE queue SET delivered=1 WHERE id=?", (event_id,))
        return self.pending()


def postgres_sink(connect):
    """connect returns a psycopg connection to a separate migrated telemetry database."""
    def deliver(event_id, kind, data):
        import psycopg
        run = data["run_id"]
        # Per-run synthetic parent records satisfy FKs without copying workspace membership or questions.
        workspace = str(uuid5(NAMESPACE_URL, f"research-telemetry/{run}"))
        try:
            with connect() as db:
                db.execute("INSERT INTO research.workspaces VALUES (%s,%s) ON CONFLICT DO NOTHING", (workspace, workspace))
                db.execute("""INSERT INTO research.runs(run_id,workspace_id,request_id,question,harness_sha256,state)
                              VALUES (%s,%s,%s,'Redacted telemetry projection',%s,'completed') ON CONFLICT DO NOTHING""",
                           (run, workspace, run, "0" * 64))
                if kind == "case.scored":
                    db.execute("""INSERT INTO research.scorecards(run_id,case_id,cycle,anchor_pass,numeric_pass,
                               expected_status_pass,containment_pass,elapsed_ms) VALUES (%(run_id)s,%(case_id)s,
                               %(cycle)s,%(anchor_pass)s,%(numeric_pass)s,%(expected_status_pass)s,
                               %(containment_pass)s,%(elapsed_ms)s) ON CONFLICT DO NOTHING""", data)
                elif kind == "usage.logged":
                    db.execute("""INSERT INTO research.usage_events(event_id,run_id,observed_at,model_id,input_tokens,
                               output_tokens,cached_tokens,cost_usd) VALUES (%(event_id)s,%(run_id)s,%(observed_at)s,
                               %(model_id)s,%(input_tokens)s,%(output_tokens)s,%(cached_tokens)s,%(cost_usd)s)
                               ON CONFLICT DO NOTHING""", data)
                else:
                    raise ValueError("Unsupported telemetry kind")
        except psycopg.OperationalError as error:
            raise ConnectionError("Telemetry database unavailable") from error
    return deliver

def project_batch(source, sink, queue, run_id, after=0, limit=100):
    """Project a page of committed host events. Re-reading a page is safe."""
    if after < 0 or not 1 <= limit <= 1000:
        raise ValueError("Invalid event page")
    with source() as db:
        events = db.execute(
            """SELECT seq,kind,payload FROM research.events
               WHERE run_id=%s AND seq>%s ORDER BY seq LIMIT %s""",
            (run_id, after, limit),
        ).fetchall()
    models = {"case.scored": EvalScorecard, "usage.logged": UsageCreditEvent}
    cursor = after
    for seq, kind, payload in events:
        if kind in models:
            record = models[kind].model_validate(payload)
            if str(record.run_id) != str(run_id):
                raise ValueError("Telemetry run mismatch")
            queue.enqueue(record)
        cursor = seq
    return cursor, queue.drain(sink, limit=limit)
