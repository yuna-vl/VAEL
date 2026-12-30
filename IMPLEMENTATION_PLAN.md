# Vael — Implementation Plan (Revised)

> **Status:** Planning Phase (Revised per Architecture Review — Awaiting Approval)  
> **Source Specification:** `Vael: a second brain for AI agents` (25 Dec 2026)  
> **Target Workspace:** `/Users/syashasvi/Antigravity_proj/VAEL`

---

## 1. Understand the Requirement

### 1.1 Objective & Expected Outcome
Build **Vael**, a self-hosted, user-owned persistent memory system ("second brain") that AI tools can read from and write to via a unified **MCP server** and **REST API**, while giving the user full visibility, provenance, bitemporal time travel, conflict resolution, and access control through a **Next.js web application**.

### 1.2 Problem Being Solved
AI tools either start every session from zero or lock context inside proprietary silos. Existing open-source memory tools (e.g., Hindsight) handle extraction and search, but Vael prioritizes **trust, auditability, and user sovereignty**:
1. **Strict Provenance:** Every extracted fact links back to the exact immutable source text (and character span) via `fact_evidence`, and Ask responses explain **why** each fact was retrieved (which search legs found it and how it ranked).
2. **True Bitemporal Time Travel:** Distinguish *real-world validity* (`valid_from` / `valid_to`) from *system belief* (`recorded_at` / `retired_at`), never overwriting prior belief rows so users can query what was true—and what Vael believed—on any past date.
3. **Human-in-the-Loop Governance:** Ambiguous conflicts, low-confidence extractions, agent-written facts (`unverified`), and agent deletion requests (`forget`) wait in a **Review Inbox** for owner approval rather than silently corrupting or erasing memory.
4. **Scoped Access Control:** Each AI tool receives a revocable token scoped to specific memory `space`s with explicit `read` / `write` permissions.

### 1.3 Locked-In Stack Decisions
| Decision | Choice |
| :--- | :--- |
| **LLM (Extraction / Conflicts / Reflect)** | **Hosted LLM API** (with mandatory pre-save secret scrubbing before text is stored or sent) |
| **Embeddings & Reranking** | **One shared native Mac local model service** (`bge-m3` 1024-dim + `bge-reranker-v2-m3`) used by API, worker, and MCP server; loads models once, uses half precision (fp16) where supported, unloads after 10 idle minutes, and allows switching the reranker off in config |
| **Initial Capture Scope** | **Plain text / Markdown notes + MCP `remember` first** (PDF parsing & web-page clipping deferred) |
| **Python Environment** | **`uv`** managing **Python 3.12+** locally, alongside **Docker Compose** (PostgreSQL `pgvector >= 0.8.0` + `pg_trgm`) |

### 1.4 Component Breakdown
| Component | Responsibility |
| :--- | :--- |
| **Core Library (`vael/core`)** | Shared domain logic: pre-save secret scrubbing, ingestion, chunking, strict-JSON extraction, entity resolution, bitemporal conflict/versioning (`fact_key`), 4-way hybrid recall (`as_of` + `known_at`) + RRF + reranking + rank-explainability, reflection, and permission enforcement. |
| **PostgreSQL (`pgvector >= 0.8.0` + `pg_trgm`)** | Single source of truth for spaces, scrubbed immutable sources (with `occurred_at`), entities, bitemporal facts (grouped by `fact_key`), `fact_evidence`, embeddings (1024-dim), `tsvector`, job queue (`FOR UPDATE SKIP LOCKED`), client tokens, summaries, library docs, and audit logs. |
| **Background Worker (`vael/worker`)** | Async job runner for extraction, embedding calls to the shared model service, conflict evaluation, scheduled `Reflect` summarization, and Markdown Library sync. |
| **Shared Local Model Service (`vael/models`)** | Native macOS service (outside Docker) that loads `bge-m3` and `bge-reranker-v2-m3` once for API, worker, and MCP server; uses half precision where supported, unloads after 10 idle minutes, and supports disabling the reranker via config. |
| **FastAPI Backend (`vael/api`)** | Owner login, REST endpoints, SSE/WebSocket job notifications, Inbox resolution, and audit logging. |
| **MCP Server (`vael/mcp`) & CLI (`vael/cli`)** | Python MCP SDK server exposing `remember` (writes as `unverified`), `recall` (`as_of`, `known_at`, `include_unverified`, rank explainability), `reflect`, `history`, and `forget` (queues deletion request for owner approval); plus owner CLI (`vael approve`) for Phase 2 triage before the Web Inbox is built. |
| **Automatic Capture Hooks (`vael/hooks`)** | Lightweight coding-tool hooks (e.g., session-end / post-turn listeners) that automatically capture useful session facts into Vael without relying on the AI remembering to call `remember`. |
| **Web Application (`vael/web`)** | Next.js + TypeScript UI: **Ask** (with *"Why this answer?"* search-leg breakdown), **Inbox** (conflicts, unverified writes, deletion approvals), **Brain** (3D graph), **Timeline**, **Library**, and **Access**. |
| **Evaluation Suite (`vael/evals`)** | 20-question starter benchmark (growing to 50–100 questions) with **Hindsight** run alongside as a reference comparison. |

