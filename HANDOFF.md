# Research Cascade PoC

## Open the recorded research run

From web_app, run npm ci and npm run dev. Use Node 22 or later and put a Python interpreter with Pydantic v2 on PATH. Open the localhost address printed by Next.js. The committed recording is readable offline once the dependencies are installed. Select the follow-up, open the supporting passage in the assessment, and inspect the reason the run stopped.

The example uses a fictional paper and fixed model responses. The harness actually executed Deep Agents, called the model router, parsed a PDF through the bridge, checked a citation, advanced the graph and wrote its events to PostgreSQL 16. The UI replays those stored events. Its live workspace requires Supabase and a separately configured authenticated controller.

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
- Hosted Nebius inference, OpenShell gateway policy enforcement, Tavily egress, Supabase authentication and realtime, Aiven delivery, and Vercel deployment require separate live checks. The demo supplies recorded inputs and uses a local PostgreSQL database.
