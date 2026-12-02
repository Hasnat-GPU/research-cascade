"""Tests for grounding_verifier. All evidence below is FICTIONAL DEMO DATA (recorded fixture).

Demo: python -m grounding_verifier.tests.test_verifier
Tests: python -m pytest grounding_verifier/tests -v
"""
import operator
import socket
from decimal import Decimal

import pytest
from pydantic import ValidationError

from contracts.schemas import (
    Claim,
    GroundingVerificationResult,
    IndexedChunk,
    ReviewerVerdict,
    RunIndex,
    SuperVLTableRow,
    UltraSynthesisSection,
)
from grounding_verifier.verifier import check

FIXTURE_LABEL = "FICTIONAL DEMO DATA - recorded fixture, not live inference"

RUN_A = "11111111-1111-4111-8111-111111111111"
RUN_B = "22222222-2222-4222-8222-222222222222"
DOC = "demo-paper"
SHA_A = "a" * 64
SHA_OTHER = "b" * 64


def chunk(chunk_id, page_num, evidence):
    return IndexedChunk(doc_id=DOC, chunk_id=chunk_id, page_num=page_num, evidence=evidence)


def verdict(run_id, claim_text, anchors, source_sha256, decision, reviewer_id=""):
    return ReviewerVerdict(run_id=run_id, claim_text=claim_text, anchors=anchors, source_sha256=source_sha256,
                           verdict=decision, reviewer_id=reviewer_id)


C1 = chunk(
    "c1", 3,
    "[FICTIONAL DEMO DATA] On short documents, re-ranking raised answer accuracy to 0.78. "
    "Re-ranking improved accuracy on short documents.",
)
C2 = chunk(
    "c2", 4,
    "[FICTIONAL DEMO DATA] Table 2 reports accuracy and latency. "
    "Median retrieval latency on short documents was 0.05 s.",
)
C3 = chunk("c3", 4, "[FICTIONAL DEMO DATA] Figure 3: latency plot; the axis scale is unreadable.")
C9_OTHER_RUN = chunk("c9", 5, "[FICTIONAL DEMO DATA] A passage that exists only in another run.")

INDEX_A = RunIndex(run_id=RUN_A, documents={DOC: SHA_A}, chunks=[C1, C2, C3])
INDEX_B = RunIndex(run_id=RUN_B, documents={DOC: SHA_A}, chunks=[C1, C2, C9_OTHER_RUN])

A1, A2, A3 = f"[{DOC}:c1]", f"[{DOC}:c2]", f"[{DOC}:c3]"


def row(anchor=A2, figure="table-2", bbox=(0.1, 0.40, 0.9, 0.45), metric="median retrieval latency",
        value="0.05", unit="s", conditions="short documents, batch size 1", legible=True):
    return SuperVLTableRow(
        anchor=anchor, figure_id=figure, page_num=4, bbox=bbox, metric_name=metric,
        value=None if value is None else Decimal(value), unit=unit, conditions=conditions, legible=legible,
    )


ACCURACY = row(bbox=(0.1, 0.20, 0.9, 0.25), metric="answer accuracy", value="0.78", unit="fraction",
               conditions="short documents, English QA set")
LATENCY_005 = row()
LATENCY_05 = row(bbox=(0.1, 0.45, 0.9, 0.50), value="0.5", conditions="long documents, batch size 1")
ILLEGIBLE = row(anchor=A3, figure="figure-3", bbox=(0.2, 0.2, 0.8, 0.7), metric="latency", value=None, legible=False)
STORED_ROWS = (ACCURACY, LATENCY_005, LATENCY_05, ILLEGIBLE)


# --- Anchor validity -------------------------------------------------------

def test_valid_anchor_resolves_to_intended_passage():
    chunk = INDEX_A.resolve(A1)
    assert chunk == C1
    assert chunk.page_num == 3
    assert "raised answer accuracy to 0.78" in chunk.evidence


def test_fabricated_anchor_fails_and_support_is_not_evaluated():
    claim = Claim(text="Re-ranking improves accuracy on long documents. [demo-paper:c7]", anchors=(f"[{DOC}:c7]",))
    result = check(claim, INDEX_A, STORED_ROWS, None)
    assert result.anchors_exist is False
    assert result.support == "pending"
    assert not result.releasable
    assert "[demo-paper:c7]" in result.reason


