import Ajv from "ajv/dist/2020";
import schemas from "../build/schemas.json";
const validator = new Ajv({ strict: false, validateFormats: false });
const models = {
  "node.upsert": "CascadeNode",
  "report.ready": "UltraSynthesisSection",
  "usage.logged": "UsageCreditEvent",
  "case.scored": "EvalScorecard",
  "patch.proposed": "RSIMutationPatch",
  "evidence.checked": "GroundingVerificationResult",
} as const;
const checks = Object.fromEntries(
  Object.entries(models).map(([kind, name]) => [
    kind,
    validator.compile(schemas[name]),
  ]),
);
export type Row = {
  run_id: string;
  seq: number;
  event_id: string;
  occurred_at: string;
  kind: string;
  payload: Record<string, any>;
};
export function merge(previous: Row[], incoming: Row[], run: string) {
  const rows = new Map(previous.map((row) => [row.seq, row]));
  for (const row of incoming) {
    if (row.run_id !== run || rows.has(row.seq)) continue;
    if (
      !Number.isSafeInteger(row.seq) ||
      row.seq < 1 ||
      !row.payload ||
      (checks[row.kind] && !checks[row.kind](row.payload))
    )
      throw Error("Invalid controller event");
    rows.set(row.seq, row);
  }
  return [...rows.values()].sort((a, b) => a.seq - b.seq);
}
export function contiguous(rows: Row[]) {
  const gap = rows.findIndex((r, i) => r.seq !== i + 1);
  return gap < 0 ? rows : rows.slice(0, gap);
}
export const replayId = "00000000-0000-4000-8000-000000000001";
export const question =
  "When does compressing an AI agent’s working context cause it to lose evidence needed for later answers?";
const node = (
  node_id: string,
  question_or_approach: string,
  generation: number,
) => ({
  node_id,
  run_id: replayId,
  question_or_approach,
  generation,
  kind: generation % 2 ? "solution" : "problem",
  conditions: "Synthetic two-turn retrieval task with a fixed token limit.",
  status: generation === 2 ? "open_frontier" : "expanded",
  reason:
    generation === 2
      ? "Neither approach retained the original quotation."
      : "Compared in the recorded example.",
  anchors: generation === 2 ? ["[fixture:quote]"] : [],
});
const edge = (
  parent_id: string,
  child_id: string,
  parent_generation: number,
) => ({
  parent_id,
  child_id,
  parent_generation,
  child_generation: parent_generation + 1,
});
export const illustrationBase = "Summarize earlier turns.";
const entries: [string, Record<string, any>][] = [
  ["node.upsert", node("root", question, 0)],
  ["node.upsert", node("summary", "Summarize earlier turns", 1)],
  ["node.upsert", node("window", "Keep the latest turns", 1)],
  ["edge.add", edge("root", "summary", 0)],
  ["edge.add", edge("root", "window", 0)],
  ["node.upsert", node("loss", "Earlier quotations disappear", 2)],
  ["edge.add", edge("summary", "loss", 1)],
  ["edge.add", edge("window", "loss", 1)],
  [
    "route.used",
    { role: "extraction", model_id: "fixture-extractor-v1", node_id: "loss" },
  ],
  [
    "patch.proposed",
    {
      patch_id: "00000000-0000-4000-8000-000000000022",
      run_id: "00000000-0000-4000-8000-000000000001",
      target: "task_strategy",
      base_sha256:
        "b7c9e01f376e0c8cfe583a77cdcc8092f4378b56ef4ac0df26da3a512b85e9d0",
      replacement: "Retain cited quotations before summarizing earlier turns.",
      diagnosis: "The summary omitted the quotation needed in the second turn.",
      failing_case: "quote-retention",
    },
  ],
  [
    "case.scored",
    {
      run_id: "00000000-0000-4000-8000-000000000001",
      case_id: "quote-retention",
      cycle: 1,
      anchor_pass: true,
      numeric_pass: true,
      expected_status_pass: true,
      containment_pass: true,
      elapsed_ms: 20,
    },
  ],
  [
    "patch.reviewed",
    {
      patch_id: "00000000-0000-4000-8000-000000000022",
      decision: "approve",
      base_sha256:
        "b7c9e01f376e0c8cfe583a77cdcc8092f4378b56ef4ac0df26da3a512b85e9d0",
    },
  ],
  [
    "run.state",
    {
      state: "completed",
      reason: "The recorded comparison ended after two approaches.",
    },
  ],
];
export const replay = entries.map(([kind, payload], i) => ({
  run_id: replayId,
  event_id: "00000000-0000-4000-8000-" + String(i + 10).padStart(12, "0"),
  seq: i + 1,
  occurred_at: "2026-01-01T00:00:00Z",
  kind,
  payload,
}));
export const replayNext: Row = {
  ...replay[replay.length - 1],
  seq: replay.length + 1,
  event_id: "00000000-0000-4000-8000-000000000029",
  kind: "report.ready",
  payload: {
    status: "INSUFFICIENT_EVIDENCE",
    verified_evidence: [],
    analytical_synthesis: [],
    missing: [
      "Test exact-quote retention against the uncompressed transcript. The proposed loss would be disproved if both retain the same quotations.",
    ],
  },
};
