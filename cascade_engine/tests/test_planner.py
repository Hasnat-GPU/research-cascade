"""Tests for the cascade planner.

All runs below use RECORDED FIXTURES: an in-memory repository double and
hand-written candidate nodes. No model, network, database or credential is
used, except the optional PostgreSQL test, which runs only when
CASCADE_TEST_DSN is set. All paper content is FICTIONAL DEMO DATA.
"""
from __future__ import annotations

import os
import threading
import uuid
from datetime import date
from pathlib import Path

import pytest

from cascade_engine import (
    BudgetExhausted, InMemoryRepository, InvalidTransition, OperationConflict, Outcome,
    RunNotRunning, SearchScope, advance, reserve_papers, select_next, settle,
)
from cascade_engine.repository import JournalEntry
from contracts.schemas import CascadeNode

FICTION = "FICTIONAL DEMO DATA."
_OPS = uuid.UUID("0b8e3a52-61c9-4d0a-9d55-3f0d2b6f9a01")


def op(label: str) -> str:
    """Stable operation ID for a step label, so reruns reuse the same IDs."""
    return str(uuid.uuid5(_OPS, label))


def new_run(run_id: str | None = None) -> tuple[InMemoryRepository, str]:
    repo = InMemoryRepository()
    run_id = run_id or str(uuid.uuid4())
    repo.create_run(run_id)
    return repo, run_id


def node(run_id, node_id, generation, text, conditions="any setting", status="active",
         anchors=(), reason=None) -> CascadeNode:
    return CascadeNode(
        run_id=run_id, node_id=node_id, generation=generation,
        kind="problem" if generation % 2 == 0 else "solution",
        question_or_approach=text, conditions=conditions, status=status,
        reason=reason or f"Proposed by the harness fixture. {FICTION}", anchors=tuple(anchors),
    )


def plant(repo, run_id, text="Does retrieval improve accuracy?"):
    return advance(run_id, None, [node(run_id, "root", 0, text)], op(f"{run_id}:root"), repo)[0]


def run_state_events(repo, run_id):
    return [e.payload for e in repo.events(run_id) if e.kind == "run.state"]


def show(title, repo, run_id):
    """User-visible trace of a recorded fixture run."""
    nodes, edges = repo.graph(run_id)
    print(f"\n=== {title} [RECORDED FIXTURE - {FICTION}] ===")
    for n in sorted(nodes.values(), key=lambda n: (n.generation, n.node_id)):
        print(f"  G{n.generation} {n.node_id:<14} {n.status:<16} anchors={list(n.anchors)}")
        print(f"     reason: {n.reason}")
    print(f"  edges: {edges}")
    for e in repo.events(run_id):
        detail = e.payload.get("node_id") or e.payload.get("child_id") or e.payload.get("reason")
        print(f"  event {e.seq:>2} {e.kind:<12} {detail}")
    print(f"  run state: {repo.run_state(run_id)}")


# --------------------------------------------------------------------------
# Common demo scenario (fictional): supported short-document finding,
# long-document follow-up with no supporting passage, then a revisit.
# --------------------------------------------------------------------------

SHORT = "short documents (under 2,000 tokens)"
LONG = "long documents (over 20,000 tokens)"


def expect_next(repo, run_id, node_id, check):
    if check:
        assert select_next(run_id, repo).node_id == node_id


def demo_revisit(repo, run_id, check=True):
    plant(repo, run_id, "Does retrieval method R improve answer accuracy?")
    reserve_papers(run_id, "root", ["sample-paper"], op("demo:reserve"), repo)
    advance(run_id, "root", [node(
        run_id, "g1-method-r", 1, "Retrieval method R", SHORT, anchors=["[sample-paper:p4-table2]"],
        reason=f"Supported: the sample paper reports +6.1 accuracy points on short documents. {FICTION}",
    )], op("demo:g1"), repo)
    expect_next(repo, run_id, "g1-method-r", check)
    advance(run_id, "g1-method-r", [node(
        run_id, "g2-long-docs", 2, "Does method R improve accuracy on long documents?", LONG,
        status="unmined", anchors=["[sample-paper:p6-limits]"],
        reason=f"Follow-up: the sample paper tests only short documents. {FICTION}",
    )], op("demo:g2"), repo)
    expect_next(repo, run_id, "g2-long-docs", check)
    settle(run_id, "g2-long-docs", Outcome(
        status="open_frontier",
        reason=f"No passage in the sample corpus reports method R on long documents. {FICTION}",
        search=SearchScope(terms=("method R long documents", "method R 20,000 tokens"),
                           source_set="fictional sample corpus (1 paper)", searched_on=date(2026, 12, 2),
                           coverage="all indexed chunks of the sample corpus", completed=True,
                           supporting_passages=0),
    ), op("demo:settle-g2"), repo)
    expect_next(repo, run_id, "root", check)
    advance(run_id, "root", [], op("demo:root-again"), repo)  # corpus holds no second approach
    expect_next(repo, run_id, "g1-method-r", check)
    # The cascade proposes the same follow-up again (different case and punctuation).
    advance(run_id, "g1-method-r", [node(
        run_id, "g2-long-docs-again", 2, "does method R improve accuracy on LONG documents", LONG.upper(),
        status="unmined",
    )], op("demo:g2-again"), repo)


