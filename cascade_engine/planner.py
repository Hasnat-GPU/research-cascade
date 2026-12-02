"""Research-question planner: graph transitions, follow-up selection, stopping rules.

Only this module decides which nodes and edges enter a run's research graph.
Each public function is one operation:

    1. open one repository transaction (it holds the run lock),
    2. if the operation ID is already journaled, return the stored result,
    3. otherwise validate, then write nodes, edges, events and the journal entry,
    4. commit everything together.

Graph shape (from the product spec): G0 problem -> G1 approaches -> G2
limitations -> G3 published responses. Limits: 12 unique nodes, 2 children per
node, generations G0-G3, 10 distinct papers including reserved (pending) work.

Stopping rules. The run ends with state "completed" and an explicit reason
in a `run.state` event when:
    budget_limit:nodes   a new node would exceed 12 nodes,
    budget_limit:papers  a paper would exceed 10 distinct papers,
    revisited_gap        an expansion proposed only questions already in the
                         graph, and no eligible branch remains,
    all_settled          no eligible branch remains for any other reason.
At a budget limit, unfinished nodes become budget_frontier.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import date
from typing import Annotated, Any, Callable, Iterable, Literal

from pydantic import BaseModel, ConfigDict, Field

from cascade_engine.repository import JournalEntry, Repository, RunTransaction
from contracts.schemas import Anchor, CascadeNode, Text

MAX_NODES = 12
MAX_CHILDREN = 2
MAX_GENERATION = 3
MAX_PAPERS = 10

UNFINISHED = frozenset({"unmined", "active"})
NEW_NODE_STATUSES = frozenset({"unmined", "active", "mature"})
REVISITS = frozenset({"back_edge", "recurrence", "repeat"})
# Status for a follow-up whose completed search found no supporting passage.
# Product spec: "Open frontier means the recorded search found no solution
# within its scope." The reason text carries INSUFFICIENT_EVIDENCE and the scope.
NO_EVIDENCE_STATUS = "open_frontier"

_EVENT_NAMESPACE = uuid.UUID("5b1f6c1e-2f43-4c1b-9a59-0c2b8f1d7e10")
_STOPWORDS = frozenset("a an the of on for in to with does do is are".split())
_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,95}$")


# --------------------------------------------------------------------------
# Errors and inputs
# --------------------------------------------------------------------------

class PlannerError(Exception):
    """A typed refusal. Failed operations are journaled and replay the same error."""
    code = "planner_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class OperationConflict(PlannerError):
    code = "operation_conflict"


class RunNotRunning(PlannerError):
    code = "run_not_running"


class NodeNotFound(PlannerError):
    code = "node_not_found"


class InvalidTransition(PlannerError):
    code = "invalid_transition"


class BudgetExhausted(PlannerError):
    code = "budget_exhausted"


_ERRORS = {c.code: c for c in (PlannerError, OperationConflict, RunNotRunning,
                               NodeNotFound, InvalidTransition, BudgetExhausted)}


class SearchScope(BaseModel):
    """What one literature search covered. Supplied by the harness."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    terms: Annotated[tuple[Text, ...], Field(min_length=1)]
    source_set: Text
    searched_on: date
    coverage: Text
    completed: bool
    supporting_passages: Annotated[int, Field(ge=0)]


class Outcome(BaseModel):
    """How the investigation of one node ended. Supplied by the harness."""
    model_config = ConfigDict(frozen=True, extra="forbid")
    status: Literal["mature", "open_frontier", "retrieval_failed"]
    reason: Text
    anchors: tuple[Anchor, ...] = ()
    search: SearchScope | None = None


# --------------------------------------------------------------------------
# Public operations
# --------------------------------------------------------------------------

