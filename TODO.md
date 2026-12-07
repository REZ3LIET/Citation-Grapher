# Deferred Work

This file tracks work deliberately excluded from the first implementation pass.
Items here must not be presented as available v1 behavior.

## Priority explorer fixes — completed

- [x] Aggregate repeated coverage warnings as one message with an occurrence count.
- [x] Support Boolean topic filtering with required topics (AND) and alternative topics (OR).
- [x] Show every applicable guiding-topic tag on each paper card.
- [x] Organize dense graphs by discovery level and provide alternate layouts.
- [x] Add graph selection history and a one-click reset to the full graph.

## Priority discovery workflow — completed

- [x] Retry provider throttling with bounded backoff and schedule forward retrieval before bibliography-heavy backward retrieval.
- [x] Support citation discovery from one or more resolved seed papers.
- [x] Add bounded topic search, result review, and selected-paper graph creation.

## Next up

- [ ] Remove the PDF-upload seed option and the GROBID dependency. It is the
  only GROBID consumer (`POST /api/seed-pdfs/identify`), discovery never uses
  it, and dropping it keeps a hosted backend to one small container. Remove:
  - `addPdf`, `pdfStatus`, and the "Or add a paper PDF" field in
    `frontend/src/features/configuration/StudyConfiguration.tsx`, plus the
    "processed by local GROBID" assertion in `StudyConfiguration.test.tsx`;
  - `identifyPdf` in `frontend/src/api/client.ts` and `.pdf-seed` in
    `frontend/src/styles.css`;
  - the `/seed-pdfs/identify` route and its import in `backend/app/api/routes.py`;
  - `backend/app/providers/grobid.py` (its `extract_pdf_references` is already
    unused);
  - `grobid_base_url` in `backend/app/core/config.py`,
    `CITATION_GRAPHER_GROBID_BASE_URL` in `.env.example` and
    `docker-compose.yml`, and the `grobid` service with its `pdf` profile;
  - PDF/GROBID mentions in `README.md`, `DOCUMENTATION.md`, and `CLAUDE.md`.

  Keep `python-multipart`: CSV import (`/api/import`) still uploads files.
  Verify with `pytest`, `npm test`, and `npm run build`.
- [ ] Sync `IMPLEMENTATION_PLAN.md` with the opt-in `topic_filter` run setting.
  The plan still says guiding topics "never prune discovery", while
  `DiscoveryRunner._prune_by_topic`, `README.md`, and `DOCUMENTATION.md` §10.1
  describe opt-in per-level pruning.

## Scale beyond the local MVP

- Define artifact retention, run expiration, disk quotas, cleanup, and recovery
  of abandoned runs.
- Add PostgreSQL and a distributed worker queue before supporting horizontally
  scaled or multi-instance execution.
- Evaluate configurable limits above 1,000 papers only after durable execution,
  API-budget controls, and graph-rendering performance are in place.

## Provider coverage and API budgets

- Add and reconcile citation providers beyond the current OpenAlex, arXiv,
  ACL Anthology, and Semantic Scholar forward fallback while preserving a fully
  functional keyless path; expose disagreements and provider-specific coverage.
- Define per-provider request budgets, caching policy, circuit breakers, and
  user-visible estimates before starting expensive runs.
- Add a provider cache that respects upstream terms and metadata freshness.
- Measure OpenAlex rate-limit behavior under forward and bidirectional expansion.
- Tune candidate page, frontier, and run-wide request budgets from observed
  keyless-provider behavior without weakening explicit coverage reporting.

## Discovery capabilities

- Add a downloadable local topic corpus/index so topic search can run without
  network access; the current bounded topic search uses keyless OpenAlex and
  falls back to arXiv when OpenAlex is rate-limited or out of daily budget.
- Add a foundational-paper discovery mode using backward citation tracing and
  influence-based ranking. Evaluate DFS as one traversal option, but do not treat
  traversal order alone as evidence that a work is foundational.
- Improve relevance ranking by combining semantic similarity, citation proximity
  to seeds, and recency; keep each signal visible and configurable.
- Construct hybrid topic/citation graphs.
- Evaluate better resolution for arbitrary publication pages.
- Investigate citation-context enrichment where a suitable provider permits it.

## Analysis and visualization

- Add community detection, centrality metrics, path analysis, and clustering.
- Add scalable server-side graph aggregation for graphs beyond the v1 limit.
- Add saved filter views and shareable explorer configurations.
- Evaluate WebGL rendering for dense graphs (citation-layer, force, and grid
  layouts already exist in `GraphCanvas`).

## Product and operations

- Add authentication, ownership, sharing, and multi-user isolation if deployed
  beyond a trusted local environment.
- Add live progress transport using server-sent events or WebSockets; the UI
  currently polls `GET /runs/{id}` every 1.5 s.
- Define production observability, backup, privacy, and deployment policies.
  Hosting constraints: discovery runs in an in-process background thread and
  checkpoints to SQLite plus `data/runs/`, so the backend needs one long-lived
  instance with a persistent disk (e.g. a VM with Docker Compose). Serverless
  hosts (Vercel) do not fit; Cloud Run fits only with always-on CPU, exactly one
  instance, and Cloud SQL/Cloud Storage replacing local storage.
- Add internationalization and expanded accessibility testing.
