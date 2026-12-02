import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

export const env = Object.fromEntries(
  readFileSync(resolve(__dirname, "../../demo/local/web.env"), "utf8")
    .split(/\r?\n/)
    .filter((line) => /^[A-Z_]+=/.test(line))
    .map((line) => [line.slice(0, line.indexOf("=")), line.slice(line.indexOf("=") + 1)]),
);
export const statePath = resolve(__dirname, "../.local-stack/researchers.json");
const compose = resolve(__dirname, "../../demo/local/compose.yaml");

/** Run SQL in the disposable local database. Returns trimmed tuples-only output. */
export function sql(statement: string) {
  return execFileSync(
    "docker",
    ["compose", "-f", compose, "exec", "-T", "db", "psql", "-U", "postgres", "-tA", "-v", "ON_ERROR_STOP=1", "-c", statement],
    { encoding: "utf8" },
  ).trim();
}

export async function signIn(email: string, password: string) {
  const response = await fetch(
    env.NEXT_PUBLIC_SUPABASE_URL + "/auth/v1/token?grant_type=password",
    {
      method: "POST",
      headers: { apikey: env.NEXT_PUBLIC_SUPABASE_ANON_KEY, "content-type": "application/json" },
      body: JSON.stringify({ email, password }),
    },
  );
  if (!response.ok) throw Error("Sign-in failed: " + response.status);
  return (await response.json()).access_token as string;
}

export type Researcher = { email: string; password: string; user_id: string; workspace_id: string };

export default async function setup() {
  for (const health of [
    env.NEXT_PUBLIC_SUPABASE_URL + "/auth/v1/health",
    env.CONTROLLER_URL + "/health",
  ])
    if (!(await fetch(health)).ok)
      throw Error("Local stack is not running: " + health);
  const researchers: Record<string, Researcher> = {};
  for (const role of ["owner", "intruder", "budget", "failure"]) {
    const email = `researcher-${role}-${randomUUID().slice(0, 8)}@example.com`,
      password = "local-only-" + randomUUID();
    const signup = await fetch(env.NEXT_PUBLIC_SUPABASE_URL + "/auth/v1/signup", {
      method: "POST",
      headers: { apikey: env.NEXT_PUBLIC_SUPABASE_ANON_KEY, "content-type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const body = await signup.json();
    const user_id = body.user?.id ?? body.id;
    if (!signup.ok || !user_id) throw Error("Sign-up failed for " + role);
    const workspace_id = randomUUID();
    sql(`INSERT INTO research.workspaces VALUES ('${workspace_id}','${user_id}')`);
    researchers[role] = { email, password, user_id, workspace_id };
  }
  mkdirSync(resolve(statePath, ".."), { recursive: true });
  writeFileSync(statePath, JSON.stringify(researchers, null, 2));
}