def test_same_chunk_id_from_another_run_fails():
    claim = Claim(text="A passage from run B. [demo-paper:c9]", anchors=(f"[{DOC}:c9]",))
    assert check(claim, INDEX_B, (), None).anchors_exist is True  # exists in run B
    assert check(claim, INDEX_A, (), None).anchors_exist is False  # not in run A


def test_index_is_frozen():
    with pytest.raises(ValidationError):
        INDEX_A.run_id = RUN_B
    with pytest.raises(TypeError):
        operator.setitem(INDEX_A.chunks, (DOC, "c99"), C1)
    with pytest.raises(ValidationError):  # a chunk must belong to a document of this run
        RunIndex(run_id=RUN_A, documents={}, chunks=[C1])


# --- Anchor validity is separate from support --------------------------------

def test_existing_anchor_with_pending_support_stays_pending():
    claim = Claim(text="Re-ranking helps on short documents. [demo-paper:c1]", anchors=(A1,))
    result = check(claim, INDEX_A, STORED_ROWS, None)
    assert (result.anchors_exist, result.numbers_match, result.support) == (True, True, "pending")
    assert not result.releasable


def test_quoted_finding_with_reversed_conclusion_fails():
    misquote = Claim(text='"Re-ranking did not improve accuracy on short documents." [demo-paper:c1]', anchors=(A1,))
    result = check(misquote, INDEX_A, STORED_ROWS, None)
    assert result.anchors_exist is True  # the passage exists ...
    assert result.support == "refuted"  # ... but does not say this
    assert not result.releasable

    twisted = Claim(
        text='The paper says "Re-ranking improved accuracy on short documents." so re-ranking does not help. '
             "[demo-paper:c1]",
        anchors=(A1,),
    )
    result = check(twisted, INDEX_A, STORED_ROWS, None)
    assert result.anchors_exist is True
    assert result.support == "pending"  # exact quote, own conclusion: needs a reviewer
    assert not result.releasable


def test_reviewer_verdict_counts_only_when_bound_to_this_claim():
    claim = Claim(text="Re-ranking helps on short documents. [demo-paper:c1]", anchors=(A1,))
    good = verdict(RUN_A, claim.text, (A1,), {DOC: SHA_A}, "confirmed", "reviewer-synthetic")
    assert check(claim, INDEX_A, (), good).support == "confirmed"
    assert check(claim, INDEX_A, (), good).releasable

    stale = [
        verdict(RUN_B, claim.text, (A1,), {DOC: SHA_A}, "confirmed"),
        verdict(RUN_A, "Re-ranking helps.", (A1,), {DOC: SHA_A}, "confirmed"),
        verdict(RUN_A, claim.text, (A1, A2), {DOC: SHA_A}, "confirmed"),
        verdict(RUN_A, claim.text, (A1,), {DOC: SHA_OTHER}, "confirmed"),
    ]
    for item in stale:
        result = check(claim, INDEX_A, (), item)
        assert result.support == "pending", item
        assert "verdict ignored" in result.reason

    refuted = verdict(RUN_A, claim.text, (A1,), {DOC: SHA_A}, "refuted")
    assert check(claim, INDEX_A, (), refuted).support == "refuted"


def test_shared_index_and_verdict_round_trip_without_changing_meaning():
    claim = Claim(text="Re-ranking helps on short documents. [demo-paper:c1]", anchors=(A1,))
    good = verdict(RUN_A, claim.text, (A1,), {DOC: SHA_A}, "confirmed", "reviewer-synthetic")
    index_back = RunIndex.model_validate_json(INDEX_A.model_dump_json())
    verdict_back = ReviewerVerdict.model_validate_json(good.model_dump_json())
    assert index_back == INDEX_A and verdict_back == good
    assert index_back.resolve(A1) == C1
    assert check(claim, index_back, STORED_ROWS, verdict_back) == check(claim, INDEX_A, STORED_ROWS, good)


# --- Table checks ------------------------------------------------------------

LATENCY_QUOTE = '"Median retrieval latency on short documents was 0.05 s." [demo-paper:c2]'


def test_exact_quote_and_005_cell_pass():
    claim = Claim(text=LATENCY_QUOTE, anchors=(A2,), numeric_rows=(LATENCY_005,))
    result = check(claim, INDEX_A, STORED_ROWS, None)
    assert (result.anchors_exist, result.numbers_match, result.support) == (True, True, "confirmed")
    assert result.releasable