def test_demo_revisit_ends_run_with_explicit_reason():
    repo, run_id = new_run()
    demo_revisit(repo, run_id)
    show("Demo 1: revisiting the same gap ends the run", repo, run_id)
    nodes, _ = repo.graph(run_id)
    assert nodes["g1-method-r"].anchors == ("[sample-paper:p4-table2]",)  # supported finding kept
    assert nodes["g1-method-r"].reason.startswith("Supported:")
    follow_up = nodes["g2-long-docs"]
    assert follow_up.status == "open_frontier" and follow_up.reason.startswith("INSUFFICIENT_EVIDENCE")
    assert "fictional sample corpus" in follow_up.reason
    assert "g2-long-docs-again" not in nodes
    assert repo.run_state(run_id) == "completed"
    [stop] = run_state_events(repo, run_id)
    assert stop["reason"].startswith("revisited_gap: The cascade revisited g2-long-docs")
    assert select_next(run_id, repo) is None


def test_demo_budget_limit_ends_run_with_explicit_reason():
    repo, run_id = new_run()
    plant(repo, run_id)
    for i in range(10):
        reserve_papers(run_id, "root", [f"paper-{i}"], op(f"{run_id}:r{i}"), repo)
    with pytest.raises(BudgetExhausted, match="exceed 10 distinct papers"):
        reserve_papers(run_id, "root", ["paper-10"], op(f"{run_id}:r10"), repo)
    show("Demo 2: reaching the paper budget ends the run", repo, run_id)
    [stop] = run_state_events(repo, run_id)
    assert stop["reason"].startswith("budget_limit:papers")
    assert repo.graph(run_id)[0]["root"].status == "budget_frontier"
    with pytest.raises(RunNotRunning):
        advance(run_id, "root", [node(run_id, "late", 1, "Late approach")], op(f"{run_id}:late"), repo)


# --------------------------------------------------------------------------
# Ticket acceptance criteria
# --------------------------------------------------------------------------

def test_two_g1_approaches_converge_and_distinct_populations_stay_separate():
    repo, run_id = new_run()
    plant(repo, run_id)
    advance(run_id, "root", [node(run_id, "g1-a", 1, "Dense retrieval", anchors=["[paper-a:p2]"]),
                             node(run_id, "g1-b", 1, "Sparse retrieval", anchors=["[paper-b:p3]"])],
            op("conv:g1"), repo)
    limit = "Accuracy falls when the answer spans many passages"
    [shared] = advance(run_id, "g1-a", [node(run_id, "g2-span", 2, limit, LONG, anchors=["[paper-a:p7]"])],
                       op("conv:a"), repo)
    merged = advance(run_id, "g1-b", [
        node(run_id, "g2-span-b", 2, limit + ".", LONG.capitalize(), anchors=["[paper-b:p9]"]),
        node(run_id, "g2-span-med", 2, limit, "clinical notes population", anchors=["[paper-b:p9]"]),
    ], op("conv:b"), repo)
    nodes, edges = repo.graph(run_id)
    assert merged[0].node_id == "g2-span" == shared.node_id
    assert ("g1-a", "g2-span") in edges and ("g1-b", "g2-span") in edges
    assert "g2-span-b" not in nodes
    assert nodes["g2-span"].anchors == ("[paper-a:p7]", "[paper-b:p9]")  # both sources preserved
    assert ("g1-b", "g2-span-med") in edges  # different population: separate node


def test_back_edge_is_rejected_and_recorded_on_parent():
    repo, run_id = new_run()
    plant(repo, run_id)
    advance(run_id, "root", [node(run_id, "g1-a", 1, "Dense retrieval")], op("back:g1"), repo)
    before = repo.graph(run_id)
    result = advance(run_id, "g1-a", [
        node(run_id, "root", 2, "Some other text"),                    # points at the ancestor by ID
        node(run_id, "g2-loop", 2, "Does retrieval improve accuracy?"),  # repeats the G0 question
    ], op("back:loop"), repo)
    nodes, edges = repo.graph(run_id)
    assert result == ()
    assert edges == before[1]
    assert set(nodes) == set(before[0])
    assert nodes["g1-a"].reason.count("Recurrence:") == 2


