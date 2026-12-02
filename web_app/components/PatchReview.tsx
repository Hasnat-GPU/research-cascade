import { illustrationBase } from "../lib/events";
import type { Row } from "../lib/events";
export function PatchReview({
  rows,
  command,
  readOnly,
  illustration,
}: {
  readOnly: boolean;
  illustration: boolean;
  rows: Row[];
  command: (action: string, body: object) => void;
}) {
  const patches = rows.filter((r) => r.kind === "patch.proposed");
  return (
    <section className="panel">
      <h2>Strategy review</h2>
      {!patches.length && <p>No proposed change recorded.</p>}
      {patches.map(({ payload: p }) => {
        const result = rows.findLast(
          (r) =>
            r.kind === "patch.reviewed" && r.payload.patch_id === p.patch_id,
        );
        return (
          <article key={p.patch_id}>
            <h3>{p.failing_case}</h3>
            <p>{p.diagnosis}</p>
            <small>Original strategy digest</small>
            <code>{p.base_sha256}</code>
            {illustration && (
              <>
                <h4>Original strategy</h4>
                <del>{illustrationBase}</del>
              </>
            )}
            <h4>Proposed replacement</h4>
            <pre>
              <ins>{p.replacement}</ins>
            </pre>
            {rows
              .filter(
                (r) =>
                  r.kind === "case.scored" &&
                  r.payload.case_id === p.failing_case,
              )
              .map((r) => (
                <pre key={r.seq}>{JSON.stringify(r.payload, null, 2)}</pre>
              ))}
            {result ? (
              <p>{result.payload.decision}</p>
            ) : readOnly ? (
              <p>No recorded decision.</p>
            ) : (
              ["approve", "reject"].map((decision) => (
                <button
                  key={decision}
                  onClick={() =>
                    command("review", {
                      patch_id: p.patch_id,
                      base_sha256: p.base_sha256,
                      decision,
                    })
                  }
                >
                  {decision}
                </button>
              ))
            )}
          </article>
        );
      })}
    </section>
  );
}