### 1.5 Edge Cases & Architectural Fixes Applied
1. **Time Travel Breaking on `status = 'active'`:**
   - *Fix:* Never filter recall blindly by `status = 'active'`. Filter by **two explicit bitemporal dates**: `as_of` (real-world validity: `(valid_from IS NULL OR valid_from <= as_of) AND (valid_to IS NULL OR valid_to > as_of)`) and `known_at` (system belief: `recorded_at <= known_at AND (retired_at IS NULL OR retired_at > known_at)`), excluding `rejected` / `pending_review` rows and excluding `unverified` rows unless `include_unverified = true`.
   - *Fix:* When a fact ends or is replaced, **never overwrite `valid_to` on the old row**. Instead, set `retired_at = now()` on the old row and **insert a new row** sharing the same `fact_key` with `valid_to` set (linked via `supersedes` / `superseded_by`), **and copy its `fact_evidence` and `fact_entity` rows** to the new `fact_id` so the new version retains its provenance and entity links.
2. **Secrets Saved Before Scrubbing:**
   - *Fix:* Run the deterministic secret/PII scrubber **before** computing `content_hash` and inserting into `source` (Phase 1). Secrets never touch Postgres/disk, and character offsets for `source_quote` remain 100% consistent.
3. **AI Tool Poisoning & Destructive `forget`:**
   - *Fix:* Facts created via MCP `remember` or automatic coding-tool hooks are marked `trust_level = 'unverified'` until approved (via `vael approve` CLI in Phase 2 or Inbox in Phase 4). `recall` accepts `include_unverified: bool = false` (defaulting to `false`, and clearly labeling unverified results when `true`). Calling `forget(fact_id)` over MCP creates a **deletion request** in the Inbox rather than immediately deleting data; when the human owner approves `forget`, it deletes **every version sharing that `fact_key`** (and invalidates any summary built from it) so deleted text never survives in history.
4. **Deleting One Source Cascading to Shared Facts:**
   - *Fix:* Do not put `source_id ... ON DELETE CASCADE` on `fact`. Store all source provenance exclusively in `fact_evidence (fact_id, source_id REFERENCES source ON DELETE CASCADE, ...)`. Deleting a source cascades only to its `fact_evidence` rows, and any `fact` whose remaining `fact_evidence` count reaches `0` is then deleted (along with its vector, `fact_entity` links, and stale-marking dependent summaries). Because versioned copies also copy `fact_evidence`, active copies are never orphaned when an earlier row is retired.
5. **Relative Time Anchoring (`"next Friday"`):**
   - *Fix:* Add `occurred_at timestamptz NOT NULL DEFAULT now()` to `source` (when the note/chat happened, distinct from `created_at` upload time) and pass it into extraction so relative dates resolve to concrete ISO timestamps.
6. **Filtered Vector Search Under-Returning:**
   - *Fix:* Require `pgvector >= 0.8.0` and set `SET LOCAL hnsw.iterative_scan = strict_order;` (or `relaxed_order`) inside the vector search query so selective `space_id` / temporal `WHERE` clauses still return full `LIMIT 50` candidates.

---

## 2. Analyse the Existing Project & Proposed Architecture

