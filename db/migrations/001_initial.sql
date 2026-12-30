-- Vael Phase 1 initial schema
-- Extensions
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Spaces isolate memory across projects / tools
CREATE TABLE IF NOT EXISTS space (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text UNIQUE NOT NULL,
    description text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Immutable, pre-scrubbed sources
CREATE TABLE IF NOT EXISTS source (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id uuid NOT NULL REFERENCES space(id) ON DELETE CASCADE,
    kind text NOT NULL,
    title text NOT NULL DEFAULT '',
    uri text NOT NULL DEFAULT '',
    content text NOT NULL,
    content_hash text NOT NULL,
    trust_level text NOT NULL DEFAULT 'trusted',
    occurred_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (space_id, content_hash)
);

CREATE INDEX IF NOT EXISTS idx_source_space_occurred
    ON source (space_id, occurred_at DESC);

-- Entities mentioned across facts
CREATE TABLE IF NOT EXISTS entity (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id uuid NOT NULL REFERENCES space(id) ON DELETE CASCADE,
    type text NOT NULL,
    name text NOT NULL,
    aliases text[] NOT NULL DEFAULT '{}',
    description text NOT NULL DEFAULT '',
    merged_into uuid REFERENCES entity(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_entity_name_trgm
    ON entity USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_entity_space
    ON entity (space_id);

-- Bitemporal facts (grouped by fact_key across versions)
CREATE TABLE IF NOT EXISTS fact (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    fact_key uuid NOT NULL DEFAULT gen_random_uuid(),
    space_id uuid NOT NULL REFERENCES space(id) ON DELETE CASCADE,
    subject_id uuid REFERENCES entity(id),
    predicate text,
    statement text NOT NULL,
    confidence real NOT NULL,
    status text NOT NULL DEFAULT 'active',
    trust_level text NOT NULL DEFAULT 'trusted',
    valid_from timestamptz,
    valid_to timestamptz,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    retired_at timestamptz,
    supersedes uuid REFERENCES fact(id),
    superseded_by uuid REFERENCES fact(id),
    embedding vector(1024),
    search tsvector GENERATED ALWAYS AS (to_tsvector('english', statement)) STORED
);

CREATE INDEX IF NOT EXISTS idx_fact_embedding_hnsw
    ON fact USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_fact_search_gin
    ON fact USING gin (search);
CREATE INDEX IF NOT EXISTS idx_fact_key
    ON fact (fact_key);
CREATE INDEX IF NOT EXISTS idx_fact_bitemporal_belief
    ON fact (space_id, recorded_at, retired_at);
CREATE INDEX IF NOT EXISTS idx_fact_bitemporal_world
    ON fact (space_id, valid_from, valid_to);

-- Provenance linking facts to one or more sources
CREATE TABLE IF NOT EXISTS fact_evidence (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    fact_id uuid NOT NULL REFERENCES fact(id) ON DELETE CASCADE,
    source_id uuid NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    quote text NOT NULL DEFAULT '',
    char_start integer,
    char_end integer,
    recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_fact_evidence_fact
    ON fact_evidence (fact_id);
CREATE INDEX IF NOT EXISTS idx_fact_evidence_source
    ON fact_evidence (source_id);

-- Graph links between facts and entities
CREATE TABLE IF NOT EXISTS fact_entity (
    fact_id uuid NOT NULL REFERENCES fact(id) ON DELETE CASCADE,
    entity_id uuid NOT NULL REFERENCES entity(id) ON DELETE CASCADE,
    role text NOT NULL DEFAULT 'mention',
    PRIMARY KEY (fact_id, entity_id)
);

-- Postgres-backed job queue (FOR UPDATE SKIP LOCKED)
CREATE TABLE IF NOT EXISTS job (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    type text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'pending',
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3,
    run_at timestamptz NOT NULL DEFAULT now(),
    locked_at timestamptz,
    locked_by text,
    last_error text,
    tokens_used integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_job_queue
    ON job (status, run_at)
    WHERE status IN ('pending', 'retry');

-- Per-tool revocable tokens
CREATE TABLE IF NOT EXISTS client_token (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    token_hash text UNIQUE NOT NULL,
    prefix text NOT NULL,
    permissions jsonb NOT NULL DEFAULT '{}'::jsonb,
    revoked_at timestamptz,
    last_used_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Human-in-the-loop review inbox
CREATE TABLE IF NOT EXISTS review_item (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    space_id uuid NOT NULL REFERENCES space(id) ON DELETE CASCADE,
    item_type text NOT NULL,
    new_fact_id uuid REFERENCES fact(id) ON DELETE CASCADE,
    target_fact_id uuid REFERENCES fact(id) ON DELETE CASCADE,
    reason text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'pending',
    resolved_at timestamptz,
    resolution_note text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_review_item_space_status
    ON review_item (space_id, status);

-- Immutable activity & security audit log
CREATE TABLE IF NOT EXISTS audit_log (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_type text NOT NULL,
    actor_id text NOT NULL,
    action text NOT NULL,
    space_id uuid REFERENCES space(id) ON DELETE SET NULL,
    target_type text,
    target_id uuid,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_log_created
    ON audit_log (created_at DESC);
