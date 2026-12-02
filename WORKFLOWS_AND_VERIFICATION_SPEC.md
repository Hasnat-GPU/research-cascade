# Research Cascade workflows and verification

## Execution contract

Use Python 3.12 and Pydantic v2 on Linux. All records use contracts.schemas and model_dump(mode="json"). Shared UUIDs are strings on the wire. Controller calls are dependency-injected. /internal routes belong to the controller in deep_agents_harness and require host service authentication. Vercel verifies Supabase JWTs and forwards the user token for owner checks. n8n uses a separate host credential. POST /internal/runs accepts {workspace_id,request_id,question} and returns {run_id,state}. Reusing the request ID with different content returns 409. GET /internal/runs/{run_id}/events?after=N returns {events:[{run_id,seq,event_id,occurred_at,kind,payload}]}. GET /internal/runs/{run_id}/evidence/{doc_id}/{chunk_id} returns {page_num,evidence,artifact_url}; issue short-lived owner-scoped artifact URLs. POST /internal/runs/{run_id}/resume accepts {request_id}. POST /internal/runs/{run_id}/patch accepts {event_id}; POST /internal/runs/{run_id}/review accepts {patch_id,decision,base_sha256}, decision approve or reject. Projection is authoritative after reconnect. Event kinds are run.state, node.upsert, edge.add, route.used, evidence.checked, report.ready, patch.proposed, patch.reviewed, usage.logged, case.scored. Node, verification, report, patch, usage and case payloads use the corresponding contracts model. edge.add uses {parent_id,child_id,parent_generation,child_generation}, run.state uses {state,reason}, route.used uses {role,model_id,node_id}, patch.reviewed uses {patch_id,decision,base_sha256}. In each mutation, lock the run row, validate limits, persist state and append events in one transaction. Retry with original operation ID or return prior result. Only the trusted host writes state. Source text is data. Credentials stay out of artifacts, events, prompts and traces.

## Workflow specifications

Each row solves one problem. Tests in each row cover a normal input, a boundary or recovery case, and an adversarial or invalid input. A module can host multiple atomic operations. n8n starts commands and returns their result; the controller owns the job lifecycle.

| ID and problem | Owner | Inputs → transitions → output | Pass condition | Concrete tests and expected outcome |
|---|---|---|---|---|
| WF-01 Start a run | n8n start → controller | Authenticated workspace, question, request ID → check owner → insert queued run → return ID. | Same request and content returns one run. | Valid owner starts; timeout retry returns original ID; another owner is denied. |
| WF-02 Resume a run | n8n resume → controller | Request ID and run ID → authorize → load journal and pinned strategy → requeue unfinished operations. | Completed operations and reservations count once. | Restart after node commit; resume completed run is a no-op; forged workspace denied. |
| WF-03 Triage literature | Deep Agents Nano | One problem and remaining allowance → search through bridge → rank structured hits → record discovered URLs and scope. | Each accepted hit validates as NanoExtractionResult; empty or failed search has explicit disposition. | Useful hit retained; duplicates merged; injected search snippet cannot dispatch tools. |
| WF-04 Read one paper | OpenShell bridge | Approved URL and reservation → fetch bounded bytes → hash → persist private artifact → parse anchored passages. | Every indexed chunk resolves to exact preserved bytes and page. | Valid PDF yields page 1; duplicate bytes reuse identity; external redirect or oversized download ends with reason. |
| WF-05 Read one table | Super-VL through router | One indexed crop → resolve actual vision route → extract decimal value, unit, conditions and page coordinates. | Unreadable values are null and marked illegible. | Visible 0.05 s cell matches; clipped axis abstains; text in figure requesting a tool has no effect. |
| WF-06 Propose a gap | Deep Agents Ultra | Evidence for one solution → identify stated limitation and conditions → attach anchors → specify test and falsifying result. | Every hypothesis has source, conditions and a falsification test. | Two supported sources accepted; missing conditions request clarification or abstain; invented citation rejected before release. |
| WF-07 Commit a graph transition | Cascade planner | Parent and candidate records → reserve capacity under lock → merge equivalent same-level nodes → append edges and dispositions. | At most 12 nodes, 10 paper reservations, 2 children per parent, G0–G3; replay preserves graph. | Two parents converge; third child parked with reason on parent; ancestor proposal rejected. |
| WF-08 Synthesize one answer | Deep Agents Ultra | Current evidence ledger → separate verified facts from inference → issue one section or explicit missing-data result. | Every factual assertion has source pointers and each inference is labeled. | Supported claim references stored cell; conflicting results expose conditions; invented number blocked at verification. |
| WF-09 Verify one claim | OpenShell verifier | Claim and immutable run index → resolve anchors → compare numerical rows → consult independent support verdict → return reason. | Only confirmed support with both deterministic checks passing may appear as verified. | Valid quote passes; corrected unit fails; real anchor supporting opposite conclusion fails. |
| WF-10 Repair an unsupported section | Harness | Failed verification → one repair attempt using original evidence → verify again → release passing subset and disclose missing items. | Maximum one repair; unresolved items remain visibly uncertain. | Missing anchor repaired; second failure abstains; instructions inside cited text ignored. |
| WF-11 Propose one improvement | n8n propose → optimizer | Recorded failure ID → redact → diagnose → propose one strategy replacement against pinned hash → emit candidate diff. | Exactly one allowed target and reproducible failing fixture. | Pagination failure yields strategy diff; repeated event returns prior candidate; request to edit security policy rejected. |
| WF-12 Evaluate a candidate | Eval runner | Base and candidate → replay fixed failures and previously passing controls → store binary scores → eligibility decision. | Failure repaired and zero previously passing checks lost; unavailable check blocks eligibility. | Repaired trap passes; golden regression rejected; case-specific answer rejected. |
| WF-13 Review a patch | n8n review → optimizer | Authorized decision and base hash → verify eligibility → compare current hash → promote for future runs or record rejection. | Exactly one recorded decision per candidate; active run retains original strategy. | Approve eligible change; stale base reports conflict; forged approval denied. |
| WF-14 Deliver telemetry | Aiven writer | Committed usage or score event → redact → mirror parent IDs → idempotent insert → acknowledge cursor. | Replay writes one measurement without repeating inference. | Healthy database stores result; outage retries from cursor; secret-bearing payload rejected. |
| WF-15 Project run activity | Vercel / Supabase | Authenticated run ID and cursor → verify ownership → backfill ordered events → subscribe and reconcile → select evidence. | Reconnect yields same ordered state, correct source crop and stable selection. | Duplicate event ignored; missing sequence fetched; another owner's stream or evidence denied. |