def advance(run_id: Any, parent_id: str | None, candidates: Iterable[CascadeNode],
            operation_id: Any, repository: Repository) -> tuple[CascadeNode, ...]:
    """Commit the harness's candidate children of `parent_id`.

    `parent_id=None` plants the G0 root (exactly one candidate). Returns the
    nodes the parent now points to because of this call: new nodes and merge
    targets, in candidate order. Rejected and parked candidates are recorded
    in the parent's reason and in the journal.
    """
    candidates = tuple(candidates)
    request = {"op": "advance", "run_id": str(run_id), "parent_id": parent_id,
               "candidates": [c.model_dump(mode="json") for c in candidates]}
    result = _execute(repository, run_id, operation_id, request,
                      lambda ctx: _advance(ctx, parent_id, candidates))
    return tuple(CascadeNode.model_validate(n) for n in result)


def settle(run_id: Any, node_id: str, outcome: Outcome, operation_id: Any,
           repository: Repository) -> CascadeNode:
    """Record how the investigation of one unfinished node ended."""
    request = {"op": "settle", "run_id": str(run_id), "node_id": node_id,
               "outcome": outcome.model_dump(mode="json")}
    result = _execute(repository, run_id, operation_id, request,
                      lambda ctx: _settle(ctx, node_id, outcome))
    return CascadeNode.model_validate(result)


def reserve_papers(run_id: Any, node_id: str, doc_ids: Iterable[str], operation_id: Any,
                   repository: Repository) -> tuple[str, ...]:
    """Reserve paper downloads for one node before dispatch.

    Raises BudgetExhausted (after committing the stop) when the reservation
    would exceed 10 distinct papers.
    """
    doc_ids = tuple(sorted(set(doc_ids)))
    request = {"op": "reserve_papers", "run_id": str(run_id), "node_id": node_id,
               "doc_ids": list(doc_ids)}
    result = _execute(repository, run_id, operation_id, request,
                      lambda ctx: _reserve(ctx, node_id, doc_ids))
    if "refused" in result:
        raise BudgetExhausted(result["refused"])
    return tuple(result["reserved"])


def select_next(run_id: Any, repository: Repository) -> CascadeNode | None:
    """Follow-up selection: the next node the harness should work on.

    Order: unfinished nodes first (investigate them), then expanded nodes with
    a free child slot (look for one more child). Within each group, lower
    generation first, then node ID. None when the run is not running.
    """
    with repository.transaction(str(run_id)) as tx:
        if tx.run_state() != "running":
            return None
        graph = _Graph(tx.nodes(), tx.edges())
        follow_ups = _follow_ups(graph, _closed(tx.journal().values()))
        return follow_ups[0] if follow_ups else None


def canonical(text: str) -> str:
    """Topic or condition text reduced to comparable words."""
    words = re.findall(r"[a-z0-9]+", text.casefold())
    return " ".join(w for w in words if w not in _STOPWORDS)


# --------------------------------------------------------------------------
# Operation runner: idempotency, journal, atomic write
# --------------------------------------------------------------------------

def _execute(repository: Repository, run_id: Any, operation_id: Any, request: dict,
             body: Callable[["_Context"], tuple[Any, dict]]) -> Any:
    run_id = str(run_id)
    op = str(uuid.UUID(str(operation_id)))
    digest = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    with repository.transaction(run_id) as tx:
        entry = tx.journal().get(op)
        if entry is not None and entry.state in {"completed", "failed"} and entry.request_sha256 != digest:
            raise OperationConflict(f"Operation {op} was already used with different content")
        if entry is None or entry.state in {"reserved", "unknown"}:
            # New work, or work claimed before an interruption: do it now.
            ctx = _Context(tx, run_id, op)
            try:
                result, record = body(ctx)
                state = "completed"
            except PlannerError as error:
                if ctx.writes:  # never journal a half-written mutation
                    raise
                result, record, state = None, {"error": error.code, "message": error.message}, "failed"
            entry = JournalEntry(op, state, digest, {**record, "result": result, "closes": ctx.closes})
            tx.put_journal(entry)
    if entry.state == "failed":
        raise _ERRORS.get(entry.record["error"], PlannerError)(entry.record["message"])
    return entry.record["result"]