@pytest.mark.parametrize(
    "case, claimed_row",
    [
        ("0.5 s written at the 0.05 s cell", row(value="0.5")),
        ("0.5 s cell cited with the 0.05 s conditions",
         row(bbox=(0.1, 0.45, 0.9, 0.50), value="0.5")),
        ("wrong population", row(conditions="long documents, batch size 1")),
        ("corrected unit", row(unit="ms")),
        ("wrong metric", row(metric="mean retrieval latency")),
        ("illegible axis", row(anchor=A3, figure="figure-3", bbox=(0.2, 0.2, 0.8, 0.7), metric="latency")),
        ("crop that was never extracted", row(bbox=(0.0, 0.0, 0.1, 0.1))),
    ],
)
def test_numeric_traps_fail(case, claimed_row):
    number = str(claimed_row.value)
    claim = Claim(text=f"Median latency was {number} s. {claimed_row.anchor}", anchors=(claimed_row.anchor,),
                  numeric_rows=(claimed_row,))
    result = check(claim, INDEX_A, STORED_ROWS, None)
    assert result.anchors_exist is True, case
    assert result.numbers_match is False, case
    assert not result.releasable, case


def test_number_missing_from_numeric_rows_is_flagged_for_review():
    claim = Claim(text="Accuracy rose to 0.78 on short documents. [demo-paper:c1]", anchors=(A1,))
    result = check(claim, INDEX_A, STORED_ROWS, None)
    assert result.numbers_match is False
    assert "0.78" in result.reason and "flagged for review" in result.reason


def test_anchor_and_node_ids_are_not_mistaken_for_numbers():
    claim = Claim(text="Node G2 cites passage c2. [demo-paper:c2]", anchors=(A2,))
    assert check(claim, INDEX_A, (), None).numbers_match is True


# --- Isolation and wire format ----------------------------------------------

def test_no_network_calls_during_checks(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("network call attempted")

    for name in ("create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    for claim, _ in demo_claims():
        check(claim, INDEX_A, STORED_ROWS, None)


def test_result_round_trips_as_json():
    claim = Claim(text=LATENCY_QUOTE, anchors=(A2,), numeric_rows=(LATENCY_005,))
    wire = check(claim, INDEX_A, STORED_ROWS, None).model_dump(mode="json")
    assert GroundingVerificationResult.model_validate(wire).releasable


# --- Common demo scenario -----------------------------------------------------

def demo_claims():
    finding = Claim(text='"On short documents, re-ranking raised answer accuracy to 0.78." [demo-paper:c1] '
                         "[demo-paper:c2]", anchors=(A1, A2), numeric_rows=(ACCURACY,))
    follow_up = Claim(text="Re-ranking also raises accuracy on long documents. [demo-paper:c7]",
                      anchors=(f"[{DOC}:c7]",))
    return [(finding, "Supported finding (short documents)"), (follow_up, "Follow-up (long documents)")]


def demo_results():
    return [(label, check(claim, INDEX_A, STORED_ROWS, None)) for claim, label in demo_claims()]


def test_demo_scenario_keeps_finding_and_marks_follow_up_insufficient():
    (_, finding), (_, follow_up) = demo_results()
    assert finding.releasable
    assert not follow_up.releasable and not follow_up.anchors_exist
    section = UltraSynthesisSection(
        status="INSUFFICIENT_EVIDENCE", verified_evidence=(finding.claim,), analytical_synthesis=(),
        missing=("No passage in the sample corpus reports long-document results. " + follow_up.reason,),
    )
    assert section.verified_evidence[0] == finding.claim


if __name__ == "__main__":
    print(f"*** {FIXTURE_LABEL} ***")
    print(f"Run index {INDEX_A.run_id}: {len(INDEX_A.chunks)} passages from '{DOC}'\n")
    print(f"Resolve {A1} -> page {INDEX_A.resolve(A1).page_num}: {INDEX_A.resolve(A1).evidence}")
    print(f"Resolve [{DOC}:c7] -> {INDEX_A.resolve(f'[{DOC}:c7]')}\n")
    for label, result in demo_results():
        print(f"{label}: {result.claim.text}")
        print(f"  anchors_exist={result.anchors_exist} numbers_match={result.numbers_match} "
              f"support={result.support} releasable={result.releasable}")
        print(f"  reason: {result.reason}\n")
    print("Follow-up status: INSUFFICIENT_EVIDENCE (no supporting passage in the sample corpus).")
    print(f"*** {FIXTURE_LABEL} ***")