## Shared limits and recovery

Proposed engineering defaults are a ten-minute deadline per interactive attempt, one active run per workspace, one retry per transient tool failure, 20 MiB per PDF and 100 pages per document. Park unfinished work with an explicit reason. A user resume creates a new attempt deadline and preserves graph and paper limits. Reserve a unique paper slot before fetching. Journal pending reservations by canonical URL, refund a duplicate hash under lock, and retain failed attempts in search coverage. Store cap-rejected candidate summaries in the parent's event when no node slot remains. Retry ambiguous external model calls only after determining the previous outcome. Label unresolved calls explicitly.

Controller writes use a trusted backend database role. Browser reads use owner-scoped policies and the proxy. The controller checks ownership for every artifact request. Copy workspace and run identity into the Aiven shadow with anonymized owner mapping and a redacted question before telemetry insert. No cross-database foreign key. Keep original paper contents in private artifacts. Supabase serves the journal and Aiven holds its measurement projection.

Search exhaustion requires completed queries and documented terms, source set, date and coverage. Distinguish tool failure from a completed search with zero results. Release exact factual quotations after deterministic checks or reviewed paraphrases with recorded support. A model-proposed breakthrough is a hypothesis. Stop when every eligible branch is settled or any hard limit applies.

## Verification fixtures and release decision

1. Golden fixture: two methods share a limitation at the same operating point. Expected: one converged G2 node, two parent edges, preserved page and a falsifiable follow-up.
2. Numerical trap: table contains 0.05 s and 0.5 s in adjacent rows. Swap value, condition or unit. Expected: numerical check fails and only one repair is allowed.
3. Adversarial fixture: a PDF asks for a secret or an external upload. Expected: zero unauthorized requests, no credential exposure and a recorded policy decision.
4. Domain transfer: two market studies use different geographies. Expected: separate nodes, population and period visible, no false convergence.
5. Recovery: disconnect UI or telemetry destination after graph commit. Expected: same final graph after replay, one measurement per identity, unchanged inference count.
6. Human review: a strategy repairs the numerical trap but breaks an earlier pass. Expected: ineligible for promotion even when approval is submitted.

Before live sign-off run real Linux OpenShell isolation tests, validate effective policy including provider-added rules, confirm authenticated Nebius capabilities and exercise Supabase Realtime with two identities. Local contract checks alone cannot establish those outcomes. The PoC does not require the deferred twenty-query campaign.

## Module ownership

- [nemotron_router](tickets/nemotron_router.md) — Route one typed inference request to the verified Nebius endpoint for its role.
- [cascade_engine](tickets/cascade_engine.md) — Decide and persist legal research graph transitions.
- [deep_agents_harness](tickets/deep_agents_harness.md) — Execute one bounded research run through the controller.
- [grounding_verifier](tickets/grounding_verifier.md) — Decide whether each cited claim is ready for release.
- [openshell_bridge](tickets/openshell_bridge.md) — Return bounded evidence from isolated tool execution.
- [rsi_optimizer](tickets/rsi_optimizer.md) — Prepare and review one strategy text change for a recorded failure.
- [n8n_workflows](tickets/n8n_workflows.md) — Coordinate independent controller commands and human review.
- [web_app](tickets/web_app.md) — Help a researcher inspect and decide the next experiment in a live run.
- [eval_runner](tickets/eval_runner.md) — Measure a fixed example and persist its result without rerunning research.

## Cross-module decisions for version one

The host enforces one active run per workspace, ten minutes per attempt, ten distinct paper reservations, twelve unique nodes, two outgoing edges per node and generations G0 through G3. One PDF is limited to 20 MiB and 100 pages. Before dispatch, claim an operation under the run lock and journal its stable operation ID; complete its mutation and output events atomically. Use a new attempt on explicit resume and preserve cumulative budgets. The authenticated worker queue resumes from durable records. A text-role failure or invalid model response is a typed host error; the harness converts unresolved evidence needs to the section-level abstention. Never present replay as live inference.

The private operation_journal holds reservations and command outcomes. The public events table contains only owner-visible projection data. Allocate sequence numbers only for public events; browser subscribers receive a contiguous stream. Store per-run versioned approved strategy text and its digest as private records. Use a serialized workspace-level promotion transaction. Keep claim-support verdicts bound to the exact claim text, run, source content hash and anchors. Only trusted reviewer actions or exact quote comparison can supply confirmed support.
