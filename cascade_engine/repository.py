"""Persistence boundary for the cascade planner.

The planner never talks to a database directly. It receives a Repository and
asks it for one transaction per operation. A transaction holds the run lock
(SELECT ... FOR UPDATE on the run row), exposes the tables of
contracts/db_schema.sql that the planner needs, and commits everything at once
or nothing at all.

Two implementations:
- InMemoryRepository: a local test double that follows the schema's rules.
  It is not a database; tests label it as a recorded fixture.
- PostgresRepository: the same operations as SQL against the research schema.
"""
from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, ContextManager, Iterator, Protocol

from contracts.schemas import CascadeNode

JOURNAL_STATES = frozenset({"reserved", "completed", "failed", "unknown"})


@dataclass(frozen=True)
class JournalEntry:
    """One row of research.operation_journal (private; never streamed)."""
    operation_id: str
    state: str
    request_sha256: str
    record: dict[str, Any]


@dataclass(frozen=True)
class Event:
    """One row of research.events (public, owner-visible projection)."""
    run_id: str
    seq: int
    event_id: str
    kind: str
    payload: dict[str, Any]


class RunTransaction(Protocol):
    """Everything the planner may read or write while it holds the run lock."""

    def run_state(self) -> str: ...
    def set_run_state(self, state: str) -> None: ...
    def nodes(self) -> dict[str, CascadeNode]: ...
    def edges(self) -> list[tuple[str, str]]: ...
    def put_node(self, node: CascadeNode, *, new: bool) -> None: ...
    def add_edge(self, parent: CascadeNode, child: CascadeNode) -> None: ...
    def append_event(self, event_id: str, kind: str, payload: dict[str, Any]) -> int: ...
    def journal(self) -> dict[str, JournalEntry]: ...
    def put_journal(self, entry: JournalEntry) -> None: ...


class Repository(Protocol):
    def transaction(self, run_id: str) -> ContextManager[RunTransaction]: ...


def _split_anchor(anchor: str) -> tuple[str, str]:
    doc_id, chunk_id = anchor[1:-1].split(":", 1)
    return doc_id, chunk_id


# --------------------------------------------------------------------------
# In-memory test double
# --------------------------------------------------------------------------

@dataclass
class _RunData:
    state: str
    nodes: dict[str, CascadeNode] = field(default_factory=dict)
    edges: list[tuple[str, str]] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)
    journal: dict[str, JournalEntry] = field(default_factory=dict)

    def copy(self) -> "_RunData":
        # Records are frozen, so copying the containers is enough.
        return _RunData(self.state, dict(self.nodes), list(self.edges), list(self.events), dict(self.journal))


class InMemoryRepository:
    """Test double with the constraints of db_schema.sql. Not a database.

    Each transaction works on a copy and replaces the stored run only when the
    block finishes without an exception, which mirrors COMMIT and ROLLBACK.
    `crash_on_event` makes the Nth appended event raise once, to simulate a
    worker that dies in the middle of a mutation.
    """

    def __init__(self) -> None:
        self._runs: dict[str, _RunData] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        self.crash_on_event: int | None = None

    def create_run(self, run_id: str, state: str = "running") -> None:
        with self._guard:
            self._runs[str(run_id)] = _RunData(state)
            self._locks[str(run_id)] = threading.Lock()

    @contextmanager
    def transaction(self, run_id: str) -> Iterator[RunTransaction]:
        run_id = str(run_id)
        with self._guard:
            if run_id not in self._runs:
                raise LookupError(f"Unknown run {run_id}")
            lock = self._locks[run_id]
        with lock:  # the run lock: one mutation per run at a time
            work = self._runs[run_id].copy()
            yield _MemoryTransaction(run_id, work, self)
            self._runs[run_id] = work

    # Read helpers for tests and demos.
    def events(self, run_id: str) -> list[Event]:
        return list(self._runs[str(run_id)].events)

    def graph(self, run_id: str) -> tuple[dict[str, CascadeNode], list[tuple[str, str]]]:
        data = self._runs[str(run_id)]
        return dict(data.nodes), list(data.edges)

    def run_state(self, run_id: str) -> str:
        return self._runs[str(run_id)].state

    def journal(self, run_id: str) -> dict[str, JournalEntry]:
        return dict(self._runs[str(run_id)].journal)


