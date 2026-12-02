# Research Cascade PoC

## Open the recorded research run

From web_app, run npm ci and npm run dev. Use Node 22 or later and put a Python interpreter with Pydantic v2 on PATH. Open the localhost address printed by Next.js. The committed recording is readable offline once the dependencies are installed. Select the follow-up, open the supporting passage in the assessment, and inspect the reason the run stopped.

The example uses a fictional paper and fixed model responses. The harness actually executed Deep Agents, called the model router, parsed a PDF through the bridge, checked a citation, advanced the graph and wrote its events to PostgreSQL 16. The UI replays those stored events. Its live workspace requires Supabase and a separately configured authenticated controller.

## Run a new research run locally (sign in, submit, watch, inspect)

This path creates new runs. It uses deterministic fixture models in place of Nebius, so every run is labelled "NEW RUN · FIXTURE MODELS, NOT LIVE INFERENCE". All passwords and keys in demo/local are throwaway local values.

What runs where:

```text
Browser ── http://127.0.0.1:3170 ── Next.js (npm run dev:local)
   │                                  └─ /api/runs proxy ── checks identity + ownership ──┐
   └─ sign-in ── http://127.0.0.1:54321 gateway ── Supabase Auth (GoTrue) + PostgREST     │
                                                     └─ PostgreSQL 16 (row-level security) │
   controller + worker (demo/host.py, http://127.0.0.1:8787) ◄─────────────────────────────┘
      └─ planner, router (fixture models), bridge tools, verifier → events in PostgreSQL
```

From the repository root in PowerShell, with Docker running:

```powershell
docker compose -f demo/local/compose.yaml up -d --build --wait
cd web_app
npm ci
$env:CHROMIUM_PATH = "C:\Program Files\Google\Chrome\Application\chrome.exe"
npm run e2e:local
```

npm run e2e:local creates four new researchers with their own workspaces, starts the web app on port 3170 (or reuses one already running), and checks: a question submitted in the UI creates one new run; a lost response retried by the UI reuses that run; the claim's source button opens the exact stored passage; a refresh recovers the same run and history; a second researcher gets no run, events or evidence (proxy, controller and database each refuse); a run stops at the 12-node budget; a failed provider call yields a visible incomplete result. A question containing "[fixture: budget]" or "[fixture: provider failure]" selects those fixture behaviours.

To inspect a run yourself after npm run e2e:local:

1. In web_app, run npm run dev:local and keep it open.
2. Open web_app/.local-stack/run.json (run ID) and web_app/.local-stack/researchers.json (the "owner" email and password).
3. Open http://127.0.0.1:3170/?view=live&run=RUN_ID and sign in as the owner.
4. Under "Experiment assessment", in the "supported" section, select "Open source [...]". Page 1 and its passage appear. "Unresolved questions" and "Stop reason" are on the same page.

Backend tests, inside the Linux host container of the running stack:

```powershell
docker compose -f demo/local/compose.yaml exec -T -e HOST_TEST_ADMIN_DSN=postgresql://postgres:local-only@db:5432/postgres host python -m pytest -p no:cacheprovider -q demo/tests
```

The full Python suite (except n8n, which needs Docker on the machine running pytest):

```powershell
docker compose -f demo/local/compose.yaml exec -T db psql -U postgres -c "DROP DATABASE IF EXISTS cascade_test WITH (FORCE)" -c "CREATE DATABASE cascade_test" -c "DROP DATABASE IF EXISTS eval_test WITH (FORCE)" -c "CREATE DATABASE eval_test"
Get-Content contracts/db_schema.sql | docker compose -f demo/local/compose.yaml exec -T db psql -U postgres -d eval_test -q
docker compose -f demo/local/compose.yaml exec -T -e HOST_TEST_ADMIN_DSN=postgresql://postgres:local-only@db:5432/postgres -e HARNESS_TEST_ADMIN_DSN=postgresql://postgres:local-only@db:5432/postgres -e CASCADE_TEST_DSN=postgresql://postgres:local-only@db:5432/cascade_test -e EVAL_TEST_DSN=postgresql://postgres:local-only@db:5432/eval_test host python -m pytest -p no:cacheprovider -q --ignore=n8n_workflows
```

Remove the stack and all its data: docker compose -f demo/local/compose.yaml down -v

Live inference: start demo/host.py with RESEARCH_MODELS=nebius, NEBIUS_API_KEY and NEBIUS_MODELS (format in the docstring of demo/host.py). The host removes the key from its environment on start; only the router transport holds it. This mode has not been run against the real provider.

## Recreate the recording

From the repository root in PowerShell, with Docker running, use a fresh local database. The commands below run PostgreSQL on an internal container network with no published port.

```powershell
docker run --rm -d --name cascade-record-db -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16
docker build -t research-cascade-local -f demo/Dockerfile demo
docker run --rm --network container:cascade-record-db --mount "type=bind,source=$((Get-Location).Path),target=/repo,readonly" --mount "type=bind,source=$((Resolve-Path web_app/public).Path),target=/repo/web_app/public" -e DEMO_TEST_DSN=postgresql://postgres@127.0.0.1/postgres research-cascade-local
docker stop cascade-record-db
```

The recorder creates a new fixture run and replaces web_app/public/recorded-run.json after checking both the supported and unresolved outcomes. Keep private user data out of this public fixture.

## Verification and handoff

The nine module tickets live in tickets/. Shared models, policy, prompts, database schema and design tokens live in contracts/. Check git status and git log when continuing from another coding session.

- Backend tests use Python 3.12. demo/requirements.txt lists dependencies. Set CASCADE_TEST_DSN and HARNESS_TEST_ADMIN_DSN to disposable PostgreSQL 16 databases. EVAL_TEST_DSN requires the research schema. Run python -m pytest. The isolated Linux child-process test also needs bubblewrap and working user namespaces.
- The n8n integration tests require Docker and n8nio/n8n:2.20.1. They import the four workflows into n8n and exercise their webhooks with a fixture controller.
- In web_app, npm test checks event handling and authorization. npm run e2e runs Chromium at desktop and mobile widths. Set CHROMIUM_PATH to an installed Chrome executable or use npx playwright install chromium.
- Hosted Nebius inference, OpenShell gateway policy enforcement, Tavily egress, Supabase authentication and realtime, Aiven delivery, and Vercel deployment require separate live checks. The demo supplies recorded inputs and uses a local PostgreSQL database. On 2026-12-02 no credentials for any of these were configured on this machine, so none was checked. The local stack runs the real Supabase Auth and PostgREST programs, but not hosted Supabase and not Realtime; the page falls back to polling every 4 seconds.

Live research also requires OPENSHELL_WORKER_LAUNCHER, an absolute executable on the Linux controller. The controller passes the approved policy file path as its only argument. The launcher must run the live bridge worker inside an OpenShell sandbox enforcing that policy, forward one JSON request on stdin and return one JSON response on stdout. The controller refuses live startup without this launcher. A configured executable alone does not verify gateway enforcement.
The reference launcher is demo/openshell_launcher.py. Install it as an executable on the Linux controller with Python 3, PyYAML, and the OpenShell CLI accessible in the service default path. Configure the controller account to access the research-cascade sandbox. Mount /repo read-only inside that sandbox, install worker dependencies, and configure endpoint-bound Tavily credentials on the gateway. The launcher checks the base policy before each request.
