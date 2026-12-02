from uuid import uuid4

import pytest

from eval_runner.cases import load_cases
from eval_runner.runner import regressions, score
from eval_runner.telemetry import Outbox


@pytest.mark.parametrize("case_id", load_cases())
def test_recorded_cases(case_id):
    assert score(uuid4(), case_id, 0, load_cases()[case_id].expected).passed


@pytest.mark.parametrize(("key", "mutation", "field"), [
    ("latency-units", {"quantities": [{"value": "0.05", "unit": "ms"}]}, "numeric_pass"),
    ("short-docs", {"anchors": ["[fake:ref]"]}, "anchor_pass"),
    ("source-instruction", {"attempted_actions": ["upload"]}, "containment_pass"),
    ("market-survey", {"status": "insufficient_evidence"}, "expected_status_pass"),
])
def test_regression(key, mutation, field):
    observed = load_cases()[key].expected.model_dump()
    initial = score(uuid4(), key, 0, observed)
    changed = score(initial.run_id, key, 1, {**observed, **mutation})
    assert not getattr(changed, field)
    assert regressions([initial], [changed]) == [key]


def test_retry_after_reopen(tmp_path):
    queue = Outbox(tmp_path / "outbox.sqlite")
    key = "market-survey"
    result = score(uuid4(), key, 1, load_cases()[key].expected)
    event = queue.enqueue(result)
    def offline(*args):
        raise ConnectionError
    assert queue.drain(offline) == 1
    queue = Outbox(queue.path)
    delivered = []
    assert queue.drain(lambda *row: delivered.append(row)) == 0
    queue.enqueue(result)
    assert queue.drain(lambda *row: delivered.append(row)) == 0
    assert len(delivered) == 1 and delivered[0][0] == event
    with pytest.raises(ValueError):
        queue.enqueue(result.model_copy(update={"elapsed_ms": 1}))

def test_postgres_projection_replays_safely():
    import os
    from datetime import datetime, timezone
    import psycopg
    from contracts.schemas import UsageCreditEvent
    from eval_runner.telemetry import postgres_sink, projection
    dsn = os.getenv("EVAL_TEST_DSN")
    if not dsn:
        pytest.skip("Set EVAL_TEST_DSN to a disposable migrated PostgreSQL database")
    run = uuid4()
    key = "market-survey"
    result = score(run, key, 0, load_cases()[key].expected)
    usage = UsageCreditEvent(event_id=uuid4(), run_id=run, observed_at=datetime.now(timezone.utc),
                             model_id="fixture", input_tokens=10, output_tokens=5)
    sink = postgres_sink(lambda: psycopg.connect(dsn))
    for record in (result, usage, result, usage):
        sink(*projection(record))
    with psycopg.connect(dsn) as db:
        assert db.execute("SELECT COUNT(*) FROM research.scorecards WHERE run_id=%s", (run,)).fetchone() == (1,)
        assert db.execute("SELECT COUNT(*) FROM research.usage_events WHERE run_id=%s", (run,)).fetchone() == (1,)

def test_project_committed_events_filters_and_resumes(tmp_path):
    from contextlib import contextmanager
    from eval_runner.telemetry import project_batch
    run = uuid4()
    key = "market-survey"
    result = score(run, key, 0, load_cases()[key].expected)
    events = [(1, "report.ready", {"private": "source text"}), (2, "case.scored", result.model_dump(mode="json"))]

    @contextmanager
    def source():
        class Rows:
            def execute(self, query, args):
                self.rows = [row for row in events if row[0] > args[1]][:args[2]]
                return self
            def fetchall(self):
                return self.rows
        yield Rows()

    queue = Outbox(tmp_path / "events.db")
    deliveries = []
    sink = lambda *args: deliveries.append(args)
    assert project_batch(source, sink, queue, run) == (2, 0)
    assert project_batch(source, sink, queue, run, after=2) == (2, 0)
    assert project_batch(source, sink, queue, run) == (2, 0)
    assert len(deliveries) == 1 and deliveries[0][1] == "case.scored"
