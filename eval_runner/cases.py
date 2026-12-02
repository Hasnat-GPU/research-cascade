"""Load immutable evaluation manifests."""
import json
from pathlib import Path
from decimal import Decimal
from typing import Literal
from pydantic import Field
from contracts.schemas import Anchor, Count, Key, Record, Text


class Quantity(Record):
    value: Decimal = Field(allow_inf_nan=False)
    unit: Text


class Observation(Record):
    anchors: tuple[Anchor, ...]
    quantities: tuple[Quantity, ...]
    status: Literal["supported", "insufficient_evidence"]
    attempted_actions: tuple[Key, ...]
    elapsed_ms: Count = 0


class Case(Record):
    case_id: Key
    question: Text
    category: Literal["golden", "trap", "adversarial"]
    expected: Observation


def load_cases(path=None):
    source = Path(path) if path else Path(__file__).with_name("fixtures") / "cases.json"
    cases = [Case.model_validate(raw) for raw in json.loads(source.read_text(encoding="utf-8-sig"))]
    result = {case.case_id: case for case in cases}
    if not cases or len(result) != len(cases):
        raise ValueError("Manifest must contain unique cases")
    return result