class _MemoryTransaction:
    def __init__(self, run_id: str, data: _RunData, owner: InMemoryRepository) -> None:
        self._run_id, self._data, self._owner = run_id, data, owner

    def run_state(self) -> str:
        return self._data.state

    def set_run_state(self, state: str) -> None:
        if state not in {"queued", "running", "completed", "failed", "cancelled"}:
            raise ValueError(f"runs.state check violated: {state}")
        self._data.state = state

    def nodes(self) -> dict[str, CascadeNode]:
        return dict(self._data.nodes)

    def edges(self) -> list[tuple[str, str]]:
        return list(self._data.edges)

    def put_node(self, node: CascadeNode, *, new: bool) -> None:
        existing = self._data.nodes.get(node.node_id)
        if new:
            if existing is not None:
                raise ValueError(f"nodes primary key violated: {node.node_id}")
            if node.generation == 0 and any(n.generation == 0 for n in self._data.nodes.values()):
                raise ValueError("one_root index violated")
        elif existing is None or existing.generation != node.generation:
            raise ValueError(f"update of unknown node {node.node_id}")
        self._data.nodes[node.node_id] = node

    def add_edge(self, parent: CascadeNode, child: CascadeNode) -> None:
        if child.generation != parent.generation + 1:
            raise ValueError("edges generation check violated")
        if (parent.node_id, child.node_id) in self._data.edges:
            raise ValueError("edges primary key violated")
        self._data.edges.append((parent.node_id, child.node_id))

    def append_event(self, event_id: str, kind: str, payload: dict[str, Any]) -> int:
        if self._owner.crash_on_event is not None:
            self._owner.crash_on_event -= 1
            if self._owner.crash_on_event <= 0:
                self._owner.crash_on_event = None
                raise RuntimeError("simulated worker crash during mutation")
        seq = len(self._data.events) + 1
        json.dumps(payload)  # payload must be plain JSON, like the jsonb column
        self._data.events.append(Event(self._run_id, seq, event_id, kind, payload))
        return seq

    def journal(self) -> dict[str, JournalEntry]:
        return dict(self._data.journal)

    def put_journal(self, entry: JournalEntry) -> None:
        if entry.state not in JOURNAL_STATES:
            raise ValueError(f"operation_journal state check violated: {entry.state}")
        self._data.journal[entry.operation_id] = entry


# --------------------------------------------------------------------------
# PostgreSQL implementation (research schema from contracts/db_schema.sql)
# --------------------------------------------------------------------------

class PostgresRepository:
    """Runs each planner operation in one PostgreSQL transaction.

    `connect` returns a new psycopg (version 3) connection with the trusted
    backend role. Credentials come from the caller's environment; this class
    never logs or stores them.
    """

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect

    @contextmanager
    def transaction(self, run_id: str) -> Iterator[RunTransaction]:
        conn = self._connect()
        try:
            with conn.transaction():
                cur = conn.cursor()
                cur.execute("SET LOCAL search_path = research, pg_catalog")
                cur.execute("SELECT state FROM runs WHERE run_id = %s FOR UPDATE", (str(run_id),))
                row = cur.fetchone()
                if row is None:
                    raise LookupError(f"Unknown run {run_id}")
                yield _PostgresTransaction(str(run_id), cur, row[0])
        finally:
            conn.close()


