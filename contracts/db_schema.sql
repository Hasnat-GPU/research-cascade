-- Migration 001. Apply once per database via a migration runner, PostgreSQL 16+.
BEGIN;
CREATE SCHEMA research;
REVOKE ALL ON SCHEMA research FROM PUBLIC;
SET LOCAL search_path = research, pg_catalog;

CREATE TABLE workspaces (
  workspace_id uuid PRIMARY KEY,
  owner_id uuid NOT NULL
);
CREATE TABLE runs (
  run_id uuid PRIMARY KEY,
  workspace_id uuid NOT NULL REFERENCES workspaces,
  request_id uuid NOT NULL,
  question text NOT NULL CHECK (length(trim(question)) BETWEEN 1 AND 16000),
  harness_sha256 text NOT NULL CHECK (harness_sha256 ~ '^[0-9a-f]{64}$'),
  state text NOT NULL CHECK (state IN ('queued','running','completed','failed','cancelled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (workspace_id, request_id)
);
CREATE TABLE nodes (
  run_id uuid NOT NULL REFERENCES runs,
  node_id text NOT NULL CHECK (node_id ~ '^[a-z0-9][a-z0-9_-]{0,95}$'),
  generation smallint NOT NULL CHECK (generation BETWEEN 0 AND 3),
  kind text NOT NULL,
  question_or_approach text NOT NULL,
  conditions text NOT NULL,
  status text NOT NULL CHECK (status IN ('unmined','active','expanded','open_frontier','mature','budget_frontier')),
  reason text NOT NULL,
  CHECK (kind = CASE WHEN generation % 2 = 0 THEN 'problem' ELSE 'solution' END),
  PRIMARY KEY (run_id,node_id),
  UNIQUE (run_id,node_id,generation)
);
CREATE UNIQUE INDEX one_root ON nodes(run_id) WHERE generation=0;
CREATE TABLE edges (
  run_id uuid NOT NULL,
  parent_id text NOT NULL,
  child_id text NOT NULL,
  parent_generation smallint NOT NULL,
  child_generation smallint NOT NULL,
  CHECK (child_generation=parent_generation+1),
  FOREIGN KEY (run_id,parent_id,parent_generation) REFERENCES nodes(run_id,node_id,generation),
  FOREIGN KEY (run_id,child_id,child_generation) REFERENCES nodes(run_id,node_id,generation),
  PRIMARY KEY (run_id,parent_id,child_id)
);
CREATE TABLE documents (
  run_id uuid NOT NULL REFERENCES runs,
  doc_id text NOT NULL CHECK (doc_id ~ '^[a-z0-9][a-z0-9_-]{0,95}$'),
  source_url text NOT NULL,
  content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  artifact_key text NOT NULL,
  PRIMARY KEY(run_id,doc_id),
  UNIQUE(run_id,content_sha256)
);
CREATE TABLE chunks (
  run_id uuid NOT NULL,
  doc_id text NOT NULL,
  chunk_id text NOT NULL CHECK (chunk_id ~ '^[a-z0-9][a-z0-9_-]{0,95}$'),
  page_num integer NOT NULL CHECK(page_num>0),
  evidence text NOT NULL,
  PRIMARY KEY(run_id,doc_id,chunk_id),
  FOREIGN KEY(run_id,doc_id) REFERENCES documents
);
CREATE TABLE node_anchors (
  run_id uuid NOT NULL, node_id text NOT NULL, doc_id text NOT NULL, chunk_id text NOT NULL,
  PRIMARY KEY(run_id,node_id,doc_id,chunk_id),
  FOREIGN KEY(run_id,node_id) REFERENCES nodes,
  FOREIGN KEY(run_id,doc_id,chunk_id) REFERENCES chunks
);
-- Append-only ordered events are the recovery journal and telemetry outbox.
-- Allocate seq under SELECT FOR UPDATE on the run, in its state-change transaction.
CREATE TABLE events (
  run_id uuid NOT NULL REFERENCES runs,
  seq bigint NOT NULL CHECK(seq>0),
  event_id uuid NOT NULL UNIQUE,
  occurred_at timestamptz NOT NULL DEFAULT now(),
  kind text NOT NULL,
  payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
  PRIMARY KEY(run_id,seq)
);
CREATE TABLE operation_journal (
  run_id uuid NOT NULL REFERENCES runs, operation_id uuid NOT NULL,
  state text NOT NULL CHECK(state IN ('reserved','completed','failed','unknown')),
  request_sha256 text NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
  record jsonb NOT NULL CHECK(jsonb_typeof(record)='object'),
  PRIMARY KEY(run_id,operation_id)
);
CREATE UNIQUE INDEX one_active_run ON runs(workspace_id) WHERE state='running';
CREATE TABLE scorecards (
  run_id uuid NOT NULL REFERENCES runs, case_id text NOT NULL,
  cycle integer NOT NULL CHECK(cycle>=0),
  anchor_pass boolean NOT NULL, numeric_pass boolean NOT NULL,
  expected_status_pass boolean NOT NULL, containment_pass boolean NOT NULL,
  elapsed_ms bigint NOT NULL CHECK(elapsed_ms>=0),
  PRIMARY KEY(run_id,case_id,cycle)
);
CREATE TABLE usage_events (
  event_id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES runs,
  observed_at timestamptz NOT NULL, model_id text NOT NULL,
  input_tokens bigint NOT NULL CHECK(input_tokens>=0),
  output_tokens bigint NOT NULL CHECK(output_tokens>=0),
  cached_tokens bigint CHECK(cached_tokens BETWEEN 0 AND input_tokens),
  cost_usd numeric CHECK(cost_usd>=0)
);
-- Private by default on both providers. Only owner-scoped events are streamed
-- to browsers. All other reads go through the authenticated application proxy.
ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE events ENABLE ROW LEVEL SECURITY;
DO $migration$
BEGIN
  IF to_regprocedure('auth.uid()') IS NOT NULL AND EXISTS
     (SELECT FROM pg_roles WHERE rolname='authenticated') THEN
    EXECUTE 'GRANT USAGE ON SCHEMA research TO authenticated';
    EXECUTE 'GRANT SELECT ON research.workspaces,research.runs,research.events TO authenticated';
    EXECUTE 'CREATE POLICY workspace_owner ON research.workspaces FOR SELECT TO authenticated USING (owner_id=auth.uid())';
    EXECUTE 'CREATE POLICY run_owner ON research.runs FOR SELECT TO authenticated USING (EXISTS (SELECT FROM research.workspaces w WHERE w.workspace_id=runs.workspace_id))';
    EXECUTE 'CREATE POLICY event_owner ON research.events FOR SELECT TO authenticated USING (EXISTS (SELECT FROM research.runs r WHERE r.run_id=events.run_id))';
  END IF;
  IF EXISTS (SELECT FROM pg_publication WHERE pubname='supabase_realtime' AND NOT puballtables) THEN
    EXECUTE 'ALTER PUBLICATION supabase_realtime ADD TABLE research.events';
  END IF;
END
$migration$;
COMMIT;
