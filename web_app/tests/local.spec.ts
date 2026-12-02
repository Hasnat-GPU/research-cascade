import { randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { test, expect, Page } from "@playwright/test";
import { env, Researcher, signIn, sql, statePath } from "./local.setup";

// Full local stack, fixture models. Every run here is new; nothing is replayed.
test.describe.configure({ mode: "serial" });
let researchers: Record<string, Researcher> = {};
test.beforeAll(() => {
  researchers = JSON.parse(readFileSync(statePath, "utf8"));
});
const app = "http://127.0.0.1:3170";
let ownerRun = "",
  ownerRequest: { workspace_id: string; request_id: string; question: string };

async function signInUI(page: Page, who: Researcher, path = "/?view=live") {
  await page.goto(path);
  await page.getByLabel("Email").fill(who.email);
  await page.getByLabel("Password").fill(who.password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

async function submit(page: Page, question: string) {
  await expect(page.getByRole("button", { name: "Start investigation" })).toBeEnabled();
  await page.getByLabel("Research question").fill(question);
  await page.getByRole("button", { name: "Start investigation" }).click();
  await expect(page.getByTestId("run-id")).toBeVisible();
  return (await page.getByTestId("run-id").textContent())!.replace("Run ", "");
}

const runsIn = (workspace: string) =>
  sql(`SELECT count(*) FROM research.runs WHERE workspace_id='${workspace}'`);

test("researcher submits through the UI, a lost response is retried, and the new run's evidence opens", async ({ page }) => {
  const owner = researchers.owner;
  expect(runsIn(owner.workspace_id)).toBe("0");
  await page.goto("/");
  await page.getByRole("button", { name: "Open live workspace" }).click();
  await signInUI(page, owner, page.url());
  await expect(page.getByRole("button", { name: "Start investigation" })).toBeEnabled();

  // Duplicate submission: the first response is lost after the server handled it.
  const bodies: (typeof ownerRequest)[] = [];
  let lost: { run_id: string } | undefined;
  await page.route("**/api/runs", async (route) => {
    bodies.push(route.request().postDataJSON());
    if (!lost) {
      lost = await (await route.fetch()).json();
      return route.abort("connectionreset");
    }
    return route.continue();
  });
  const question = "Does retrieval improve accuracy on short documents? (milestone test " + randomUUID().slice(0, 8) + ")";
  await page.getByLabel("Research question").fill(question);
  await page.getByRole("button", { name: "Start investigation" }).click();
  await expect(page.getByText(/Failed to fetch/)).toBeVisible();
  await page.getByRole("button", { name: "Start investigation" }).click();
  await expect(page.getByTestId("run-id")).toHaveText("Run " + lost!.run_id);
  expect(bodies).toHaveLength(2);
  expect(bodies[1].request_id).toBe(bodies[0].request_id);
  expect(runsIn(owner.workspace_id)).toBe("1");
  ownerRun = lost!.run_id;
  ownerRequest = bodies[0];
  expect(sql(`SELECT run_id FROM research.runs WHERE workspace_id='${owner.workspace_id}'`)).toBe(ownerRun);

  // Progress comes from this run's own events.
  await expect(page.getByText("NEW RUN · FIXTURE MODELS, NOT LIVE INFERENCE", { exact: false })).toBeVisible();
  await expect(page.getByTestId("stop-reason")).toContainText("all_settled", { timeout: 120000 });
  await expect(page.getByText("nano · fixture-nano").first()).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: question })).toBeVisible();
  expect(page.url()).toContain("run=" + ownerRun);

  // The supported claim opens its exact stored passage.
  const [doc, chunk, pageNum] = sql(
    `SELECT doc_id||'|'||chunk_id||'|'||page_num FROM research.chunks WHERE run_id='${ownerRun}'`,
  ).split("|");
  const passage = sql(`SELECT evidence FROM research.chunks WHERE run_id='${ownerRun}'`);
  const supported = page.locator("details", {
    has: page.getByRole("heading", { name: "supported", exact: true }),
  });
  // The verified claim renders before the proposed follow-up that cites the same passage.
  const claim = supported.locator("div > div").filter({ hasText: "Retrieval improved accuracy" }).first();
  await claim.getByRole("button", { name: `Open source [${doc}:${chunk}]`, exact: true }).click();
  const heading = claim.getByRole("heading", { name: "Page " + pageNum, exact: true });
  await expect(heading).toBeFocused();
  await expect(heading.locator("xpath=following-sibling::blockquote")).toHaveText(passage);

  // Unresolved question and stop reason.
  const unresolved = page.getByRole("region", { name: "Unresolved questions" });
  await expect(unresolved).toContainText("The fixture corpus contains no accuracy result for long documents.");
  await expect(unresolved).toContainText("Repeat the comparison on long documents. (open frontier)");
  const latest = await page.getByText(/Latest event \d+$/).textContent();

  // A page refresh recovers the same run and its full history.
  await page.reload();
  await expect(page.getByTestId("run-id")).toHaveText("Run " + ownerRun);
  await expect(page.getByTestId("stop-reason")).toContainText("all_settled");
  await expect(page.getByText(/Latest event \d+$/)).toHaveText(latest!);

  writeFileSync(
    resolve(statePath, "../run.json"),
    JSON.stringify({ run_id: ownerRun, stop_reason: await page.getByTestId("stop-reason").textContent(), anchor: `[${doc}:${chunk}]`, page: pageNum }, null, 2),
  );
});

