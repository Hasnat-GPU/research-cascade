"""verifier.check(claim, index, rows, support) -> GroundingVerificationResult.

Three separate questions, answered separately:
1. anchors_exist: does every [doc_id:chunk_id] resolve in THIS run's frozen index?
2. numbers_match: does every cited table cell equal the stored cell (value, unit,
   metric, conditions, page, crop), and is every number in the claim text backed
   by a cited cell?
3. support: does the passage support the claim? Only an exact quotation found
   verbatim in a cited passage, or a reviewer verdict bound to this exact claim,
   run, source hash and anchors, can confirm it. Otherwise it stays pending.

A valid anchor says only that the passage exists. It never implies support.
The check is a pure function: no network, no files, no clock.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from contracts.schemas import Claim, GroundingVerificationResult, ReviewerVerdict, RunIndex, SuperVLTableRow

_ANCHOR = re.compile(r"\[([a-z0-9][a-z0-9_-]{0,95}):([a-z0-9][a-z0-9_-]{0,95})\]")
# A number not glued to a letter, digit or dot on either side ("c2" and "G3" are skipped).
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?![\w]|\.\d)")
_QUOTED = re.compile(r'"([^"]+)"')
_MAX_REASON = 16000


def check(
    claim: Claim,
    index: RunIndex,
    rows: Iterable[SuperVLTableRow],
    support: ReviewerVerdict | None = None,
) -> GroundingVerificationResult:
    """Verify one claim against one run's frozen index and stored table rows."""
    stored_rows = tuple(rows)
    missing = [a for a in claim.anchors if index.resolve(a) is None]
    anchors_exist = not missing

    number_problems = _number_problems(claim, index, stored_rows)
    numbers_match = not number_problems

    if anchors_exist:
        support_value, support_reason = _support(claim, index, support)
    else:
        support_value = "pending"
        support_reason = "support not evaluated because an anchor does not resolve"

    parts = []
    parts.append(
        f"anchors: missing from run {index.run_id} index: {', '.join(missing)}"
        if missing
        else "anchors: all resolve in this run's index"
    )
    parts.append("numbers: " + ("; ".join(number_problems) if number_problems else "all cited cells match"))
    parts.append(f"support {support_value}: {support_reason}")
    reason = " | ".join(parts)[:_MAX_REASON]

    return GroundingVerificationResult(
        claim=claim,
        anchors_exist=anchors_exist,
        numbers_match=numbers_match,
        support=support_value,
        reason=reason,
    )


def _body(claim: Claim) -> str:
    """Claim text without its anchor tokens, quotes and whitespace normalized."""
    text = _ANCHOR.sub(" ", claim.text)
    text = text.replace("“", '"').replace("”", '"')
    return " ".join(text.split())


def _normalize(text: str) -> str:
    return " ".join(text.replace("“", '"').replace("”", '"').split())


def _support(claim: Claim, index: RunIndex, verdict: ReviewerVerdict | None) -> tuple[str, str]:
    passages = [_normalize(index.resolve(a).evidence) for a in claim.anchors]
    body = _body(claim)
    quotes = [_normalize(q) for q in _QUOTED.findall(body)]

    misquoted = [q for q in quotes if not any(q in p for p in passages)]
    if misquoted:
        return "refuted", "quotation not found verbatim in any cited passage: " + "; ".join(
            f'"{q}"' for q in misquoted
        )

    # The whole claim is one exact quotation (optionally ending with a period).
    if len(quotes) == 1 and re.fullmatch(r'"[^"]+"\.?', body):
        return "confirmed", "exact quotation found verbatim in a cited passage"

    if verdict is None:
        extra = " (quotation matches, but the claim adds its own wording)" if quotes else ""
        return "pending", "awaiting a reviewer verdict" + extra

    mismatch = _verdict_mismatch(claim, index, verdict)
    if mismatch:
        return "pending", f"reviewer verdict ignored: it is bound to a different {mismatch}"
    return verdict.verdict, f"reviewer verdict {verdict.verdict}"


def _verdict_mismatch(claim: Claim, index: RunIndex, verdict: ReviewerVerdict) -> str:
    if str(verdict.run_id) != index.run_id:
        return "run"
    if verdict.claim_text != claim.text:
        return "claim text"
    if set(verdict.anchors) != set(claim.anchors):
        return "anchor set"
    cited_docs = {index.resolve(a).doc_id for a in claim.anchors}
    if any(verdict.source_sha256.get(d) != index.documents[d] for d in cited_docs):
        return "source content hash"
    return ""


def _number_problems(claim: Claim, index: RunIndex, stored: tuple[SuperVLTableRow, ...]) -> list[str]:
    problems: list[str] = []
    for row in claim.numeric_rows:
        problems.extend(_row_problems(row, index, stored))

    cited_values = {row.value for row in claim.numeric_rows if row.value is not None}
    for token in _NUMBER.findall(_body(claim)):
        try:
            value = Decimal(token.replace(",", ""))
        except InvalidOperation:
            continue
        if value not in cited_values:
            problems.append(f"number {token} in claim text has no cited table cell; flagged for review")
    return problems


def _row_problems(row: SuperVLTableRow, index: RunIndex, stored: tuple[SuperVLTableRow, ...]) -> list[str]:
    where = f"{row.anchor} {row.figure_id} p{row.page_num}"
    chunk = index.resolve(row.anchor)
    if chunk is None:
        return [f"{where}: anchor not in this run's index"]
    if chunk.page_num != row.page_num:
        return [f"{where}: passage is on page {chunk.page_num}"]

    # The same cell = same anchor, figure, page and crop.
    same_cell = [
        s
        for s in stored
        if (s.anchor, s.figure_id, s.page_num, s.bbox) == (row.anchor, row.figure_id, row.page_num, row.bbox)
    ]
    if not same_cell:
        return [f"{where}: no stored cell at this page and crop"]
    cell = same_cell[0]
    if not cell.legible:
        return [f"{where}: stored cell is illegible; value cannot be confirmed"]

    problems = []
    for name in ("value", "unit", "metric_name", "conditions"):
        claimed, actual = getattr(row, name), getattr(cell, name)
        if claimed != actual:
            problems.append(f"{where}: {name} {claimed!s} does not match stored {actual!s}")
    return problems