class _Graph:
    def __init__(self, nodes: dict[str, CascadeNode], edges: list[tuple[str, str]]) -> None:
        self.nodes = dict(nodes)
        self.edges = list(edges)

    def children(self, node_id: str) -> list[str]:
        return [c for p, c in self.edges if p == node_id]

    def ancestors(self, node_id: str) -> set[str]:
        seen, stack = set(), [node_id]
        while stack:
            current = stack.pop()
            if current not in seen:
                seen.add(current)
                stack.extend(p for p, c in self.edges if c == current)
        return seen

    def papers(self) -> set[str]:
        return {a[1:-1].split(":", 1)[0] for n in self.nodes.values() for a in n.anchors}


def _closed(entries: Iterable[JournalEntry]) -> set[str]:
    return {n for e in entries if e.state == "completed" for n in e.record.get("closes", [])}


def _follow_ups(graph: _Graph, closed: set[str]) -> list[CascadeNode]:
    fresh, refill = [], []
    for node in graph.nodes.values():
        if node.node_id in closed:
            continue
        if node.status in UNFINISHED:
            fresh.append(node)
        elif (node.status == "expanded" and node.generation < MAX_GENERATION
              and len(graph.children(node.node_id)) < MAX_CHILDREN):
            refill.append(node)
    order = lambda n: (n.generation, n.node_id)  # noqa: E731
    return sorted(fresh, key=order) + sorted(refill, key=order)


def _with(node: CascadeNode, **changes: Any) -> CascadeNode:
    return CascadeNode.model_validate(node.model_dump() | changes)


def _append_reason(reason: str, notes: list[str]) -> str:
    text = " ".join([reason, *notes]).strip()
    return text if len(text) <= 16000 else text[:15990] + " [cut]"


def _doc_ids(anchors: Iterable[str]) -> set[str]:
    return {a[1:-1].split(":", 1)[0] for a in anchors}


class _Context:
    """Working state of one operation inside its transaction."""

    def __init__(self, tx: RunTransaction, run_id: str, op: str) -> None:
        self.tx, self.run_id, self.op = tx, run_id, op
        self.graph = _Graph(tx.nodes(), tx.edges())
        self.journal = tx.journal()
        self.closes: list[str] = []
        self.writes = 0
        self._events = 0

    @property
    def closed(self) -> set[str]:
        return _closed(self.journal.values()) | set(self.closes)

    def papers(self) -> set[str]:
        reserved = {d for e in self.journal.values() if e.state == "completed"
                    for d in e.record.get("reserved_doc_ids", [])}
        return reserved | self.graph.papers()

    def require_running(self) -> None:
        state = self.tx.run_state()
        if state != "running":
            raise RunNotRunning(f"Run {self.run_id} is {state}")

    def put_node(self, node: CascadeNode, *, new: bool) -> None:
        self.tx.put_node(node, new=new)
        self.graph.nodes[node.node_id] = node
        self.emit("node.upsert", node.model_dump(mode="json"))

    def add_edge(self, parent: CascadeNode, child: CascadeNode) -> None:
        self.tx.add_edge(parent, child)
        self.graph.edges.append((parent.node_id, child.node_id))
        self.emit("edge.add", {"parent_id": parent.node_id, "child_id": child.node_id,
                               "parent_generation": parent.generation,
                               "child_generation": child.generation})

    def emit(self, kind: str, payload: dict) -> None:
        # Deterministic event IDs: a replayed operation produces the same IDs.
        event_id = str(uuid.uuid5(_EVENT_NAMESPACE, f"{self.run_id}:{self.op}:{self._events}"))
        self._events += 1
        self.writes += 1
        self.tx.append_event(event_id, kind, payload)

    def finish(self, code: str, text: str, *, park: bool) -> None:
        """End the run with an explicit reason."""
        if park:
            for node in sorted(self.graph.nodes.values(), key=lambda n: (n.generation, n.node_id)):
                if node.status in UNFINISHED and node.node_id not in self.closed:
                    self.put_node(_with(node, status="budget_frontier", reason=_append_reason(
                        node.reason, [f"Parked at a limit ({code}); not evidence that it is unsolved."])), new=False)
        summary = f"{len(self.graph.nodes)}/{MAX_NODES} nodes, {len(self.papers())}/{MAX_PAPERS} papers."
        self.tx.set_run_state("completed")
        self.emit("run.state", {"state": "completed", "reason": f"{code}: {text} {summary}"})

    def stop_if_settled(self, revisit_text: str | None) -> None:
        if _follow_ups(self.graph, self.closed):
            return
        incomplete = sorted(n.node_id for n in self.graph.nodes.values() if n.status in UNFINISHED)
        tail = f" Incomplete after failed retrieval: {', '.join(incomplete)}." if incomplete else ""
        if revisit_text:
            self.finish("revisited_gap", f"{revisit_text} No eligible branch remains.{tail}", park=False)
        else:
            self.finish("all_settled", f"Every eligible branch is settled.{tail}", park=False)


