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

- [x] Remove the PDF-upload seed option and the GROBID dependency (route,
  provider module, config, Compose service, UI field). See `CHANGELOG.md` Step 1.
- [x] Restrict discovery with a Boolean keyword filter on title and abstract,
  checked as papers are collected so only relevant papers count toward the
  500/1,000 limits; replaces embedding-based topic relevance; editable and
  validated on the config page. See `CHANGELOG.md` Steps 2–5.
- [x] Sync `IMPLEMENTATION_PLAN.md`: a header note marks the "topics never prune"
  policy and GROBID as superseded.
- [ ] Simplify the UI into two search-engine-style pages. This reorganizes the
  existing inputs; no input's behavior changes.
  - **Page 1, search:** a centered query box, like a web search engine's start
    page. The query accepts only seed IDs and URLs (DOI, OpenAlex, arXiv, ACL
    Anthology), and the user supplies every seed. The other existing inputs sit
    with the query box: keyword filter (with its live check and plain-English
    explanation), year range, direction, and levels. CSV import stays available
    from this page.
  - **Page 2, results:** the query and its inputs are in a top bar. The center
    shows the run's progress while discovery runs (stop, warnings, the
    500-paper continue prompt), then the final results (explorer and exports)
    in the same place. Editing the top bar and submitting starts a new run.
  - The "Search by topic" seed-selection mode is removed, because seeds come
    only from the query box. This replaces the current four-screen flow:
    configuration, topic-search seed picking, Discovery page, Explorer.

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
- Match keywords in the introduction or full text, not only the title and
  abstract. Keyless full text exists only for arXiv papers (arXiv HTML), at one
  extra request per candidate against the 1,500-request run budget; a bounded
  fallback for arXiv papers whose abstract does not match is the cheapest
  option.
- Offer to re-check "unchecked" papers (no abstract) when a later provider
  response supplies an abstract, instead of keeping them unjudged.
- Improve relevance ranking by combining keyword matches, citation proximity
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
