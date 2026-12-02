import { useEffect, useRef, useState } from "react";
import type { Row } from "../lib/events";
export function Evidence({
  node,
  load,
  back,
}: {
  node: Row["payload"];
  load: (anchor: string) => Promise<any>;
  back: () => void;
}) {
  return (
    <aside
      className="panel"
      onKeyDown={(e) => {
        if (e.key === "Escape") back();
      }}
    >
      <small>SELECTED FINDING · G{node.generation}</small>
      <h2>{node.question_or_approach}</h2>
      <p>{node.conditions}</p>
      <strong>{node.status.replaceAll("_", " ")}</strong>
      <p>{node.reason}</p>
      <Sources anchors={node.anchors} load={load} />
      <button onClick={back}>Return to node</button>
    </aside>
  );
}

export function Sources({
  anchors,
  load,
}: {
  anchors: string[];
  load: (anchor: string) => Promise<any>;
}) {
  const [page, setPage] = useState<any>(),
    [message, setMessage] = useState("");
  const order = useRef(0),
    target = useRef<HTMLHeadingElement>(null);
  useEffect(
    () => () => {
      order.current++;
    },
    [],
  );
  useEffect(() => {
    if (page) target.current?.focus();
  }, [page]);
  async function open(anchor: string) {
    const n = ++order.current;
    setPage(null);
    setMessage("Loading source…");
    try {
      const source = await load(anchor);
      if (n === order.current) {
        setPage(source);
        setMessage("");
      }
    } catch {
      if (n === order.current) setMessage("Source unavailable");
    }
  }
  return (
    <div>
      {" "}
      {anchors.map((a: string) => (
        <button key={a} onClick={() => open(a)}>
          Open source {a}
        </button>
      ))}
      <p role="status">{message}</p>
      {page && (
        <section>
          <h3 ref={target} tabIndex={-1}>
            Page {page.page_num}
          </h3>
          <blockquote>
            {typeof page.evidence === "string"
              ? page.evidence
              : JSON.stringify(page.evidence, null, 2)}
          </blockquote>
          {/^https:\/\//.test(page.artifact_url ?? "") && (
            <a
              href={page.artifact_url + "#page=" + page.page_num}
              target="_blank"
              rel="noreferrer"
            >
              Open original artifact
            </a>
          )}
        </section>
      )}
    </div>
  );
}