### 2.1 Existing Project Inspection
Inspecting `/Users/syashasvi/Antigravity_proj/VAEL`:
- Clean git repository on branch `main` (`1c96455 Initial commit`), containing only `README.md` (`# VAEL`) and `IMPLEMENTATION_PLAN.md`.

### 2.2 System Architecture
```text
┌──────────────────────┐       ┌──────────────────────┐
│   AI Coding Tools    │       │    Next.js Web UI    │
│  + Auto-Capture Hooks│       │ (Ask, Inbox, Brain,  │
└──────────┬───────────┘       │  Timeline, Library)  │
           │ MCP (stdio/HTTP)  └──────────┬───────────┘
           ▼                              │ REST / SSE
┌──────────────────────┐       ┌──────────▼───────────┐
│   MCP Server (Py)    │       │   FastAPI Backend    │
└──────────┬───────────┘       └──────────┬───────────┘
           │                              │
           └──────────────┬───────────────┘
                          ▼
               ┌─────────────────────┐
               │   vael/core (Py)    │  ◄── Shared domain, authz,
               │  bitemporal, recall │      scrubbing, explainability
               └──────────┬──────────┘
                          │
        ┌─────────────────┼─────────────────┐
        ▼                 ▼                 ▼
┌───────────────┐ ┌───────────────┐ ┌───────────────┐
│  PostgreSQL   │ │ Python Worker │ │  File Store   │
│ pgvector≥0.8  │◄┤ SKIP LOCKED   │ │ (Local -> S3) │
│ pg_trgm + FTS │ │ queue + cron  │ └───────────────┘
└───────────────┘ └───────┬───────┘
                          │
                          ▼
               ┌─────────────────────────┐
               │ Hosted LLM (Extraction) │
               │ Local bge-m3 + reranker │
               └─────────────────────────┘
```

### 2.3 Database Schema Design
1. **Core Tables:**
   - `space (id, name, description, created_at)`
   - `source (id, space_id, kind, title, uri, content, content_hash, trust_level, occurred_at, created_at, UNIQUE(space_id, content_hash))` — `content` is pre-scrubbed; `occurred_at` anchors relative dates.
   - `entity (id, space_id, type, name, aliases text[], description, merged_into uuid REFERENCES entity, created_at)`
   - `fact (id, fact_key uuid NOT NULL DEFAULT gen_random_uuid(), space_id, subject_id, predicate, statement, confidence, status, trust_level, valid_from, valid_to, recorded_at, retired_at, supersedes uuid REFERENCES fact, superseded_by uuid REFERENCES fact, embedding vector(1024), search tsvector GENERATED ALWAYS AS (to_tsvector('english', statement)) STORED)` — all versions of a fact share `fact_key` (indexed).
   - `fact_evidence (id, fact_id uuid REFERENCES fact ON DELETE CASCADE, source_id uuid REFERENCES source ON DELETE CASCADE, quote text, char_start int, char_end int, recorded_at timestamptz DEFAULT now())` — sole link between facts and sources.
   - `fact_entity (fact_id uuid REFERENCES fact ON DELETE CASCADE, entity_id uuid REFERENCES entity ON DELETE CASCADE, role text, PRIMARY KEY (fact_id, entity_id))`
2. **Governance, Queue & Intelligence Tables:**
   - `entity_merge_log (id, space_id, source_entity_id, target_entity_id, previous_state jsonb, merged_at, reverted_at)`
   - `review_item (id, space_id, item_type, new_fact_id, target_fact_id, reason, status, resolved_at, resolution_note)` — unified Inbox queue for `conflict`, `unverified_write`, and `deletion_request`.
   - `job (id, type, payload jsonb, status, attempts, max_attempts, run_at, locked_at, locked_by, last_error, tokens_used, created_at)`
   - `client_token (id, name, token_hash, prefix, permissions jsonb, revoked_at, last_used_at, created_at)`
   - `summary (id, space_id, entity_id, topic, content, cited_fact_ids uuid[], is_stale boolean, updated_at)`
   - `library_doc (id, space_id, file_path, content_hash, source_id, synced_at)`
   - `audit_log (id, actor_type, actor_id, action, space_id, target_type, target_id, metadata jsonb, created_at)`