def test_third_child_is_parked_with_reason_on_parent():
    repo, run_id = new_run()
    plant(repo, run_id)
    advance(run_id, "root", [node(run_id, f"g1-{x}", 1, f"Approach {x}") for x in "abc"], op("cap"), repo)
    nodes, edges = repo.graph(run_id)
    assert [c for p, c in edges if p == "root"] == ["g1-a", "g1-b"]
    assert "Parked g1-c: root already has 2 children." in nodes["root"].reason
    assert repo.run_state(run_id) == "running"


def build_eleven(repo, run_id):
    plant(repo, run_id)
    advance(run_id, "root", [node(run_id, "a", 1, "Approach A"), node(run_id, "b", 1, "Approach B")],
            op(f"{run_id}:g1"), repo)
    for p in "ab":
        advance(run_id, p, [node(run_id, f"{p}1", 2, f"Limit {p}1"), node(run_id, f"{p}2", 2, f"Limit {p}2")],
                op(f"{run_id}:{p}"), repo)
    for p in ("a1", "a2", "b1", "b2"):
        advance(run_id, p, [node(run_id, f"{p}x", 3, f"Response {p}x", status="unmined")],
                op(f"{run_id}:{p}x"), repo)
    assert len(repo.graph(run_id)[0]) == 11


