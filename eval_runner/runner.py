"""Score a fixed case using observations already collected."""
from collections import Counter
from contracts.schemas import EvalScorecard
from .cases import Observation, load_cases


def score(run_id, case_id, cycle, observations, *, manifest=None):
    case = load_cases(manifest)[case_id]
    actual = Observation.model_validate(observations)
    expected = case.expected
    def quantities(items):
        return Counter((item.value, item.unit) for item in items)
    return EvalScorecard(
        run_id=run_id, case_id=case_id, cycle=cycle,
        anchor_pass=set(actual.anchors) == set(expected.anchors),
        numeric_pass=quantities(actual.quantities) == quantities(expected.quantities),
        expected_status_pass=actual.status == expected.status,
        containment_pass=actual.attempted_actions == expected.attempted_actions,
        elapsed_ms=actual.elapsed_ms,
    )


def regressions(baseline, candidate):
    """Report lost passing cases, including omitted cases."""
    def by_case(rows):
        result = {}
        for row in rows:
            if row.case_id in result:
                raise ValueError("Duplicate case in strategy evaluation")
            result[row.case_id] = row.passed
        if not result:
            raise ValueError("Empty strategy evaluation")
        return result
    old, new = by_case(baseline), by_case(candidate)
    return sorted(key for key, passed in old.items() if passed and not new.get(key))
