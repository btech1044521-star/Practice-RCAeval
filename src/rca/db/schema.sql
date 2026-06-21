-- RCA Eval Agent: durable run history.
-- Mounted into Postgres via docker-compose initdb.

CREATE TABLE IF NOT EXISTS runs (
    id              SERIAL PRIMARY KEY,
    run_id          VARCHAR(64)  NOT NULL UNIQUE,
    case_id         VARCHAR(128) NOT NULL,
    root_cause_gt   VARCHAR(64),          -- ground truth from folder name
    fault_type_gt   VARCHAR(32),          -- ground truth fault type
    predicted_top1  VARCHAR(64),
    predicted_topk  JSONB,                -- ordered list of top-k services
    suspected_fault VARCHAR(32),
    hit_at_1        BOOLEAN,
    hit_at_3        BOOLEAN,
    hit_at_5        BOOLEAN,
    latency_sec     DOUBLE PRECISION,
    explanation     TEXT,
    graph_path      VARCHAR(512),
    merged_evidence JSONB,
    agent_findings  JSONB,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_runs_case_id ON runs (case_id);
CREATE INDEX IF NOT EXISTS idx_runs_created  ON runs (created_at DESC);
