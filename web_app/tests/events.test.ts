import { test, expect, vi } from "vitest";
import { merge, contiguous, replay, replayId } from "../lib/events";
import { proxy } from "../lib/auth";
test("fills missing sequence before publishing and discards duplicates", () => {
  const buffered = merge([], [replay[0], replay[2]], replayId);
  expect(contiguous(buffered)).toEqual([replay[0]]);
  expect(contiguous(merge(buffered, [replay[1], replay[2]], replayId))).toEqual(
    replay.slice(0, 3),
  );
});
const config = {
  supabase: "https://identity.invalid",
  publicKey: "fixture",
  controller: "https://host.invalid",
  hostToken: "fixture-host",
};
const request = (suffix = "") =>
  new Request(
    "https://proxy.invalid/api/runs/" + replayId + "/events" + suffix,
    { headers: { authorization: "Bearer synthetic" } },
  );
test("unrelated workspace has no rows and never reaches the host", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ id: "other" }))
    .mockResolvedValueOnce(Response.json([]));
  expect(
    (await proxy(request(), ["runs", replayId, "events"], config, fetch))
      .status,
  ).toBe(404);
  expect(fetch).toHaveBeenCalledTimes(2);
});
test("owner projection integrates through proxy using offline transport", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ id: "researcher" }))
    .mockResolvedValueOnce(Response.json([{ run_id: replayId }]))
    .mockResolvedValueOnce(Response.json({ events: replay }));
  const response = await proxy(
    request("?after=0"),
    ["runs", replayId, "events"],
    config,
    fetch,
  );
  expect(fetch.mock.calls[2][1].headers).toMatchObject({
    authorization: "Bearer synthetic",
    "X-Host-Credential": "fixture-host",
  });
  expect(
    contiguous(merge([], (await response.json()).events, replayId)),
  ).toEqual(replay);
});
test("unknown paths and destination overrides fail before dispatch", async () => {
  const fetch = vi.fn();
  expect(
    (await proxy(request(), ["runs", replayId, "bogus"], config, fetch)).status,
  ).toBe(404);
  expect(
    (
      await proxy(
        request("?url=https://other.invalid"),
        ["runs", replayId, "events"],
        config,
        fetch,
      )
    ).status,
  ).toBe(400);
  expect(fetch).not.toHaveBeenCalled();
});
