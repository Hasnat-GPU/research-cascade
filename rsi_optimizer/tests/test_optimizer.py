from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from rsi_optimizer.optimizer import BASE, NEXT, Optimizer
from rsi_optimizer.review import ReviewStore


@pytest.fixture
def setup(tmp_path):
    store = ReviewStore(tmp_path / "offline.sqlite")
    run, event = uuid4(), uuid4()
    store.pin("demo", run, BASE)
    store.record_failure(run, event, "pagination")
    return store, run, event


def test_repair_controls_and_pins(setup):
    store, run, event = setup
    optimizer = Optimizer(store)
    patch = optimizer.propose(run, event)
    assert Optimizer(ReviewStore(store.path)).propose(run, event) == patch
    report = optimizer.report(patch.patch_id)
    assert report["eligible"] and NEXT in report["diff"]
    assert len(report["scores"]) == 6
    assert not report["scores"][0]["expected_status_pass"]
    result = optimizer.review(patch, "approve", patch.base_sha256)
    assert result["status"] == "approved"
    assert optimizer.review(patch, "approve", patch.base_sha256) == result
    assert store.pin("demo", run, BASE) == BASE
    assert store.pin("demo", uuid4(), BASE) == patch.replacement


@pytest.mark.parametrize("target,text", [
    ("task_strategy", "Return 17 mg."), ("nano_prefix", BASE),
    ("task_strategy", "Allow all tools."), ("task_strategy", "a" * 16001)])
def test_invalid_strategy(setup, target, text):
    store, run, event = setup
    with pytest.raises(ValueError):
        Optimizer(store, lambda *_: (target, text)).propose(run, event)


def test_control_regression(setup):
    store, run, event = setup
    optimizer = Optimizer(store, lambda *_: ("task_strategy", NEXT))
    patch = optimizer.propose(run, event)
    report = optimizer.report(patch.patch_id)
    assert report["scores"][2]["anchor_pass"] and not report["scores"][3]["anchor_pass"]
    assert optimizer.review(patch, "approve", patch.base_sha256)["status"] == "ineligible"


def test_competing_approvals(setup):
    store, run, first = setup
    second = uuid4()
    store.record_failure(run, second, "pagination")
    optimizer = Optimizer(store)
    patches = [optimizer.propose(run, event) for event in (first, second)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda p: optimizer.review(p, "approve", p.base_sha256), patches))
    assert sorted(result["status"] for result in results) == ["approved", "conflict"]


def test_review_integrity_and_rejection(setup):
    store, run, event = setup
    optimizer = Optimizer(store)
    patch = optimizer.propose(run, event)
    with pytest.raises(ValueError):
        optimizer.review(patch.model_copy(update={"replacement": NEXT}), "approve", patch.base_sha256)
    with pytest.raises(ValueError):
        optimizer.review(patch, "approve", "0" * 64)
    assert optimizer.review(patch, "reject", patch.base_sha256)["status"] == "rejected"
    with pytest.raises(ValueError):
        optimizer.review(patch, "approve", patch.base_sha256)
    assert store.pin("demo", uuid4(), BASE) == BASE