### 2.4 Proposed Monorepo Layout
```text
vael/
├── core/               # DB pool, scrubber, chunker, extraction, entities, bitemporal conflicts, recall, reflect
├── api/                # FastAPI routes, owner auth, SSE events
├── mcp/                # Python MCP SDK server
├── hooks/              # Coding-tool automatic capture hooks
├── worker/             # Async SKIP LOCKED worker + Reflect + Library sync
├── web/                # Next.js + TypeScript + react-force-graph-3d
├── db/
│   └── migrations/     # Numbered SQL migrations
├── evals/              # 20 -> 100 QA dataset + Vael vs Hindsight comparison runner
├── scripts/            # Encrypted backup/restore scripts
├── docker-compose.yml  # Postgres (pgvector >= 0.8.0 + pg_trgm) + services
└── pyproject.toml      # uv-managed Python 3.12+ project
```

---

## 3. Evaluate the Technical Approach

| Decision | Chosen Approach | Rationale & Trade-offs |
| :--- | :--- | :--- |
| **DB Driver & SQL** | **`psycopg` (v3 async) + Pydantic v2 + raw SQL migrations** | Full control over `SET LOCAL hnsw.iterative_scan`, bitemporal `WHERE` clauses, `FOR UPDATE SKIP LOCKED`, and `fact_evidence` orphan cleanup without ORM friction. |
| **Hosted LLM + Local Embeddings** | **Hosted LLM API** (`extraction`, `conflicts`, `reflect`) + **Local `bge-m3` & `bge-reranker-v2-m3`** | High JSON extraction accuracy from hosted LLMs while keeping high-volume vector/rerank inference free and local; pre-save scrubbing prevents secret leakage. |
| **Bitemporal Immutability** | **Retire + Insert Copy** on state change | Preserves exact historical belief state (`recorded_at`/`retired_at`) alongside real-world validity (`valid_from`/`valid_to`) at the cost of slightly more `fact` rows. |
| **Explainable Recall** | **Per-leg rank tracking** in `vael/core/recall.py` | Returning `{vector_rank, keyword_rank, graph_rank, time_rank, rrf_score, rerank_score}` per fact adds negligible overhead and powers *"Why this answer?"* in both MCP metadata and Ask UI. |

---

## 4. Detailed Implementation Roadmap (Revised Build Order)

> **Build Philosophy:** Get the core `remember → extract → recall` loop working end-to-end over **MCP** with a **20-question eval + Hindsight baseline** first, then layer in **conflict/bitemporal governance**, then build the **Web UI**, **automatic capture hooks**, **Reflect**, and **hardening**.

---

### Phase 1: Foundation (Docker, Schema, `uv`, Pre-Save Scrubbing, Sources)
- **Objective:** Stand up PostgreSQL (`pgvector >= 0.8.0`, `pg_trgm`), `uv` Python 3.12 workspace, core schema, pre-save secret scrubbing, and source ingestion.
- **Features & Functionality:**
  - `docker-compose.yml` running Postgres with `pgvector >= 0.8.0` and `pg_trgm`.
  - Migrations for `space`, `source` (with `occurred_at`), `entity`, `fact`, `fact_evidence`, `fact_entity`, `job`, `client_token`, `review_item`, `audit_log`.
  - Deterministic pre-save secret/PII scrubber (`vael/core/redactor.py`) executed **before** hashing and storing `source`.
  - `vael/core/sources.py` (`create_source` with `(space_id, content_hash)` dedup and `occurred_at`) + minimal FastAPI endpoints (`/auth/login`, `/spaces`, `/sources`).
- **Files/Modules Affected:** `pyproject.toml`, `docker-compose.yml`, `db/migrations/001_initial.sql`, `vael/core/db.py`, `vael/core/redactor.py`, `vael/core/sources.py`, `vael/api/*`.
- **Dependencies:** Docker, `uv` + Python 3.12.
- **Expected Outcome:** Clean database up via Docker; secrets are scrubbed prior to persistence; sources store `occurred_at` and deduplicate cleanly.
- **Testing & Validation Criteria:** Unit tests verifying API keys/passwords/tokens are redacted before `source` insert; integration test for `content_hash` deduplication and `pgvector >= 0.8.0` `iterative_scan` support.

---

