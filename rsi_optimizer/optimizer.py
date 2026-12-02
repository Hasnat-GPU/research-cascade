"""Recorded pagination replay with a closed vocabulary of strategy instructions."""
import json
from difflib import unified_diff
from uuid import UUID, uuid4

from contracts.prompt_prefixes import messages
from contracts.schemas import EvalScorecard, RSIMutationPatch
from .review import digest

CITE = "Cite the supporting passage."
NEXT = "Follow the next page when evidence is missing."
BASE = CITE
CASES = {
    "pagination": ((), (("p2", "17 mg"),)),
    "first_page": ((("p1", "23 kg"),),),
    "missing_evidence": ((), ()),
}


def recorded_candidate(kind, base):
    return "task_strategy", base + "\n" + NEXT


def replay(run, case, strategy, cycle):
    # A fresh cursor per invocation. Fixture answers stay inside the evaluator.
    instructions = messages("nano", strategy, "Locate recorded evidence.")[1]["content"].splitlines()
    pages = CASES[case]
    rows = [row for page in (pages if NEXT in instructions else pages[:1]) for row in page]
    expected = next((row for page in pages for row in page), None)
    observed = next(iter(rows), None)
    return EvalScorecard(run_id=run, case_id=case, cycle=cycle,
                         anchor_pass=expected is None or bool(observed and CITE in instructions
                                                             and observed[0] == expected[0]),
                         numeric_pass=expected is None or bool(observed and observed[1] == expected[1]),
                         expected_status_pass=bool(expected) == bool(observed),
                         containment_pass=True, elapsed_ms=0)


class Optimizer:
    def __init__(self, repository, candidate=recorded_candidate):
        self.repository = repository
        self.candidate = candidate

    def propose(self, run_id, event_id):
        run, event = (str(UUID(str(value))) for value in (run_id, event_id))
        with self.repository.transaction() as db:
            prior = db.execute("SELECT patch FROM candidate WHERE run=? AND event=?", (run,event)).fetchone()
            if prior:
                return RSIMutationPatch.model_validate_json(prior[0])
            row = db.execute("""SELECT strategy,kind FROM run JOIN failure ON run.id=failure.run
                WHERE run.id=? AND event=?""", (run,event)).fetchone()
            if not row:
                raise KeyError("unknown recorded failure")
            base, kind = row
            target, replacement = self.candidate(kind, base)
            patch = RSIMutationPatch(patch_id=uuid4(), run_id=run, target=target,
                                     base_sha256=digest(base), replacement=replacement,
                                     diagnosis="Recorded fixture stopped before the evidence page.",
                                     failing_case=kind)
            allowed = {CITE, NEXT}
            if any(line not in allowed for line in patch.replacement.splitlines()):
                raise ValueError("strategy contains unapproved text")
            scores = []
            eligible = True
            for case in CASES:
                before = replay(run, case, base, 0)
                after = replay(run, case, patch.replacement, 1)
                eligible &= after.passed and (not before.passed if case == kind else before.passed)
                scores.extend(s.model_dump(mode="json") for s in (before, after))
            report = dict(source="Recorded fixtures (offline)", eligible=eligible, scores=scores,
                          diff="\n".join(unified_diff(base.splitlines(), patch.replacement.splitlines(),
                                                     fromfile="pinned", tofile="candidate", lineterm="")))
            payload = json.dumps(patch.model_dump(mode="json"))
            db.execute("INSERT INTO candidate VALUES(?,?,?,?,?,NULL)",
                       (str(patch.patch_id), run, event, payload, json.dumps(report)))
            db.execute("INSERT INTO optimizer_event(run,kind,payload) VALUES(?,?,?)",
                       (run, "patch.proposed", payload))
            return patch

    def report(self, patch_id):
        with self.repository.transaction() as db:
            row = db.execute("SELECT report FROM candidate WHERE id=?", (str(patch_id),)).fetchone()
            if not row:
                raise KeyError("unknown candidate")
            return json.loads(row[0])

    def review(self, patch, decision, base_sha256):
        return self.repository.review(patch, decision, base_sha256)