# --------------------------------------------------------------------------
# advance
# --------------------------------------------------------------------------

def _advance(ctx: _Context, parent_id: str | None, candidates: tuple[CascadeNode, ...]):
    ctx.require_running()
    for c in candidates:
        if str(c.run_id) != ctx.run_id:
            raise InvalidTransition(f"Candidate {c.node_id} belongs to another run")
    if parent_id is None:
        return _plant_root(ctx, candidates)
    graph = ctx.graph
    parent = graph.nodes.get(parent_id)
    if parent is None:
        raise NodeNotFound(f"Parent {parent_id} does not exist")
    if parent_id in ctx.closed or not (parent.status in UNFINISHED or parent.status == "expanded"):
        raise InvalidTransition(f"Parent {parent_id} is {parent.status} and closed to expansion")
    if parent.generation >= MAX_GENERATION:
        raise InvalidTransition("G3 is the last generation; it has no children")

    # Validation is complete. Every step below writes.
    ancestors = graph.ancestors(parent_id)
    committed: list[CascadeNode] = []
    dispositions: list[dict] = []
    notes: list[str] = []
    revisit_text: str | None = None
    limit: tuple[str, str] | None = None

    for cand in candidates:
        verdict, target, detail = _classify(graph, parent, ancestors, cand)
        if verdict in ("merge", "new") and len(graph.children(parent_id)) >= MAX_CHILDREN:
            verdict, detail = "parked_capacity", f"{parent_id} already has {MAX_CHILDREN} children"
        if verdict in ("merge", "new"):
            if limit is not None:
                verdict, detail = "parked_after_limit", "the run reached a limit in this operation"
            elif verdict == "new" and len(graph.nodes) >= MAX_NODES:
                verdict, detail = "parked_node_budget", f"the run already has {MAX_NODES} nodes"
                limit = ("budget_limit:nodes", f"Candidate {cand.node_id} from {parent_id} would exceed {MAX_NODES} nodes.")
            elif len(ctx.papers() | _doc_ids(cand.anchors)) > MAX_PAPERS:
                verdict, detail = "parked_paper_budget", f"its sources would exceed {MAX_PAPERS} papers"
                limit = ("budget_limit:papers", f"Candidate {cand.node_id} from {parent_id} would exceed {MAX_PAPERS} papers.")

        if verdict == "merge":
            ctx.add_edge(parent, target)
            if not set(cand.anchors) <= set(target.anchors):  # keep each source's evidence
                target = _with(target, anchors=tuple(sorted(set(target.anchors) | set(cand.anchors))))
                ctx.put_node(target, new=False)
            committed.append(target)
            notes.append(f"Converges with {target.node_id} (same question and conditions).")
        elif verdict == "new":
            node = _normalize(cand)
            ctx.put_node(node, new=True)
            ctx.add_edge(parent, node)
            committed.append(node)
        elif verdict in REVISITS:
            notes.append(f"Recurrence: {cand.node_id} repeats {target.node_id} "
                         f"(G{target.generation}, {target.status}); not added.")
            revisit_text = (f"The cascade revisited {target.node_id} "
                            f"(\"{target.question_or_approach}\", {target.status}) from {parent_id}.")
        elif verdict.startswith("parked"):
            notes.append(f"Parked {cand.node_id}: {detail}.")
        else:
            notes.append(f"Rejected {cand.node_id}: {detail}.")
        dispositions.append({"node_id": cand.node_id, "disposition": "created" if verdict == "new" else verdict,
                             "target": target.node_id if target else None, "detail": detail})

    grew = any(d["disposition"] in ("created", "merge") for d in dispositions)
    only_revisits = all(d["disposition"] in REVISITS for d in dispositions)
    if not grew and limit is None and only_revisits:
        ctx.closes.append(parent_id)
        notes.append("Expansion proposed only revisits; branch closed." if dispositions
                     else "Expansion found no further candidate; branch closed.")
    status = "expanded" if graph.children(parent_id) else parent.status
    if notes or status != parent.status:
        ctx.put_node(_with(parent, status=status, reason=_append_reason(parent.reason, notes)), new=False)

    if limit is not None:
        ctx.finish(*limit, park=True)
    else:
        ctx.stop_if_settled(revisit_text if parent_id in ctx.closes else None)
    nodes = [n.model_dump(mode="json") for n in committed]
    return nodes, {"kind": "advance", "parent_id": parent_id, "dispositions": dispositions}