### Phase 2: Core MCP Loop (`remember → extract → recall`) + 20-Question Eval & Hindsight Baseline
- **Objective:** Deliver a working daily-driver MCP server for notes/remember → extraction → hybrid recall, validated by a 20-question eval compared against Hindsight.
- **Features & Functionality:**
  - Postgres `SKIP LOCKED` worker (`vael/worker/runner.py`) with retry/dead-letter handling and token logging.
  - Overlapping chunker (`char_start`, `char_end` matching scrubbed `source.content`).
  - Hosted LLM strict-JSON extraction (`vael/core/extraction.py`) anchored by `source.occurred_at` to resolve relative dates, writing `fact` + `fact_evidence`.
  - Entity resolution (`vael/core/entities.py`) using aliases, `pg_trgm`, and embeddings.
  - **Shared Native Mac Model Service (`vael/models`):** Single local HTTP/IPC process outside Docker shared by API, worker, and MCP server; loads `bge-m3` and `bge-reranker-v2-m3` once, uses half precision (fp16) where supported, unloads after 10 idle minutes, and allows switching the reranker off in config (`VAEL_RERANKER_ENABLED=false`). Update `scripts/uninstall.sh` with any new service/cache/config paths.
  - 4-way hybrid recall (`vael/core/recall.py`):
    - Inline space-permission + bitemporal date predicates (`as_of` for world validity, `known_at` for system belief) + `include_unverified` flag (default `false`; clearly labels unverified results when `true`) + `SET LOCAL hnsw.iterative_scan = strict_order`.
    - Vector + Keyword (`tsvector`) + 1–2 hop Graph (`fact_entity`) + Time leg.
    - RRF fusion + `bge-reranker-v2-m3` over top 50 + `max_tokens` packing.
    - **"Why this answer?"** metadata attached to each returned fact (per-leg ranks, RRF score, rerank score).
  - CLI (`vael/cli.py`): `vael approve <fact_id>` and `vael approve --source <source_id>` so unverified facts saved via `remember` can be approved immediately in Phase 2 before the Web Inbox exists.
  - MCP Server (`vael/mcp/server.py`) with `remember(text, space, occurred_at)` (writing `trust_level = 'unverified'`), `recall(query, space, as_of, known_at, max_tokens, include_unverified)`, `history(fact_id)`, and `forget(fact_id)` (creating a `deletion_request`).
  - **20-Question Eval + Hindsight Comparison:** Run 20 curated questions through both Vael and Hindsight as a reference comparison for recall@5, groundedness, and latency.
- **Files/Modules Affected:** `vael/core/chunker.py`, `vael/core/extraction.py`, `vael/core/entities.py`, `vael/core/models/*`, `vael/core/recall.py`, `vael/core/authz.py`, `vael/worker/runner.py`, `vael/mcp/server.py`, `vael/cli.py`, `evals/*`.
- **Dependencies:** Phase 1; hosted LLM API key; local `bge-m3` & `bge-reranker-v2-m3`.
- **Expected Outcome:** An AI coding tool can `remember` and `recall` over MCP, the owner can approve unverified facts via `vael approve` (or inspect them with `include_unverified=true`), and Vael has initial eval metrics benchmarked alongside Hindsight.
- **Testing & Validation Criteria:** MCP integration tests (including space-isolation & `unverified` default on agent writes); 20-question eval report comparing Vael vs Hindsight; recall latency <500ms (without reranker) benchmarked on synthetic data.

---

### Phase 3: Truth Over Time (Conflicts, Immutable Versioning, Inbox Backend, Deletion & 50–100 Q Eval)
- **Objective:** Implement conflict resolution, immutable bitemporal updates, `fact_evidence` orphan cleanup, and scale the eval suite to 50–100 questions.
- **Features & Functionality:**
  - Conflict classifier (`vael/core/conflicts.py`):
    - Same meaning -> append new `fact_evidence` row to existing `fact`.
    - New additive info -> insert new `fact`.
    - Clear replacement (e.g., new deadline for single-valued predicate) -> **retire old row (`retired_at = now()`), insert a new row sharing the same `fact_key` with `valid_to` / `valid_from`, and copy its `fact_evidence` and `fact_entity` rows** to the new `fact_id` so provenance and entity links are preserved.
    - Unclear conflict / low confidence -> create `review_item` (`conflict`).
  - Inbox resolution service (`Accept`, `Keep both`, `Edit`, `Reject`, approve `unverified` writes, approve/deny `forget` deletion requests).
  - Source/fact deletion (`vael/core/history.py`): deleting a `source` cascades `fact_evidence` and deletes any `fact` with 0 remaining evidence rows; owner-approved `forget` deletes **every version sharing that `fact_key`** (including all their `fact_evidence`, `fact_entity`, and vectors) and marks any `summary` built from any version stale.
  - Reversible entity merges (`entity_merge_log`).
  - Expand `evals/` to **50–100 questions** (changed deadlines, similar-named people, unanswerable queries) and re-run Vael alongside Hindsight for reference comparison.
