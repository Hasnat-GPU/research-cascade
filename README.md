# Research Cascade

[Open the interactive browser demo](https://hasnat-gpu.github.io/research-cascade/). Anyone can use it without an account.

The browser demo explores the archived quantum research project described in *Quantum Research Cascade - Explanation*. It includes all 103 nodes, 114 connections, and 10 convergences from the original graph, plus five archived claim reviews. Findings and review verdicts reproduce the project records.

## Try it

1. Open **Sources and evidence** on the initial metacrystal finding to read its reference and archived review.
2. Select a problem under **Problems this exposes**, then follow a proposed solution.
3. Use **Explore all findings** to jump to any of the eight generations. Click Figure 1 to inspect the original illustration at full size.

## Run a new investigation locally

Follow [the setup and verification guide](HANDOFF.md) to start the local controller, authentication, PostgreSQL, and web app. The browser test creates disposable local researchers. The public archive contains no researcher credentials.

## Connect the hosted research services

The public archive works independently of these services. For a deployment that accepts new questions:

1. Run the Linux controller and an OpenShell gateway. Configure the research-cascade sandbox, mounted worker, launcher and approved policy as described in the setup guide. Create a key in the [Tavily dashboard](https://app.tavily.com/) and configure the gateway to attach it as a bearer token only to POST https://api.tavily.com/search. Verify that search succeeds inside the sandbox and that an unapproved destination is denied.
2. In [Nebius Token Factory](https://tokenfactory.nebius.com/), select model IDs available to your account. Set RESEARCH_MODELS=nebius, NEBIUS_MODELS and NEBIUS_API_KEY in the controller's private configuration. The setup guide gives the model map format.
3. In a dedicated Supabase project, apply contracts/db_schema.sql, provision workspace membership and enable authentication. Configure HOST_DSN, SUPABASE_URL, SUPABASE_ANON_KEY and HOST_CREDENTIAL on the controller. Check that a second account cannot read another researcher's evidence.
4. For the server-backed frontend, configure NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY on the web host. Set CONTROLLER_URL and CONTROLLER_SERVICE_TOKEN as server-only values; the token must match HOST_CREDENTIAL. Use the local build steps in the setup guide to generate the schemas before building Next.js.
5. For separate benchmark storage, provision a private Aiven PostgreSQL database and connect the telemetry exporter with TLS. Verify delivery of one recorded event before relying on hosted measurements.

Hosted provider connections need their own end-to-end checks. Never put private credentials in public build variables, the recording, or a commit.
