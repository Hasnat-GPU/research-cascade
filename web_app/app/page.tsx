"use client";
import { useEffect, useRef, useState } from "react";
import { createClient, Session, SupabaseClient } from "@supabase/supabase-js";
import { Quantum } from "../components/Quantum";
import { Cascade } from "../components/Cascade";
import {
  contiguous,
  merge,
  question,
  replay,
  replayId,
  replayNext,
  Row,
} from "../lib/events";
const url = process.env.NEXT_PUBLIC_SUPABASE_URL,
  key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
const runPattern =
  /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
// The address bar keeps the live view and run, so a page refresh recovers both.
function remember(run?: string) {
  const query = run === undefined ? "" : "?view=live" + (run ? "&run=" + run : "");
  window.history.replaceState(null, "", window.location.pathname + query);
}
export default function Page() {
  const [workspace, setWorkspace] = useState(false);
  useEffect(() => {
    setWorkspace(!process.env.NEXT_PUBLIC_DEMO_ONLY && new URLSearchParams(location.search).get("view") === "live");
  }, []);
  return workspace ? <WorkspaceEntry /> : <Quantum />;
}
function WorkspaceEntry() {
  const [client, setClient] = useState<SupabaseClient>(),
    [session, setSession] = useState<Session | null>(null),
    [live, setLive] = useState(false),
    [advanced, advance] = useState(false),
    [error, setError] = useState("");
  const [recording, setRecording] = useState<{
    rows: Row[];
    evidence: Record<string, { page_num: number; evidence: string }>;
  } | null>(null);
  const [illustration, setIllustration] = useState(false);
  const [cursor, setCursor] = useState(0),
    [fileIssue, setFileIssue] = useState("");
  const [initialRun, setInitialRun] = useState("");
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (!process.env.NEXT_PUBLIC_DEMO_ONLY && params.get("view") === "live") {
      setLive(true);
      if (runPattern.test(params.get("run") ?? ""))
        setInitialRun(params.get("run")!);
    }
  }, []);
  useEffect(() => {
    let active = true;
    async function loadRecording() {
      const response = await fetch("./recorded-run.json", {
        cache: "no-store",
        credentials: "omit",
      });
      if (response.status === 404) return;
      if (!response.ok) throw Error();
      const data = await response.json();
      if (
        typeof data.run_id !== "string" ||
        !Array.isArray(data.events) ||
        !data.evidence ||
        typeof data.evidence !== "object"
      )
        throw Error();
      const ordered = contiguous(merge([], data.events, data.run_id));
      if (!ordered.length || ordered.length !== data.events.length)
        throw Error();
      if (active) {
        setRecording({ rows: ordered, evidence: data.evidence });
        setCursor(ordered.length);
      }
    }
    loadRecording().catch(() => {
      if (active)
        setFileIssue(
          "Local recording could not be read. Showing the synthetic illustration.",
        );
    });
    return () => {
      active = false;
    };
  }, []);
  useEffect(() => {
    if (!live || !url || !key) return;
    const c = createClient(url, key);
    setClient(c);
    const { data } = c.auth.onAuthStateChange((_, s) => setSession(s));
    return () => data.subscription.unsubscribe();
  }, [live]);
  return (
    <main>
      <div className="bar">
        <b>Research Cascade</b>
        {!process.env.NEXT_PUBLIC_DEMO_ONLY && <button
          onClick={() => {
            if (live) { location.assign(location.pathname); return; }
            remember("");
            setInitialRun("");
            setLive(!live);
          }}
        >
          {live ? "Open quantum cascade" : "Open live workspace"}
        </button>}
      </div>
      {!live && fileIssue && <p role="status">{fileIssue}</p>}
      {!live && recording && (
        <button onClick={() => setIllustration(!illustration)}>
          {illustration
            ? "Open local recording"
            : "Open synthetic illustration"}
        </button>
      )}
      {!live && recording && !illustration ? (
        <>
          <button onClick={() => setCursor(1)}>Restart recorded run</button>
          <Cascade
            fixture
            recording
            rows={recording.rows.slice(0, cursor)}
            canAdvance={cursor < recording.rows.length}
            append={() =>
              setCursor((c) => Math.min(c + 1, recording.rows.length))
            }
            command={() => {}}
            load={async (anchor) => {
              const page = recording.evidence[anchor];
              if (
                !page ||
                !Number.isInteger(page.page_num) ||
                page.page_num < 1 ||
                typeof page.evidence !== "string"
              )
                throw Error();
              return { page_num: page.page_num, evidence: page.evidence };
            }}
          />
        </>
      ) : !live ? (
        <Cascade
          fixture
          rows={merge(
            [],
            advanced ? [...replay, replayNext] : replay,
            replayId,
          )}
          append={() => advance(true)}
          command={() => {}}
          load={async (a) => {
            if (a !== "[fixture:quote]") throw Error();
            return {
              page_num: 2,
              evidence:
                "Synthetic source passage · Both summaries omitted the quotation from the first turn.",
            };
          }}
        />
      ) : !client ? (
        <section className="panel">
          <h1>Live workspace unavailable</h1>
          <p>
            Configure the Supabase connection to sign in. The recorded replay
            works offline.
          </p>
        </section>
      ) : session ? (
        <>
          <button onClick={() => client.auth.signOut()}>Sign out</button>
          <Workspace
            key={session.user.id}
            client={client}
            token={session.access_token}
            initialRun={initialRun}
          />
        </>
      ) : (
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const result = await client.auth.signInWithPassword({
              email: String(f.get("email")),
              password: String(f.get("password")),
            });
            setError(result.error ? "Sign-in failed" : "");
          }}
        >
          <h1>Workspace sign-in</h1>
          <label>
            Email
            <input required type="email" name="email" />
          </label>
          <label>
            Password
            <input required type="password" name="password" />
          </label>
          <button>Sign in</button>
          <p role="status">{error}</p>
        </form>
      )}
    </main>
  );
}
function Workspace({
  client,
  token,
  initialRun,
}: {
  client: SupabaseClient;
  token: string;
  initialRun: string;
}) {
  const [run, setRun] = useState(initialRun),
    [denied, setDenied] = useState(false),
    [workspace, setWorkspace] = useState(""),
    [prompt, setPrompt] = useState(question),
    [error, setError] = useState(""),
    [rows, setRows] = useState<Row[]>([]),
    [connection, setConnection] = useState("");
  const startId = useRef(""),
    resumeId = useRef("");
  async function api(path: string, body?: object) {
    const response = await fetch("/api/runs" + path, {
      method: body ? "POST" : "GET",
      cache: "no-store",
      headers: {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) throw Error("Request failed (" + response.status + ")");
    return response.json();
  }
  useEffect(() => {
    let active = true;
    async function init() {
      const w = await client
        .schema("research")
        .from("workspaces")
        .select("workspace_id")
        .limit(1)
        .maybeSingle();
      if (!active) return;
      if (!w.data) {
        setError("No accessible workspace");
        return;
      }
      setWorkspace(w.data.workspace_id);
      if (initialRun) return;
      const recent = await client
        .schema("research")
        .from("runs")
        .select("run_id")
        .eq("workspace_id", w.data.workspace_id)
        .order("created_at", { ascending: false })
        .limit(1)
        .maybeSingle();
      if (active && recent.data) setRun(recent.data.run_id);
    }
    void init();
    return () => {
      active = false;
    };
  }, [client, initialRun]);
  useEffect(() => {
    if (!run) return;
    remember(run);
    setDenied(false);
    let active = true,
      busy = false,
      cursor = 0,
      all: Row[] = [];
    async function refresh() {
      if (busy) return;
      busy = true;
      try {
        const data = await api("/" + run + "/events?after=" + cursor);
        if (active) {
          all = merge(all, data.events, run);
          const ordered = contiguous(all);
          cursor = ordered.length;
          setRows(ordered);
          setConnection("");
        }
      } catch (e) {
        if (!active) return;
        if (String(e).includes("(404)")) {
          // The controller answers 404 for a run that is missing or owned by someone else.
          active = false;
          clearInterval(timer);
          setDenied(true);
        } else setConnection("Event connection interrupted. Retrying…");
      } finally {
        busy = false;
      }
    }
    const channel = client
      .channel("run-" + run)
      .on(
        "postgres_changes",
        {
          event: "INSERT",
          schema: "research",
          table: "events",
          filter: "run_id=eq." + run,
        },
        refresh,
      )
      .subscribe((status) => {
        if (status === "SUBSCRIBED") void refresh();
      });
    void refresh();
    const timer = setInterval(refresh, 4000);
    return () => {
      active = false;
      clearInterval(timer);
      void client.removeChannel(channel);
    };
  }, [client, run, token]);
  async function command(action: string, body: object) {
    try {
      await api("/" + run + "/" + action, body);
      if (action === "resume") resumeId.current = "";
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }
  return (
    <>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          startId.current ||= crypto.randomUUID();
          try {
            const data = await api("", {
              workspace_id: workspace,
              request_id: startId.current,
              question: prompt,
            });
            if (data.run_id !== run) setRows([]);
            setRun(data.run_id);
            startId.current = "";
            setError("");
          } catch (e) {
            setError(String(e));
          }
        }}
      >
        <label>
          Research question
          <input
            value={prompt}
            required
            onChange={(e) => {
              setPrompt(e.target.value);
              startId.current = "";
            }}
          />
        </label>
        <button disabled={!workspace}>Start investigation</button>
      </form>
      <p role="status">{error || connection}</p>
      {run && denied && (
        <p role="alert">
          Run {run} is unavailable: it does not exist or belongs to another
          researcher.
        </p>
      )}
      {run && !denied && (
        <>
          <button
            onClick={() => {
              resumeId.current ||= crypto.randomUUID();
              void command("resume", { request_id: resumeId.current });
            }}
          >
            Resume attempt
          </button>
          <Cascade
            key={run}
            rows={rows}
            fixture={false}
            append={() => {}}
            command={command}
            load={(a) =>
              api(
                "/" + run + "/evidence/" + a.slice(1, -1).split(":").join("/"),
              )
            }
          />
        </>
      )}
    </>
  );
}