- **Files/Modules Affected:** `vael/core/conflicts.py`, `vael/core/history.py`, `vael/api/routes/inbox.py`, `vael/api/routes/facts.py`, `evals/*`.
- **Dependencies:** Phase 2.
- **Expected Outcome:** Time-travel queries (`as_of` + `known_at`) accurately return what was true in the world *and* what Vael believed on any past date; `<2%` outdated facts returned as current; ≥85% recall@5; ≥95% groundedness; 0 space leaks.
- **Testing & Validation Criteria:** Bitemporal unit tests (old row retired, copy with `valid_to` + copied `fact_evidence`/`fact_entity` inserted, `as_of`/`known_at` before/after returns exact expected state); `forget` removes all `fact_key` versions and invalidates summaries; `fact_evidence` shared-fact deletion test; full 50–100Q eval gate pass.

---

### Phase 4: Web Application (All 6 Screens + "Why This Answer?")
- **Objective:** Build the full Next.js + TypeScript user interface for visual exploration, search explainability, inbox triage, and access control.
- **Features & Functionality:**
  - **Ask:** Search bar, synthesized answer, clickable source citations (highlighting exact `fact_evidence` span), and **"Why this answer?"** expandable badge showing Vector / Keyword / Graph / Time ranks + RRF + Reranker score.
  - **Inbox:** Side-by-side conflict resolution (`Accept`, `Keep both`, `Edit`, `Reject`), `unverified` agent/hook write approvals, and `forget` deletion request approvals.
  - **Brain (`react-force-graph-3d`):** Near-black background, color-coded + text-labeled nodes (blue = people, green = places, amber = goals, violet = projects), degree-based sizing, pulsing recalled nodes, progressive loading (top-N + expand on click).
  - **Timeline:** Date slider querying memory state `as_of` any historical date.
  - **Library:** Synced Markdown manuals from a configured local folder (`vael/worker/library_sync.py`).
  - **Access:** Create/revoke tool tokens, per-space `read`/`write` permissions, and `audit_log` viewer.
- **Files/Modules Affected:** `vael/api/routes/graph.py`, `vael/api/routes/library.py`, `vael/api/routes/tokens.py`, `vael/api/routes/audit.py`, `vael/worker/library_sync.py`, `vael/web/*`.
- **Dependencies:** Phase 3.
- **Expected Outcome:** Complete visual second-brain workspace covering all 6 screens.
- **Testing & Validation Criteria:** API performance (<300ms for top-150 graph nodes), UI smoke tests for Inbox approval flows, Timeline scrubbing, and "Why this answer?" rendering.

---

### Phase 5: Automatic Capture (Coding Tool Hooks)
- **Objective:** Automatically capture useful session facts from coding tools so memory does not depend on the AI remembering to call `remember`.
- **Features & Functionality:**
  - Hook scripts/CLI (`vael/hooks/`) for coding tools (e.g., session-end / transcript-delta hook) that filter noise, run pre-save secret scrubbing, and submit `source`s with `occurred_at` and `trust_level = 'unverified'` (or configurable per-space auto-trust).
  - Rate/dedup guard so repeated hooks don't spam the extraction queue.
- **Files/Modules Affected:** `vael/hooks/*`, `vael/api/routes/sources.py`.
- **Dependencies:** Phase 2 & Phase 4 (Inbox for reviewing captured facts).
- **Expected Outcome:** Coding sessions automatically feed decisions, fixes, and project context into Vael.
- **Testing & Validation Criteria:** Hook dry-run tests verifying secret scrubbing, deduplication, and low-noise filtering.

---