def _classify(graph: _Graph, parent: CascadeNode, ancestors: set[str], cand: CascadeNode):
    """Return (verdict, existing node or None, detail) for one candidate."""
    if cand.generation != parent.generation + 1:
        return "invalid", None, f"generation G{cand.generation} does not follow G{parent.generation}"
    key = (canonical(cand.question_or_approach), canonical(cand.conditions))
    same_id = graph.nodes.get(cand.node_id)
    for anc in sorted(ancestors):
        node = graph.nodes[anc]
        if anc == cand.node_id or (canonical(node.question_or_approach), canonical(node.conditions)) == key:
            return "back_edge", node, f"it points back to ancestor {anc}"
    matches = [n for n in graph.nodes.values()
               if (canonical(n.question_or_approach), canonical(n.conditions)) == key]
    other_generation = [n for n in matches if n.generation != cand.generation]
    if other_generation:
        return "recurrence", other_generation[0], "it repeats a question from another generation"
    same_generation = sorted((n for n in matches if n.generation == cand.generation),
                             key=lambda n: (len(n.node_id), n.node_id))
    if same_generation:
        target = same_generation[0]  # shortest same-generation merge target
        if target.node_id in graph.children(parent.node_id):
            return "repeat", target, f"{parent.node_id} already points to it"
        return "merge", target, "equivalent question and conditions"
    if same_id is not None:
        return "invalid", None, f"node ID {cand.node_id} is already used by a different question"
    if cand.status not in NEW_NODE_STATUSES:
        return "invalid", None, f"a new node cannot start as {cand.status}"
    if cand.status == "mature" and not cand.anchors:
        return "invalid", None, "a mature node needs evidence anchors"
    return "new", None, "new question"


def _normalize(node: CascadeNode) -> CascadeNode:
    changes: dict[str, Any] = {"anchors": tuple(sorted(set(node.anchors)))}
    if node.generation == MAX_GENERATION and node.status != "mature":
        changes["status"] = "budget_frontier"
        changes["reason"] = _append_reason(node.reason, [
            "G3 is the last generation; unfinished work is parked at the generation limit."])
    return _with(node, **changes)


def _plant_root(ctx: _Context, candidates: tuple[CascadeNode, ...]):
    if ctx.graph.nodes:
        raise InvalidTransition("The run already has a root")
    if len(candidates) != 1 or candidates[0].generation != 0:
        raise InvalidTransition("The root must be exactly one G0 problem")
    root = candidates[0]
    if root.status not in UNFINISHED:
        raise InvalidTransition(f"The root cannot start as {root.status}")
    if len(_doc_ids(root.anchors)) > MAX_PAPERS:
        raise InvalidTransition(f"The root cites more than {MAX_PAPERS} papers")
    root = _normalize(root)
    ctx.put_node(root, new=True)
    return [root.model_dump(mode="json")], {"kind": "advance", "parent_id": None,
                                            "dispositions": [{"node_id": root.node_id, "disposition": "created"}]}


