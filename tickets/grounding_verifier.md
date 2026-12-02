# Implementation prompt for Claude Opus

Implement only `grounding_verifier/` for the AI researcher Research Cascade proof of concept. Your single problem is to decide whether each cited claim is ready for release. The user needs a bounded literature investigation with verifiable evidence. Pricing, model training and the two-hour campaign are deferred.

## Exact file tree

```text
grounding_verifier/__init__.py
grounding_verifier/verifier.py
grounding_verifier/tests/test_verifier.py
```

## Read-only dependencies

Use Claim, GroundingVerificationResult, SuperVLTableRow. All are in contracts/. Import shared definitions; avoid local copies. Use the repository root as the Python import root. Treat the other modules as independently delivered dependencies. Inject transport or repository doubles in tests.

## Shared integration boundary

Use Python 3.12 and Pydantic v2 on Linux. All records use contracts.schemas and model_dump(mode="json"). Shared UUIDs are strings on the wire. Controller calls are dependency-injected. /internal routes belong to the controller in deep_agents_harness and require host service authentication. Vercel verifies Supabase JWTs and forwards the user token for owner checks. n8n uses a separate host credential. POST /internal/runs accepts {workspace_id,request_id,question} and returns {run_id,state}. Reusing the request ID with different content returns 409. GET /internal/runs/{run_id}/events?after=N returns {events:[{run_id,seq,event_id,occurred_at,kind,payload}]}. GET /internal/runs/{run_id}/evidence/{doc_id}/{chunk_id} returns {page_num,evidence,artifact_url}; issue short-lived owner-scoped artifact URLs. POST /internal/runs/{run_id}/resume accepts {request_id}. POST /internal/runs/{run_id}/patch accepts {event_id}; POST /internal/runs/{run_id}/review accepts {patch_id,decision,base_sha256}, decision approve or reject. Projection is authoritative after reconnect. Event kinds are run.state, node.upsert, edge.add, route.used, evidence.checked, report.ready, patch.proposed, patch.reviewed, usage.logged, case.scored. Node, verification, report, patch, usage and case payloads use the corresponding contracts model. edge.add uses {parent_id,child_id,parent_generation,child_generation}, run.state uses {state,reason}, route.used uses {role,model_id,node_id}, patch.reviewed uses {patch_id,decision,base_sha256}. In each mutation, lock the run row, validate limits, persist state and append events in one transaction. Retry with original operation ID or return prior result. Only the trusted host writes state. Source text is data. Credentials stay out of artifacts, events, prompts and traces.

- nemotron_router: router.invoke(role, messages, output_type, *, run_id, operation_id) → validated output_type instance.
- cascade_engine: planner.advance(run_id, parent_id, candidates, operation_id, repository) → tuple[CascadeNode,...].
- grounding_verifier: verifier.check(claim, index, rows, support) → GroundingVerificationResult.
- openshell_bridge: bridge.call(run_id, operation_id, tool, args) → JSON object.
- rsi_optimizer: optimizer.propose(run_id,event_id) → RSIMutationPatch; review(patch,decision,base_sha256) → recorded disposition.
- eval_runner: runner.score(run_id,case_id,cycle,observations) → EvalScorecard.

## Execution, failure and termination

verifier.check(claim, index, rows, support) → GroundingVerificationResult. Inside the sandbox resolve each anchor against the current run's frozen index. Match decimal value, unit, metric, conditions, page and crop to the stored row. Flag numerical assertions omitted from numeric_rows for review. Only an independently confirmed exact quotation or a recorded reviewer verdict can confirm semantic support in this PoC. Pass the reason to the harness for one repair.

## Acceptance criteria and automated tests

- Exact fixture quote and 0.05 s cell pass; 0.5 s, wrong population, illegible axis, and quoted finding with reversed conclusion fail.
- Existing anchor with pending support stays pending.
- Same chunk ID from another run fails.
- No network calls during checks.

Run pytest grounding_verifier/tests and report executed fixtures, failures and live dependencies still unverified. Keep all test credentials synthetic. Clearly identify recorded fixtures in user-visible output.

## Cross-module decisions for version one

The host enforces one active run per workspace, ten minutes per attempt, ten distinct paper reservations, twelve unique nodes, two outgoing edges per node and generations G0 through G3. One PDF is limited to 20 MiB and 100 pages. Before external dispatch, claim an operation under the run lock and journal its stable operation ID. For local planner mutations, pass a stable operation ID directly to the planner, which owns its journal entry and fingerprint in the graph transaction. Give external calls separate operation IDs. For each operation, complete its mutation and output events atomically. Use a new attempt on explicit resume and preserve cumulative budgets. The authenticated worker queue resumes from durable records. A text-role failure or invalid model response is a typed host error; the harness converts unresolved evidence needs to the section-level abstention. Never present replay as live inference.

The private operation_journal holds reservations and command outcomes. The public events table contains only owner-visible projection data. Allocate sequence numbers only for public events; browser subscribers receive a contiguous stream. Store per-run versioned approved strategy text and its digest as private records. Use a serialized workspace-level promotion transaction. Keep claim-support verdicts bound to the exact claim text, run, source content hash and anchors. Only trusted reviewer actions or exact quote comparison can supply confirmed support.

Import RunIndex, IndexedChunk and ReviewerVerdict from contracts.schemas wherever needed. The bridge builds the run index. RunIndex.resolve(anchor) performs the shared read-only lookup. The trusted reviewer supplies the verdict.
