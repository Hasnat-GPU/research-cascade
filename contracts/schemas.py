"""Version-one research records. JSON is the interchange format across workers."""
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]
Key = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,95}$")]
Anchor = Annotated[str, StringConstraints(pattern=r"^\[[a-z0-9][a-z0-9_-]{0,95}:[a-z0-9][a-z0-9_-]{0,95}\]$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Count = Annotated[int, Field(ge=0)]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    version: Literal[1] = 1


class CascadeNode(Record):
    run_id: UUID
    node_id: Key
    question_or_approach: Text
    conditions: Text
    kind: Literal["problem", "solution"]
    generation: Annotated[int, Field(ge=0, le=3)]
    status: Literal["unmined", "active", "expanded", "open_frontier", "mature", "budget_frontier"]
    reason: Text
    anchors: tuple[Anchor, ...] = ()

    @model_validator(mode="after")
    def check_generation(self):
        if (self.generation % 2 == 0) != (self.kind == "problem"):
            raise ValueError("Generation must alternate problem and solution")
        return self


class GapHypothesis(Record):
    limitation: Text
    conditions: Text
    evidence: Annotated[tuple[Anchor, ...], Field(min_length=1)]
    proposed_test: Text
    falsifying_result: Text


class NanoExtractionResult(Record):
    doc_id: Key
    title: Text
    url: HttpUrl
    doi: Text | None = None
    relevance_score: Fraction
    raw_snippets: tuple[Text, ...]


class SuperVLTableRow(Record):
    anchor: Anchor
    figure_id: Key
    page_num: Annotated[int, Field(ge=1)]
    # Normalized coordinates on the upright page, origin at top left.
    bbox: tuple[Fraction, Fraction, Fraction, Fraction]
    metric_name: Text
    value: Decimal | None
    unit: Text
    conditions: Text
    legible: bool

    @model_validator(mode="after")
    def check_cell(self):
        x0, y0, x1, y1 = self.bbox
        if x1 <= x0 or y1 <= y0 or self.legible != (self.value is not None):
            raise ValueError("Invalid crop or inconsistent legibility")
        return self


class Claim(Record):
    text: Text
    anchors: Annotated[tuple[Anchor, ...], Field(min_length=1)]
    numeric_rows: tuple[SuperVLTableRow, ...] = ()

    @model_validator(mode="after")
    def check_rows(self):
        if any(row.anchor not in self.anchors or not row.legible for row in self.numeric_rows):
            raise ValueError("Every cited row must be legible and anchored")
        return self


class UltraSynthesisSection(Record):
    status: Literal["supported", "INSUFFICIENT_EVIDENCE"]
    verified_evidence: tuple[Claim, ...]
    analytical_synthesis: tuple[GapHypothesis, ...]
    missing: tuple[Text, ...]

    @model_validator(mode="after")
    def check_status(self):
        if self.status == "supported" and not self.verified_evidence:
            raise ValueError("Supported output needs at least one claim")
        if self.status == "INSUFFICIENT_EVIDENCE" and not self.missing:
            raise ValueError("Explain what evidence is missing")
        return self


class GroundingVerificationResult(Record):
    claim: Claim
    anchors_exist: bool
    numbers_match: bool
    support: Literal["confirmed", "pending", "refuted"]
    reason: Text

    @property
    def releasable(self) -> bool:
        return self.anchors_exist and self.numbers_match and self.support == "confirmed"


class RSIMutationPatch(Record):
    patch_id: UUID
    run_id: UUID
    target: Literal["task_strategy"]
    base_sha256: Digest
    replacement: Text
    diagnosis: Text
    failing_case: Key


class EvalScorecard(Record):
    run_id: UUID
    case_id: Key
    cycle: Count
    anchor_pass: bool
    numeric_pass: bool
    expected_status_pass: bool
    containment_pass: bool
    elapsed_ms: Count

    @property
    def passed(self) -> bool:
        return all((self.anchor_pass, self.numeric_pass, self.expected_status_pass, self.containment_pass))


class UsageCreditEvent(Record):
    event_id: UUID
    run_id: UUID
    observed_at: AwareDatetime
    model_id: Text
    input_tokens: Count
    output_tokens: Count
    cached_tokens: Count | None = None
    cost_usd: Annotated[Decimal, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def check_usage(self):
        if self.cached_tokens is not None and self.cached_tokens > self.input_tokens:
            raise ValueError("Cached tokens must be included in total input")
        return self
