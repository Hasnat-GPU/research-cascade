const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const key = /^[a-z0-9][a-z0-9_-]{0,95}$/;
type Config = {
  supabase?: string;
  publicKey?: string;
  controller?: string;
  hostToken?: string;
};
export async function proxy(
  req: Request,
  path: string[],
  config: Config,
  transport: typeof fetch = fetch,
) {
  const fail = (status: number) =>
    Response.json(
      { error: status === 404 ? "Unavailable" : "Request failed" },
      { status },
    );
  const [runs, id, action, doc, chunk] = path;
  const start = path.length === 1 && runs === "runs";
  const evidence =
    action === "evidence" &&
    path.length === 5 &&
    key.test(doc) &&
    key.test(chunk);
  const read = evidence || action === "events";
  if (
    runs !== "runs" ||
    (!start &&
      (!uuid.test(id) ||
        (!evidence &&
          (path.length !== 3 ||
            !["events", "resume", "patch", "review"].includes(action)))))
  )
    return fail(404);
  if (req.method !== (read ? "GET" : "POST")) return fail(405);
  const query = new URL(req.url).searchParams;
  if (
    [...query].some(
      ([k, v]) => action !== "events" || k !== "after" || !/^\d{1,15}$/.test(v),
    ) ||
    query.size > 1
  )
    return fail(400);
  const token = req.headers.get("authorization");
  if (!token?.match(/^Bearer [^\s]+$/i)) return fail(401);
  const { supabase, publicKey, controller, hostToken } = config;
  if (!supabase || !publicKey || !controller || !hostToken) return fail(503);
  let body: Record<string, string> = {};
  if (!read) {
    try {
      body = await req.json();
    } catch {
      return fail(400);
    }
    const fields = start
      ? ["workspace_id", "request_id", "question"]
      : action === "review"
        ? ["patch_id", "decision", "base_sha256"]
        : [action === "resume" ? "request_id" : "event_id"];
    if (
      !body ||
      Object.keys(body).length !== fields.length ||
      fields.some(
        (k) =>
          typeof body[k] !== "string" ||
          (k.endsWith("_id") && !uuid.test(body[k])),
      )
    )
      return fail(400);
    if (
      (start && (!body.question.trim() || body.question.length > 16000)) ||
      (action === "review" &&
        (!["approve", "reject"].includes(body.decision) ||
          !/^[0-9a-f]{64}$/.test(body.base_sha256)))
    )
      return fail(400);
  }
  const opts = {
    cache: "no-store",
    redirect: "error",
    headers: { authorization: token, apikey: publicKey },
  } as const;
  try {
    const identity = await transport(supabase + "/auth/v1/user", opts);
    if (!identity.ok || !(await identity.json()).id) return fail(401);
    const field = start ? "workspace_id" : "run_id";
    const table = start ? "workspaces" : "runs";
    const value = start ? body.workspace_id : id;
    const owner = await transport(
      supabase +
        "/rest/v1/" +
        table +
        "?select=" +
        field +
        "&" +
        field +
        "=eq." +
        value,
      { ...opts, headers: { ...opts.headers, "Accept-Profile": "research" } },
    );
    if (!owner.ok) return fail(503);
    if (
      !(await owner.json()).some(
        (row: Record<string, string>) => row[field] === value,
      )
    )
      return fail(404);
    const upstream = await transport(
      controller +
        "/internal/" +
        path.join("/") +
        (query.size ? "?" + query : ""),
      {
        ...opts,
        method: req.method,
        headers: {
          authorization: token,
          "X-Host-Credential": hostToken,
          "Content-Type": "application/json",
        },
        body: read ? undefined : JSON.stringify(body),
      },
    );
    if (!upstream.ok) return fail(upstream.status);
    return Response.json(await upstream.json(), {
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return fail(502);
  }
}
