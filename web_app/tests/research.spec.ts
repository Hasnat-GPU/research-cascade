import { existsSync, readFileSync } from "node:fs";
import { replay, replayId, replayNext } from "../lib/events";
import { test, expect } from "@playwright/test";
test("offline convergence, source keyboard navigation and event insertion", async ({
  page,
}) => {
  await page.route("**/*", (route) =>
    new URL(route.request().url()).hostname === "127.0.0.1"
      ? route.continue()
      : route.abort(),
  );
  await page.route("**/recorded-run.json", (route) =>
    route.fulfill({ status: 404, body: "" }),
  );
  await page.goto("/");
  await expect(
    page.getByText(/RECORDED REPLAY/, { exact: false }).last(),
  ).toBeVisible();
  await expect(
    page.getByText("extraction · fixture-extractor-v1"),
  ).toBeVisible();
  const node = page.getByRole("button", { name: /Convergence/ });
  await node.focus();
  await node.press("Enter");
  await expect(node).toHaveAttribute("aria-pressed", "true");
  const source = page.getByRole("button", { name: /Open source/ });
  await source.focus();
  await source.press("Enter");
  await expect(page.getByRole("heading", { name: "Page 2" })).toBeFocused();
  await expect(page.getByText(/Both summaries omitted/)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(node).toBeFocused();
  await page.getByRole("button", { name: "Play next recorded event" }).click();
  await expect(node).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("heading", { name: "Page 2" })).toBeVisible();
  await expect(node).toHaveCSS("transition-duration", "0s");
});

test("local controller recording opens its own source and replays in order", async ({
  page,
}) => {
  await page.route("**/recorded-run.json", (route) =>
    route.fulfill({
      json: {
        run_id: replayId,
        events: replay,
        evidence: {
          "[fixture:quote]": {
            page_num: 17,
            evidence: "Passage supplied by local recording.",
          },
        },
      },
    }),
  );
  await page.goto("/");
  await expect(page.getByText(/RECORDED REPLAY · LOCAL RUN/)).toBeVisible();
  await page.getByRole("button", { name: /Convergence/ }).click();
  await page.getByRole("button", { name: /Open source/ }).press("Enter");
  await expect(page.getByRole("heading", { name: "Page 17" })).toBeFocused();
  await expect(
    page.getByText("Passage supplied by local recording."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Restart recorded run" }).click();
  await expect(page.getByRole("button", { name: /Convergence/ })).toHaveCount(
    0,
  );
  await page.getByRole("button", { name: "Play next recorded event" }).click();
  await expect(
    page.getByRole("button", { name: /Summarize earlier turns/ }),
  ).toBeVisible();
});

test("plays the generated file from disk and resolves its report source", async ({
  page,
}) => {
  const path = "public/recorded-run.json";
  test.skip(!existsSync(path), "Optional recording has not been generated");
  const recording = JSON.parse(readFileSync(path, "utf8"));
  await page.goto("/");
  await expect(page.getByText(/RECORDED REPLAY .* LOCAL RUN/)).toBeVisible();
  await expect(
    page.getByText(new RegExp("Latest event " + recording.events.length + "$")),
  ).toBeVisible();
  const sources = Object.keys(recording.evidence);
  if (sources.length) {
    const anchor = sources[0],
      source = recording.evidence[anchor];
    await page
      .getByRole("button", { name: "Open source " + anchor, exact: true })
      .first()
      .press("Enter");
    await expect(
      page.getByRole("heading", {
        name: "Page " + source.page_num,
        exact: true,
      }),
    ).toBeFocused();
    await expect(
      page.getByText(source.evidence, { exact: true }).last(),
    ).toBeVisible();
  }
});
test("connected workspace keeps the selected node when its projection advances", async ({
  page,
}) => {
  const token =
    [
      { alg: "HS256", typ: "JWT" },
      { sub: replayId, exp: 4102444800 },
    ]
      .map((part) => Buffer.from(JSON.stringify(part)).toString("base64url"))
      .join(".") + ".ZmFrZQ";
  await page.route("http://127.0.0.1:3168/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/auth/v1/token")
      return route.fulfill({
        json: {
          access_token: token,
          token_type: "bearer",
          expires_in: 3600,
          refresh_token: "fixture-refresh",
          user: {
            id: replayId,
            aud: "authenticated",
            email: "user@example.invalid",
            app_metadata: {},
            user_metadata: {},
          },
        },
      });
    if (path === "/rest/v1/workspaces")
      return route.fulfill({ json: [{ workspace_id: replayId }] });
    if (path === "/rest/v1/runs")
      return route.fulfill({ json: [{ run_id: replayId }] });
    return route.fulfill({ status: 404, body: "" });
  });
  let inserted = false;
  await page.route("**/api/runs/*/events?*", async (route) => {
    const after = Number(
      new URL(route.request().url()).searchParams.get("after"),
    );
    await route.fulfill({
      json: {
        events: (inserted ? [...replay, replayNext] : replay).filter(
          (r) => r.seq > after,
        ),
      },
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Open live workspace" }).click();
  await page.getByLabel("Email").fill("user@example.invalid");
  await page.getByLabel("Password").fill("synthetic-test");
  await page.getByRole("button", { name: "Sign in" }).click();
  const node = page.getByRole("button", { name: /Convergence/ });
  await node.press("Enter");
  inserted = true;
  await expect(
    page.getByText("Experiment assessment", { exact: true }),
  ).toBeVisible({ timeout: 12000 });
  await expect(node).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("aside h2")).toHaveText(
    "Earlier quotations disappear",
  );
});