@pytest.mark.parametrize("attempt", range(10))
def test_racing_expansions_at_eleven_nodes_end_with_at_most_twelve(attempt):
    repo, run_id = new_run()
    build_eleven(repo, run_id)
    barrier, results, errors = threading.Barrier(2), {}, []

    def expand(parent):
        barrier.wait()
        try:
            results[parent] = advance(run_id, parent, [node(run_id, f"{parent}y", 3, f"Response {parent}y")],
                                      op(f"{run_id}:{parent}y"), repo)
        except Exception as error:  # noqa: BLE001 - recorded for the assertion below
            errors.append(error)

    threads = [threading.Thread(target=expand, args=(p,)) for p in ("a1", "b1")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    nodes, _ = repo.graph(run_id)
    assert len(nodes) == 12
    assert not errors and sorted(len(r) for r in results.values()) == [0, 1]
    [stop] = run_state_events(repo, run_id)
    assert stop["reason"].startswith("budget_limit:nodes")


def test_replay_produces_identical_edges_and_counts():
    run_id = str(uuid.UUID("11111111-2222-4333-8444-555555555555"))
    first, _ = new_run(run_id)
    second, _ = new_run(run_id)
    demo_revisit(first, run_id)
    demo_revisit(second, run_id)
    assert first.graph(run_id) == second.graph(run_id)
    assert [(e.seq, e.event_id, e.kind, e.payload) for e in first.events(run_id)] == \
           [(e.seq, e.event_id, e.kind, e.payload) for e in second.events(run_id)]
    # Re-sending every operation to the same store changes nothing.
    count = len(first.events(run_id))
    demo_revisit(first, run_id, check=False)
    assert len(first.events(run_id)) == count
    assert first.graph(run_id) == second.graph(run_id)


def test_g3_unfinished_work_becomes_budget_frontier():
    repo, run_id = new_run()
    build_eleven(repo, run_id)
    nodes, _ = repo.graph(run_id)
    for g3 in ("a1x", "a2x", "b1x", "b2x"):
        assert nodes[g3].status == "budget_frontier"
        assert "generation limit" in nodes[g3].reason
    with pytest.raises(InvalidTransition, match="budget_frontier"):
        advance(run_id, "a1x", [], op("g3:expand"), repo)


def test_failed_retrieval_cannot_create_open_frontier():
    repo, run_id = new_run()
    plant(repo, run_id)
    advance(run_id, "root", [node(run_id, "g1-a", 1, "A"), node(run_id, "g1-b", 1, "B")], op("fail:g1"), repo)
    unfinished_search = SearchScope(terms=("method R",), source_set="sample corpus", searched_on=date(2026, 12, 2),
                                    coverage="page 1 only", completed=False, supporting_passages=0)
    a = settle(run_id, "g1-a", Outcome(status="open_frontier", reason="Search timed out.",
                                       search=unfinished_search), op("fail:a"), repo)
    b = settle(run_id, "g1-b", Outcome(status="retrieval_failed", reason="Download refused."), op("fail:b"), repo)
    nodes, _ = repo.graph(run_id)
    assert a.status == b.status == "unmined"
    assert not any(n.status == "open_frontier" for n in nodes.values())
    assert "not evidence that the question is unsolved" in a.reason
    [stop] = run_state_events(repo, run_id)
    assert stop["reason"].startswith("all_settled") and "g1-a, g1-b" in stop["reason"]


# --------------------------------------------------------------------------
# Recovery and idempotency
# --------------------------------------------------------------------------

def test_interrupted_mutation_rolls_back_and_retry_completes():
    repo, run_id = new_run()
    plant(repo, run_id)
    before = (repo.graph(run_id), len(repo.events(run_id)))
    repo.crash_on_event = 2  # die after the node event, before the edge event
    with pytest.raises(RuntimeError, match="simulated worker crash"):
        advance(run_id, "root", [node(run_id, "g1-a", 1, "A")], op("crash"), repo)
    assert (repo.graph(run_id), len(repo.events(run_id))) == before
    [created] = advance(run_id, "root", [node(run_id, "g1-a", 1, "A")], op("crash"), repo)
    assert created.node_id == "g1-a" and ("root", "g1-a") in repo.graph(run_id)[1]


@pytest.mark.parametrize("state", ["reserved", "unknown"])
def test_mismatched_pending_operation_is_refused(state):
    repo, run_id = new_run()
    plant(repo, run_id)
    claimed = op("claimed")
    with repo.transaction(run_id) as tx:  # the harness journals the claim, then the worker dies
        tx.put_journal(JournalEntry(claimed, state, "0" * 64, {"kind": "claim"}))
    with pytest.raises(OperationConflict):
        advance(run_id, "root", [node(run_id, "g1-a", 1, "A")], claimed, repo)
    assert repo.journal(run_id)[claimed].state == state
    assert "g1-a" not in repo.graph(run_id)[0]


def test_reused_operation_id_with_different_content_is_refused():
    repo, run_id = new_run()
    plant(repo, run_id)
    advance(run_id, "root", [node(run_id, "g1-a", 1, "A")], op("same"), repo)
    with pytest.raises(OperationConflict):
        advance(run_id, "root", [node(run_id, "g1-b", 1, "B")], op("same"), repo)


def test_failed_operation_replays_the_same_error():
    repo, run_id = new_run()
    with pytest.raises(InvalidTransition):
        advance(run_id, None, [node(run_id, "g1", 1, "Not a root")], op("bad-root"), repo)
    with pytest.raises(InvalidTransition):
        advance(run_id, None, [node(run_id, "g1", 1, "Not a root")], op("bad-root"), repo)
    assert repo.journal(run_id)[op("bad-root")].state == "failed"
    assert repo.graph(run_id) == ({}, [])


# --------------------------------------------------------------------------
# Live dependency: PostgreSQL (skipped unless CASCADE_TEST_DSN is set)
# --------------------------------------------------------------------------

@pytest.mark.skipif(not os.environ.get("CASCADE_TEST_DSN"), reason="needs a disposable PostgreSQL 16 in CASCADE_TEST_DSN")
def test_postgres_repository_runs_the_demo():
    psycopg = pytest.importorskip("psycopg")
    from cascade_engine import PostgresRepository

    dsn = os.environ["CASCADE_TEST_DSN"]
    schema = Path(__file__).resolve().parents[2] / "contracts" / "db_schema.sql"
    run_id, workspace = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(dsn, autocommit=True) as conn:
        if conn.execute("SELECT to_regnamespace('research')").fetchone()[0] is None:
            conn.execute(schema.read_text())
        conn.execute("SET search_path = research")
        conn.execute("INSERT INTO workspaces VALUES (%s, %s)", (workspace, str(uuid.uuid4())))
        conn.execute("INSERT INTO runs (run_id, workspace_id, request_id, question, harness_sha256, state) "
                     "VALUES (%s, %s, %s, 'demo', %s, 'running')", (run_id, workspace, str(uuid.uuid4()), "0" * 64))
        conn.execute("INSERT INTO documents VALUES (%s, 'sample-paper', 'https://example.org/sample', %s, 'k')",
                     (run_id, "1" * 64))
        for chunk, page in (("p4-table2", 4), ("p6-limits", 6)):
            conn.execute("INSERT INTO chunks VALUES (%s, 'sample-paper', %s, %s, %s)",
                         (run_id, chunk, page, FICTION))
    repo = PostgresRepository(lambda: psycopg.connect(dsn))
    demo_revisit(repo, run_id)
    with psycopg.connect(dsn) as conn:
        state = conn.execute("SELECT state FROM research.runs WHERE run_id=%s", (run_id,)).fetchone()[0]
        reason = conn.execute("SELECT payload->>'reason' FROM research.events WHERE run_id=%s AND kind='run.state'",
                              (run_id,)).fetchone()[0]
    assert state == "completed" and reason.startswith("revisited_gap")
