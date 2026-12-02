"""Trusted-host local repository. Each mutation takes a SQLite write lock."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager, closing
from uuid import UUID


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ReviewStore:
    def __init__(self, path):
        self.path = path
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workspace(id TEXT PRIMARY KEY, strategy TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS run(id TEXT PRIMARY KEY, workspace TEXT, strategy TEXT);
                CREATE TABLE IF NOT EXISTS failure(run TEXT, event TEXT, kind TEXT, PRIMARY KEY(run,event));
                CREATE TABLE IF NOT EXISTS candidate(id TEXT PRIMARY KEY, run TEXT, event TEXT,
                    patch TEXT, report TEXT, outcome TEXT, UNIQUE(run,event));
                CREATE TABLE IF NOT EXISTS optimizer_event(seq INTEGER PRIMARY KEY,
                    run TEXT, kind TEXT, payload TEXT);
            """)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def pin(self, workspace, run_id, initial_strategy):
        run = str(UUID(str(run_id)))
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO workspace VALUES(?,?)", (workspace, initial_strategy))
            db.execute("INSERT OR IGNORE INTO run SELECT ?,id,strategy FROM workspace WHERE id=?",
                       (run, workspace))
            row = db.execute("SELECT * FROM run WHERE id=?", (run,)).fetchone()
            if row["workspace"] != workspace:
                raise ValueError("run already belongs to another workspace")
            return row["strategy"]

    def record_failure(self, run_id, event_id, kind):
        # Store only an approved redacted failure category.
        if kind != "pagination":
            raise ValueError("unknown recorded fixture")
        with self.transaction() as db:
            run = str(UUID(str(run_id)))
            if not db.execute("SELECT 1 FROM run WHERE id=?", (run,)).fetchone():
                raise KeyError("unknown run")
            db.execute("INSERT OR IGNORE INTO failure VALUES(?,?,?)",
                       (run, str(UUID(str(event_id))), kind))

    def review(self, patch, decision, base_sha256):
        if decision not in ("approve", "reject"):
            raise ValueError("invalid decision")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM candidate WHERE id=?", (str(patch.patch_id),)).fetchone()
            if not row or json.loads(row["patch"]) != patch.model_dump(mode="json"):
                raise ValueError("unknown or modified candidate")
            if base_sha256 != patch.base_sha256:
                raise ValueError("incorrect base hash")
            if row["outcome"]:
                prior = json.loads(row["outcome"])
                if prior["decision"] != decision:
                    raise ValueError("decision already recorded")
                return prior
            workspace = db.execute("""SELECT workspace.* FROM workspace JOIN run
                ON workspace.id=run.workspace WHERE run.id=?""", (row["run"],)).fetchone()
            status = "rejected"
            if decision == "approve":
                if not json.loads(row["report"])["eligible"]:
                    status = "ineligible"
                elif digest(workspace["strategy"]) != base_sha256:
                    status = "conflict"
                else:
                    db.execute("UPDATE workspace SET strategy=? WHERE id=?",
                               (patch.replacement, workspace["id"]))
                    status = "approved"
            result = dict(patch_id=row["id"], decision=decision, base_sha256=base_sha256)
            outcome = dict(result, status=status)
            db.execute("UPDATE candidate SET outcome=? WHERE id=?", (json.dumps(outcome), row["id"]))
            if status in ("approved", "rejected"):
                db.execute("INSERT INTO optimizer_event(run,kind,payload) VALUES(?,?,?)",
                           (row["run"], "patch.reviewed", json.dumps(result)))
            return outcome