test("a repeated request reuses the run; changed content with the same request ID is refused", async () => {
  const owner = researchers.owner;
  const token = await signIn(owner.email, owner.password);
  const post = (body: object) =>
    fetch(app + "/api/runs", {
      method: "POST",
      headers: { authorization: "Bearer " + token, "content-type": "application/json" },
      body: JSON.stringify(body),
    });
  const again = await post(ownerRequest);
  expect(again.status).toBe(200);
  expect((await again.json()).run_id).toBe(ownerRun);
  expect((await post({ ...ownerRequest, question: ownerRequest.question + " changed" })).status).toBe(409);
  expect(runsIn(owner.workspace_id)).toBe("1");
});

test("a second researcher cannot read the run, its events or its evidence", async ({ page }) => {
  const intruder = researchers.intruder;
  const token = await signIn(intruder.email, intruder.password);
  const [doc, chunk] = sql(`SELECT doc_id||'|'||chunk_id FROM research.chunks WHERE run_id='${ownerRun}'`).split("|");
  const paths = [`/runs/${ownerRun}/events?after=0`, `/runs/${ownerRun}/evidence/${doc}/${chunk}`];
  for (const path of paths) {
    // Through the web proxy.
    const proxied = await fetch(app + "/api" + path, { headers: { authorization: "Bearer " + token } });
    expect(proxied.status).toBe(404);
    // Directly at the controller, with the host credential: its own owner check still refuses.
    const direct = await fetch(env.CONTROLLER_URL + "/internal" + path, {
      headers: { authorization: "Bearer " + token, "X-Host-Credential": env.CONTROLLER_SERVICE_TOKEN },
    });
    expect(direct.status).toBe(404);
    expect(JSON.stringify(await direct.json())).not.toContain("FICTIONAL");
  }
  // Row-level security on the database API returns no rows.
  for (const table of ["runs", "events"]) {
    const rows = await fetch(`${env.NEXT_PUBLIC_SUPABASE_URL}/rest/v1/${table}?run_id=eq.${ownerRun}`, {
      headers: { authorization: "Bearer " + token, apikey: env.NEXT_PUBLIC_SUPABASE_ANON_KEY, "Accept-Profile": "research" },
    });
    expect(await rows.json()).toEqual([]);
  }
  // In the browser.
  await signInUI(page, intruder, "/?view=live&run=" + ownerRun);
  await expect(page.getByRole("alert").filter({ hasText: "Run " + ownerRun })).toContainText(
    "unavailable: it does not exist or belongs to another researcher",
  );
  await expect(page.getByText(ownerRequest.question)).toHaveCount(0);
});

test("budget exhaustion stops the run at the node limit with a stated reason", async ({ page }) => {
  await signInUI(page, researchers.budget);
  const run = await submit(page, "[fixture: budget] Which compression settings lose evidence? " + randomUUID().slice(0, 8));
  await expect(page.getByTestId("stop-reason")).toContainText("budget_limit:nodes", { timeout: 150000 });
  await expect(page.getByTestId("stop-reason")).toContainText("12/12 nodes");
  expect(sql(`SELECT count(*) FROM research.nodes WHERE run_id='${run}'`)).toBe("12");
  await expect(page.getByRole("region", { name: "Unresolved questions" })).toContainText("(budget frontier)");
});

test("a provider failure yields a visible incomplete result", async ({ page }) => {
  await signInUI(page, researchers.failure);
  const run = await submit(page, "[fixture: provider failure] Does summarizing lose quotations? " + randomUUID().slice(0, 8));
  await expect(page.getByTestId("stop-reason")).toContainText("Incomplete after failed retrieval", { timeout: 120000 });
  await expect(page.getByText("nano call failed; outcome unknown; this result is incomplete").first()).toBeVisible();
  await expect(page.getByRole("region", { name: "Unresolved questions" })).toContainText("(retrieval failed)");
  expect(sql(`SELECT state FROM research.runs WHERE run_id='${run}'`)).toBe("completed");
  expect(sql(`SELECT count(*) FROM research.events WHERE run_id='${run}' AND kind='usage.logged'`)).toBe("0");
});
