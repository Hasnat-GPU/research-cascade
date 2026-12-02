# Research Cascade for an AI researcher

## Product decision

An AI researcher comparing published techniques needs to choose the next experiment. Today they must recover the exact test conditions, discover that superficially similar results use different measures, and work out which limitations recur across methods. The product delivers a short, inspectable experiment proposal with sources, contrary evidence, scope, and a result that would disprove it. The researcher can also conclude that the available evidence is insufficient.

Start with “When does compressing an AI agent's working context cause it to lose evidence needed for later answers?” Supply public papers with at least one legible table. A second market-research fixture uses geography, population, and observation period as conditions. Both use identical graph logic. Invite researchers who recently completed a related literature review to replay one question and compare their own reasoning with the evidence panel. Success means a researcher can independently locate the evidence and explain whether they would run the proposed experiment. Pricing, paid pilots, timed evaluation campaigns and model training are deferred.

## One run

One signed-in researcher owns one private workspace. Start with a problem at G0. Find published approaches at G1, derive documented limitations at G2, and look for published responses at G3. Permit two outgoing edges per node, twelve unique nodes including the root, and ten distinct paper downloads per run. Reserve capacity before dispatch. Multiple independent parents may share a same-generation child with matching conditions. Record cross-generation recurrences as observations. Preserve source-specific differences. Every expansion has a recorded search scope or an explicit reason it ended. Proposed hypotheses are research leads with a falsification test. The researcher decides scientific significance.

The overview shows the root, last event and remaining limits. Select a finding to compare its evidence with the inference drawn from it. “Open frontier” means the recorded search found no solution within its scope. “Mature” means the stated requirement is satisfied under the stated conditions. “Unmined” means no investigation took place. “Budget frontier” identifies work parked at a limit. A failed provider call yields a visible incomplete result. A resumed run retains the original limits and harness version.

## Screens and interactions

Desktop investigation, schematic spatial arrangement:

    [Workspace / question]                     [Run status] [Limits]
    [Research graph | System context | Services | Components | Deployment]
    ┌─────────────────────────────────────┬──────────────────────────┐
    │ Problem → Approach A ─┐             │ Selected limitation      │
    │                       ├→ Limitation │ Conditions / missing data│
    │ Problem → Approach B ─┘             │ Claim → [doc:chunk]      │
    │                                     │ Page / crop / exact units│
    │ Zoom / Fit / List                   │ Proposed test / verdict  │
    └─────────────────────────────────────┴──────────────────────────┘
    [Ordered activity: route → extraction → verification → disposition]

The repeated problem label represents the same root. Selecting a source scrolls the evidence panel to the preserved page or crop. Keep the current node selected when live events arrive. At widths below 800 px stack graph then evidence, with a return-to-node action and retained scroll position. Keyboard users can move through a parallel outline in generation order, select with Enter and return with Escape. Announce state changes once. Preserve focus and offer a motion-free transition.

System context shows researcher, platform, source services and inference provider. Services view shows browser, proxy, controller, sandbox and stores. Components view shows the selected node's planner, router, tool, evidence check and result. Deployment view places each on Vercel, the trusted Linux host, the isolated tool runtime or its cloud provider. Each activity item carries the run ID, event sequence and actual executing model when applicable. Clearly label replayed records. The review view shows a recorded failure, the proposed strategy text change, fixture results and the researcher's decision.

## Visual implementation

Use the frame captures at 1, 4 and 7 seconds. Frame 1 establishes the black focal canvas, fine lines and single blue selection point. Frame 4 shows rounded dark cards separated by pale gutters. Frame 7 supplies the variable-height overview rhythm and sparse green and violet detail. Reserve the staggered layout for the overview. Align the inspection panel on a stable grid and preserve colors inside source figures.

contracts/design_tokens.json specifies exact implementation values. Bind semantic CSS custom properties to each color and size; expose those variables through Tailwind theme colors, font families, spacing, border widths, radii and durations. Use Inter for reading, IBM Plex Mono for measurements, Instrument Serif for the question heading. These are selected equivalents. Body 16 px, metadata 12 px, selected outline 2 px, gutter 12 px, corners 14 px, no drop shadow. Use a word or shape alongside every state color. The static reference frames cannot establish original font names or easing curves.

## Deployment and feedback

| Service | Input → output | Authority and failure behavior |
|---|---|---|
| Vercel | Authenticated question → queued run ID | Verify Supabase identity, check workspace ownership, forward idempotent request. Long runs execute on Linux. |
| Supabase | Review and worker events → durable graph and live updates | Authoritative workspace database. Commit graph changes and their ordered events together. Reconnect from last seen sequence. |
| Tavily and arXiv | Bounded search → candidate links → approved paper bytes | Distinguish discovered and read. Redirects require the same approved policy. Store retrieval outcome and coverage. |
| MinIO on Linux | Versioned PDF and crop bytes → content-addressed artifacts | Controller writes artifacts and authorizes private reads. Hash retained bytes before indexing. |
| Nebius | Role request → structured extraction or synthesis | Only trusted router holds the key. Confirm model IDs, modality, limits and quota before a live run. Record reported cached tokens. |
| Aiven | Redacted usage and case results → comparable measurements | Asynchronous, repeatable writes keyed by event ID. Mirror required workspace/run identity rows first. A failed write never triggers new inference. |

More branches increase search coverage and model use. Remaining budgets limit new work. Reviewer corrections feed the evidence record and identify recurring failures. An isolated fixture replay evaluates a single proposed strategy change. Approval pins a new strategy version for future runs. Researcher decisions and measurements remain traceable to their original versions.

## Future integration points

After an approved internal event, Stripe could consume a usage summary, Lovable a design-token export, Lightdash an Aiven reporting view, Miro an approved graph export, ElevenLabs a reviewed report and Port a deployment manifest. A future adapter receives a version, stable event ID, workspace authorization and minimal payload. Phase one registers no external recipients. Workspace ownership and scoped run IDs provide the extension point for later teams.