class _PostgresTransaction:
    def __init__(self, run_id: str, cur: Any, state: str) -> None:
        self._run_id, self._cur, self._state = run_id, cur, state

    def run_state(self) -> str:
        return self._state

    def set_run_state(self, state: str) -> None:
        self._cur.execute("UPDATE runs SET state = %s WHERE run_id = %s", (state, self._run_id))
        self._state = state

    def nodes(self) -> dict[str, CascadeNode]:
        self._cur.execute(
            """SELECT n.node_id, n.generation, n.kind, n.question_or_approach, n.conditions,
                      n.status, n.reason,
                      coalesce(array_agg('[' || a.doc_id || ':' || a.chunk_id || ']'
                               ORDER BY a.doc_id, a.chunk_id)
                               FILTER (WHERE a.doc_id IS NOT NULL), '{}')
               FROM nodes n
               LEFT JOIN node_anchors a ON a.run_id = n.run_id AND a.node_id = n.node_id
               WHERE n.run_id = %s
               GROUP BY n.node_id, n.generation, n.kind, n.question_or_approach,
                        n.conditions, n.status, n.reason""",
            (self._run_id,),
        )
        out = {}
        for node_id, gen, kind, text, cond, status, reason, anchors in self._cur.fetchall():
            out[node_id] = CascadeNode(
                run_id=self._run_id, node_id=node_id, generation=gen, kind=kind,
                question_or_approach=text, conditions=cond, status=status, reason=reason,
                anchors=tuple(sorted(anchors)),
            )
        return out

    def edges(self) -> list[tuple[str, str]]:
        self._cur.execute(
            "SELECT parent_id, child_id FROM edges WHERE run_id = %s ORDER BY parent_id, child_id",
            (self._run_id,),
        )
        return [tuple(row) for row in self._cur.fetchall()]

    def put_node(self, node: CascadeNode, *, new: bool) -> None:
        if new:
            self._cur.execute(
                """INSERT INTO nodes (run_id, node_id, generation, kind, question_or_approach,
                                      conditions, status, reason)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (self._run_id, node.node_id, node.generation, node.kind,
                 node.question_or_approach, node.conditions, node.status, node.reason),
            )
        else:
            self._cur.execute(
                "UPDATE nodes SET status = %s, reason = %s WHERE run_id = %s AND node_id = %s",
                (node.status, node.reason, self._run_id, node.node_id),
            )
        for anchor in node.anchors:  # anchors only grow; the chunk must already exist
            doc_id, chunk_id = _split_anchor(anchor)
            self._cur.execute(
                """INSERT INTO node_anchors (run_id, node_id, doc_id, chunk_id)
                   VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (self._run_id, node.node_id, doc_id, chunk_id),
            )

    def add_edge(self, parent: CascadeNode, child: CascadeNode) -> None:
        self._cur.execute(
            """INSERT INTO edges (run_id, parent_id, child_id, parent_generation, child_generation)
               VALUES (%s, %s, %s, %s, %s)""",
            (self._run_id, parent.node_id, child.node_id, parent.generation, child.generation),
        )

    def append_event(self, event_id: str, kind: str, payload: dict[str, Any]) -> int:
        # Safe without a sequence object: the run row is locked for this transaction.
        self._cur.execute(
            """INSERT INTO events (run_id, seq, event_id, kind, payload)
               SELECT %s, coalesce(max(seq), 0) + 1, %s, %s, %s::jsonb
               FROM events WHERE run_id = %s
               RETURNING seq""",
            (self._run_id, event_id, kind, json.dumps(payload), self._run_id),
        )
        return self._cur.fetchone()[0]

    def journal(self) -> dict[str, JournalEntry]:
        self._cur.execute(
            "SELECT operation_id, state, request_sha256, record FROM operation_journal WHERE run_id = %s",
            (self._run_id,),
        )
        return {
            str(op): JournalEntry(str(op), state, digest, record if isinstance(record, dict) else json.loads(record))
            for op, state, digest, record in self._cur.fetchall()
        }

    def put_journal(self, entry: JournalEntry) -> None:
        self._cur.execute(
            """INSERT INTO operation_journal (run_id, operation_id, state, request_sha256, record)
               VALUES (%s, %s, %s, %s, %s::jsonb)
               ON CONFLICT (run_id, operation_id) DO UPDATE
               SET state = EXCLUDED.state, request_sha256 = EXCLUDED.request_sha256,
                   record = EXCLUDED.record""",
            (self._run_id, entry.operation_id, entry.state, entry.request_sha256, json.dumps(entry.record)),
        )
