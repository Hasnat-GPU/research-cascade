"use client";
import { useState } from "react";
import data from "../lib/quantum.json";

export function Quantum() {
  const [id, select] = useState("qspm");
  const node = data.nodes.find(n => n.id === id)!;
  const parents = data.edges.filter(e => e[1] === id).map(e => e[0]);
  const children = data.edges.filter(e => e[0] === id).map(e => e[1]);
  const reviews = data.reviews.filter(r => r.node === id);
  function links(ids: string[]) {
    return <div className="nodes">{ids.map(key =>
      <button key={key} onClick={() => select(key)}>{data.nodes.find(n => n.id === key)!.title}</button>
    )}</div>;
  }
  return <main>
    <div className="bar"><b>Research Cascade</b>{!process.env.NEXT_PUBLIC_DEMO_ONLY && <a href="?view=live">Open live workspace</a>}</div>
    <header><small>QUANTUM RESEARCH ARCHIVE</small><h1>Room-temperature quantum light</h1>
      <p>Follow a proposed solution to the problems it exposes.</p>
      <small>{data.nodes.length} findings · {data.edges.length} connections · {Object.keys(data.convergences).length} convergences</small>
    </header>
    <div className="grid"><section className="panel"><h2>Research graph</h2>
      <figure className="quantum-example"><a href="./quantum-cascade.png" target="_blank" rel="noreferrer"><img src="./quantum-cascade.png" alt="First generations of the quantum cascade, showing the branching problems and solutions. Open full size." /></a>
      <figcaption>Figure 1 from the project explanation. Red marks problems and green marks solutions.</figcaption></figure>
      <label htmlFor="finding">Explore all findings</label>
      <select id="finding" value={id} onChange={e => select(e.target.value)}>
      {Array.from(new Set(data.nodes.map(n => n.depth))).sort((a,b)=>a-b).map(depth =>
        <optgroup key={depth} label={"Generation " + depth}>{data.nodes.filter(n => n.depth === depth).map(n =>
          <option key={n.id} value={n.id}>{n.title}</option>)}</optgroup>)}</select>
    </section>
    <section className="panel" aria-live="polite"><small>Generation {node.depth} · {node.kind} · {node.status.replaceAll("_"," ")}</small>
      <h2>{node.title}</h2><p>{node.summary}</p>
      {parents.length > 0 && <><h3>Reached from</h3>{links(parents)}</>}
      {children.length > 0 && <><h3>{node.kind === "solution" ? "Problems this exposes" : "Proposed solutions"}</h3>{links(children)}</>}
      <details key={id}><summary>Sources and evidence ({node.refs.length} references)</summary>
        {node.refs.map((ref,i)=><p key={i}>{ref}</p>)}
        {reviews.map((r,i)=><section key={i}><h3>Archived review · {r.verdict}</h3><p>{r.claim}</p>
          {r.evidence.map((e,j)=><blockquote key={j}>{e.quote}<footer>{e.doc} · PDF page {e.page}</footer></blockquote>)}<p>{r.note}</p></section>)}
        {!reviews.length && <p>No claim-level review is recorded for this finding.</p>}
      </details>
    </section></div>
  </main>;
}