# --------------------------------------------------------------------------
# settle and reserve_papers
# --------------------------------------------------------------------------

def _settle(ctx: _Context, node_id: str, outcome: Outcome):
    ctx.require_running()
    node = ctx.graph.nodes.get(node_id)
    if node is None:
        raise NodeNotFound(f"Node {node_id} does not exist")
    if node_id in ctx.closed or node.status not in UNFINISHED:
        raise InvalidTransition(f"Node {node_id} is {node.status} and cannot be settled")
    if outcome.status == "mature" and not outcome.anchors:
        raise InvalidTransition("A mature outcome needs evidence anchors")
    search = outcome.search
    if outcome.status == "open_frontier" and search is not None and search.completed and search.supporting_passages:
        raise InvalidTransition("The search found supporting passages; settle as mature with anchors")

    # Validation is complete. Every step below writes.
    if len(ctx.papers() | _doc_ids(outcome.anchors)) > MAX_PAPERS:
        ctx.finish("budget_limit:papers", f"Evidence for {node_id} would exceed {MAX_PAPERS} papers.", park=True)
        return ctx.graph.nodes[node_id].model_dump(mode="json"), {"kind": "settle", "disposition": "parked_paper_budget"}

    if outcome.status == "mature":
        updated = _with(node, status="mature", reason=outcome.reason,
                        anchors=tuple(sorted(set(node.anchors) | set(outcome.anchors))))
        disposition = "mature"
    elif outcome.status == "open_frontier" and search is not None and search.completed:
        scope = (f"Search scope: terms {', '.join(search.terms)}; sources {search.source_set}; "
                 f"searched on {search.searched_on.isoformat()}; coverage {search.coverage}; "
                 f"supporting passages found: 0.")
        updated = _with(node, status=NO_EVIDENCE_STATUS,
                        reason=_append_reason(f"INSUFFICIENT_EVIDENCE: {outcome.reason}", [scope]))
        disposition = "insufficient_evidence"
    else:
        # A failed or unfinished search is never evidence that a question is open.
        updated = _with(node, status="unmined", reason=_append_reason(
            f"Retrieval failed: {outcome.reason}",
            ["No open frontier is recorded; this is not evidence that the question is unsolved."]))
        ctx.closes.append(node_id)
        disposition = "retrieval_failed"
    ctx.put_node(updated, new=False)
    ctx.stop_if_settled(None)
    return updated.model_dump(mode="json"), {"kind": "settle", "disposition": disposition}


def _reserve(ctx: _Context, node_id: str, doc_ids: tuple[str, ...]):
    ctx.require_running()
    node = ctx.graph.nodes.get(node_id)
    if node is None:
        raise NodeNotFound(f"Node {node_id} does not exist")
    if node_id in ctx.closed or not (node.status in UNFINISHED or node.status == "expanded"):
        raise InvalidTransition(f"Node {node_id} is {node.status}; nothing to reserve papers for")
    bad = [d for d in doc_ids if not _KEY.match(d)]
    if not doc_ids or bad:
        raise InvalidTransition(f"Invalid document IDs: {bad or 'none given'}")

    held = ctx.papers()
    new = [d for d in doc_ids if d not in held]
    if len(held) + len(new) > MAX_PAPERS:
        text = (f"Reserving {', '.join(new)} for {node_id} would exceed {MAX_PAPERS} distinct papers "
                f"({len(held)} already reserved or cited).")
        ctx.finish("budget_limit:papers", text, park=True)
        return {"refused": text}, {"kind": "reserve_papers", "node_id": node_id, "reserved_doc_ids": []}
    return {"reserved": list(doc_ids)}, {"kind": "reserve_papers", "node_id": node_id, "reserved_doc_ids": new}
