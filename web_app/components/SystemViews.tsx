import one from "../../mood-board-1.jpg";
import four from "../../mood-board-4.jpg";
import seven from "../../mood-board-7.jpg";
export const systems = {
  "System context": [
    "Researcher selects a question",
    "Research Cascade investigates",
    "arXiv and Tavily supply sources",
    "Nebius runs inference",
  ],
  Services: [
    "Browser reads owner-visible events",
    "Vercel verifies identity",
    "Linux controller schedules work",
    "Sandbox reads approved sources",
    "Supabase stores events and MinIO stores original pages",
  ],
  Components: [
    "Planner chooses an expansion",
    "Router selects a model",
    "Tool runtime retrieves sources",
    "Verifier checks claims against anchors",
    "Controller records the result",
  ],
  Deployment: [
    "Vercel · interface and proxy",
    "Linux host · controller and private artifacts",
    "Isolated runtime · tools",
    "Supabase · identity and events",
    "Nebius · inference",
    "Aiven · measurement mirror",
  ],
};
export function SystemViews({ view }: { view: keyof typeof systems }) {
  return (
    <section className="panel">
      <h2>{view}</h2>
      <p>Approved architecture</p>
      <ol>
        {systems[view].map((x) => (
          <li key={x}>{x}</li>
        ))}
      </ol>
      <div className="frames">
        {[one, four, seven].map((x) => (
          <img key={x.src} src={x.src} alt="" />
        ))}
      </div>
    </section>
  );
}