### Phase 6: Intelligence (Reflect & Summaries)
- **Objective:** Generate scheduled project/topic summaries that automatically invalidate when cited facts change.
- **Features & Functionality:**
  - Scheduled `Reflect` worker job (`vael/core/reflect.py`) synthesizing active facts per project/entity and storing `cited_fact_ids`.
  - Mutation hooks on fact retirement, edit, or deletion that flip `summary.is_stale = true`.
  - `POST /reflect` REST endpoint and MCP `reflect(topic)` tool.
- **Files/Modules Affected:** `vael/core/reflect.py`, `vael/worker/runner.py`, `vael/api/routes/reflect.py`, `vael/mcp/server.py`.
- **Dependencies:** Phase 3.
- **Expected Outcome:** Up-to-date, citation-backed project summaries with automatic staleness detection.
- **Testing & Validation Criteria:** Integration test verifying that retiring or deleting a cited fact marks `summary.is_stale = true` and triggers regeneration.

---

### Phase 7: Hardening, Optional Capture Formats & Remote Access
- **Objective:** Productionize backups, security, optional PDF/web capture, and optional cloud OAuth.
- **Features & Functionality:**
  - Encrypted, expiring backup & restore scripts (`scripts/backup.sh`, `scripts/restore.sh` using `age`/`GPG`).
  - *(Optional Enhancement)* PDF text extraction and web-page clipper (strictly `untrusted` until Inbox approval).
  - *(Optional Enhancement)* Public HTTPS + OAuth 2.1 wrapper for cloud AI apps (after local/Tailscale usage is proven).
- **Files/Modules Affected:** `scripts/*`, `vael/core/parsers/*`, `vael/api/oauth/*`.
- **Dependencies:** Phases 1–6.
- **Expected Outcome:** Hardened personal deployment with encrypted expiring backups and zero cross-space leakage.
- **Testing & Validation Criteria:** Backup/restore round-trip test, security audit of token revocation and untrusted-fact quarantine.

---

## 5. Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **Time-travel / Belief Corruption** | Incorrect historical answers | Immutable belief rows (`retired_at` + copy with `valid_to`), `occurred_at` anchoring, and bitemporal `WHERE` clauses tested in `evals/`. |
| **Prompt Injection & Tool Poisoning** | Malicious web text or agent writes hijack AI tools | Agent `remember` & hooks default to `unverified`; `forget` queues a deletion request; retrieved facts wrapped as structured data, never instructions. |
| **Secret Leakage to Hosted LLM** | Credentials sent to third-party API | Mandatory deterministic pre-save scrubber in Phase 1 before `source` storage or LLM calls. |
| **Filtered Vector Search Under-Returning** | Missing relevant facts in selective spaces | `pgvector >= 0.8.0` with `SET LOCAL hnsw.iterative_scan = strict_order`. |
| **Wrongly Merged Entities** | Conflating distinct people/projects | Require alias/trigram + semantic match; route ambiguous matches to Inbox; reversible `entity_merge_log`. |
| **Hosted LLM Cost & Local Rerank Latency** | High API spend or slow recall | Log `tokens_used` per job; cache embeddings; run `bge-reranker-v2-m3` only on top 50 RRF candidates. |

---

## 6. Completion Criteria

1. **Core Loop & Evals:** `remember → extract → recall` works end-to-end over MCP; Vael meets ≥85% top-5 recall, ≥95% groundedness, <2% outdated rate, 0 space leaks, and <500ms non-reranked recall at 100k facts (with Hindsight run alongside as a reference comparison, not a pass/fail gate).
2. **Bitemporal & Evidence Integrity:** `as_of` and `known_at` queries return accurate historical world & belief state; versioned copies retain `fact_evidence` and `fact_entity`; deleting one source preserves facts supported by other `fact_evidence` rows; `forget` deletes every version sharing `fact_key` and invalidates dependent summaries.
3. **Trust & Governance:** Pre-save scrubbing strips secrets; agent writes are `unverified` and `forget` requests require owner approval in Inbox.
4. **UI & Experience:** All 6 Next.js screens (**Ask** with *"Why this answer?"*, **Inbox**, **Brain**, **Timeline**, **Library**, **Access**) are functional and responsive.
5. **Automatic Capture:** Coding tool hooks capture session facts automatically without manual `remember` calls.
