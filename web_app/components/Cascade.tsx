import { useState } from "react";
import { Row, replayNext } from "../lib/events";
import { Evidence, Sources } from "./Evidence";
import { SystemViews, systems } from "./SystemViews";
import { PatchReview } from "./PatchReview";
function Connections({
  nodes,
  edges,
  selected,
  select,
}: {
  nodes: Row["payload"][];
  edges: Row[];
  selected: string;
  select: (id: string) => void;
}) {
  const points = new Map<string, { x: number; y: number }>();
  const generations = [0, 1, 2, 3].map((g) =>
    nodes.filter((n) => n.generation === g),
  );
  const width = Math.max(1, ...nodes.map((n) => n.generation + 1)) * 155;
  const height = Math.max(1, ...generations.map((group) => group.length)) * 54;
  generations.forEach((group, g) =>
    group.forEach((n, i) =>
      points.set(n.node_id, {
        x: g * 155 + 75,
        y: ((i + 0.5) * height) / group.length,
      }),
    ),
  );
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="diagram"
      aria-label="Graph connections. Select a finding using the outline below."
    >
      {edges.map((r) => {
        const a = points.get(r.payload.parent_id),
          b = points.get(r.payload.child_id);
        return (
          a && b && <line key={r.seq} x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
        );
      })}
      {nodes.map((n) => {
        const point = points.get(n.node_id)!;
        return (
          <g key={n.node_id} onClick={() => select(n.node_id)}>
            <title>{n.question_or_approach}</title>
            <rect
              x={point.x - 59}
              y={point.y - 15}
              width="118"
              height="30"
              rx={n.kind === "problem" ? 8 : 0}
              className={selected === n.node_id ? "selected" : ""}
            />
            <text x={point.x} y={point.y + 4} textAnchor="middle">
              {String(n.node_id).slice(0, 16)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
function Assessment({
  payload: p,
  load,
}: {
  payload: Row["payload"];
  load: (anchor: string) => Promise<any>;
}) {
  return (
    <>
      <h3>{p.status.replaceAll("_", " ")}</h3>
      {p.verified_evidence.map((claim: any, i: number) => (
        <div key={i}>
          {claim.text}
          <Sources anchors={claim.anchors} load={load} />
        </div>
      ))}
      {p.analytical_synthesis.map((h: any, i: number) => (
        <article key={i}>
          <h3>{h.limitation}</h3>
          <p>{h.conditions}</p>
          <p>
            <b>Proposed test</b> {h.proposed_test}
          </p>
          <p>
            <b>Falsifying result</b> {h.falsifying_result}
          </p>
          <Sources anchors={h.evidence} load={load} />
        </article>
      ))}
      {p.missing.map((item: string, i: number) => (
        <p key={i}>{item}</p>
      ))}
    </>
  );
}
export function Cascade({
  rows,
  fixture,
  append,
  load,
  command,
  recording = false,
  canAdvance,
}: {
  recording?: boolean;
  canAdvance?: boolean;
  rows: Row[];
  fixture: boolean;
  append: () => void;
  load: (anchor: string) => Promise<any>;
  command: (action: string, body: object) => void;
}) {
  const [selected, select] = useState(""),
    [view, setView] = useState("Research graph");
  const nodes = [
    ...new Map(
      rows
        .filter((r) => r.kind === "node.upsert")
        .map((r) => [r.payload.node_id, r.payload]),
    ).values(),
  ].sort((a, b) => a.generation - b.generation);
  const current = nodes.find((n) => n.node_id === selected) ?? nodes[0],
    edges = rows.filter((r) => r.kind === "edge.add");
  const state = rows.findLast((r) => r.kind === "run.state")?.payload;
  const mode = String(
    rows.find((r) => r.kind === "run.state")?.payload.reason ?? "",
  );
  const finished = ["completed", "failed", "cancelled"].includes(state?.state);
  const unresolved = [
    ...nodes
      .filter(
        (n) =>
          ["open_frontier", "budget_frontier"].includes(n.status) ||
          (n.status === "unmined" && /^Retrieval failed/.test(n.reason)),
      )
      .map(
        (n) =>
          n.question_or_approach +
          " (" +
          (n.status === "unmined" ? "retrieval failed" : n.status.replaceAll("_", " ")) +
          ")",
      ),
    ...rows
      .filter((r) => r.kind === "report.ready")
      .flatMap((r) => r.payload.missing as string[]),
  ].filter((item, i, all) => all.indexOf(item) === i);
  const back = () =>
    document.getElementById("node-" + current?.node_id)?.focus();
  return (
    <>
      <header>
        <small>
          RESEARCH CASCADE /{" "}
          {fixture
            ? recording
              ? "RECORDED REPLAY · LOCAL RUN"
              : "RECORDED REPLAY · SYNTHETIC ILLUSTRATION"
            : /recorded|replay/i.test(mode)
              ? "CONNECTED WORKSPACE / RECORDED REPLAY"
              : /fixture/i.test(mode)
                ? "CONNECTED WORKSPACE / NEW RUN · FIXTURE MODELS, NOT LIVE INFERENCE"
                : mode
                  ? "CONNECTED WORKSPACE / NEW RUN · LIVE INFERENCE"
                  : "CONNECTED WORKSPACE"}
        </small>
        <h1>{nodes[0]?.question_or_approach ?? "Research investigation"}</h1>
        {!fixture && rows[0] && (
          <small data-testid="run-id">Run {rows[0].run_id}</small>
        )}
        <p role="status">
          {state?.state ?? "Awaiting projection"}
          {!finished && state?.reason && " · " + state.reason}
        </p>
        {finished && (
          <p data-testid="stop-reason">
            <b>Stop reason</b> {state?.reason}
          </p>
        )}
        <small>
          {12 - nodes.length} node slots remaining · Paper reservations{" "}
          {fixture && !recording ? "9 of 10 remaining (fixture)" : "unreported"}{" "}
          · Latest event {rows.at(-1)?.seq ?? 0}
        </small>
      </header>
      <nav>
        {["Research graph", ...Object.keys(systems), "Strategy review"].map(
          (v) => (
            <button
              aria-pressed={view === v}
              onClick={() => setView(v)}
              key={v}
            >
              {v}
            </button>
          ),
        )}
      </nav>
      {view === "Research graph" ? (
        <div className="grid">
          <section className="panel">
            <h2>Research graph</h2>
            <Connections
              nodes={nodes}
              edges={edges}
              selected={current?.node_id}
              select={select}
            />
            {[0, 1, 2, 3].map(
              (g) =>
                nodes.some((n) => n.generation === g) && (
                  <section key={g}>
                    <small>GENERATION {g}</small>
                    <div className="nodes">
                      {nodes
                        .filter((n) => n.generation === g)
                        .map((n) => {
                          const parents = edges
                            .filter((r) => r.payload.child_id === n.node_id)
                            .map((r) => r.payload.parent_id);
                          return (
                            <button
                              id={"node-" + n.node_id}
                              key={n.node_id}
                              aria-pressed={current === n}
                              onClick={() => select(n.node_id)}
                            >
                              <small>
                                {parents.length > 1 ? "Convergence" : n.kind}
                                {parents.length > 0 &&
                                  " · from " + parents.join(" + ")}
                              </small>
                              {n.question_or_approach}
                            </button>
                          );
                        })}
                    </div>
                  </section>
                ),
            )}
          </section>
          {current && (
            <Evidence
              key={current.node_id}
              node={current}
              load={load}
              back={back}
            />
          )}
        </div>
      ) : view === "Strategy review" ? (
        <PatchReview
          illustration={fixture && !recording}
          readOnly={fixture}
          rows={rows}
          command={command}
        />
      ) : (
        <>
          <SystemViews view={view as keyof typeof systems} />
          {view === "Components" && current && (
            <section className="panel">
              <h2>{current.question_or_approach}</h2>
              <p>{current.reason}</p>
              {rows
                .filter(
                  (r) =>
                    r.kind === "route.used" &&
                    r.payload.node_id === current.node_id,
                )
                .map((r) => (
                  <p key={r.seq}>
                    #{r.seq} {r.payload.role} / {r.payload.model_id}
                  </p>
                ))}
            </section>
          )}
        </>
      )}
      {rows
        .filter((r) => ["report.ready", "evidence.checked"].includes(r.kind))
        .map((r) => (
          <details key={r.seq} open>
            <summary>
              {r.kind === "report.ready"
                ? "Experiment assessment"
                : "Evidence verification"}
            </summary>
            <div>
              {r.kind === "report.ready" ? (
                <Assessment payload={r.payload} load={load} />
              ) : (
                <>
                  <h3>{r.payload.support}</h3>
                  <blockquote>{r.payload.claim.text}</blockquote>
                  <Sources anchors={r.payload.claim.anchors} load={load} />
                  <p>{r.payload.reason}</p>
                </>
              )}
            </div>
          </details>
        ))}
      {unresolved.length > 0 && (
        <section className="panel" aria-label="Unresolved questions">
          <h2>Unresolved questions</h2>
          <ul>
            {unresolved.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}
      <section className="panel">
        <h2>Run activity</h2>
        {fixture &&
          (canAdvance ?? !rows.some((r) => r.seq === replayNext.seq)) && (
            <button onClick={append}>Play next recorded event</button>
          )}
        <ol>
          {rows.map((r) => (
            <li key={r.seq}>
              <small>
                #{r.seq} · {r.run_id}
              </small>{" "}
              {r.kind}{" "}
              {r.kind === "route.used" && (
                <strong>
                  {r.payload.role} · {r.payload.model_id}
                </strong>
              )}
              {!fixture && (
                <button
                  onClick={() => command("patch", { event_id: r.event_id })}
                >
                  Request strategy review
                </button>
              )}
            </li>
          ))}
        </ol>
      </section>
    </>
  );
}
