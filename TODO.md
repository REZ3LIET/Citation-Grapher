# Deferred Work

Items here are not available yet. Finished work is in `CHANGELOG.md`.

## Next up

- [ ] Try `/citation-grapher` in real Claude Code sessions and adjust `SKILL.md`
  where the agent hesitates or skips a step.
- [ ] Test the skill in Codex (`citation-grapher install --platform codex`), then in
  other agents.
- [ ] Review the default of 300 citing papers from OpenAlex per paper. The other cap
  is 600, and three more pages cost little.

## Coverage (next plan)

- Add papers from an OpenAlex keyword search to those found through citations, and
  mark how each paper was found. The sample filter has 6,406 matches, and a search
  costs ten times as much as a citation lookup, so it needs its own limit.
- Show weak links between the categories of a `grid`. Citations that were not
  collected must not look like weak links.
- Report when a search levels off, across levels and keyword searches. The report
  shows only the simple counts now.
- Find other versions of the seeds before the search starts.
- Use links to seeds, not only citations, for the order in which papers are added.
- Let `known` read folders of PDFs.

## Discovery capabilities

- Add a foundational-paper discovery mode using backward citation tracing and
  influence-based ranking. Evaluate DFS as one traversal option, but do not treat
  traversal order alone as evidence that a work is foundational.
- Offer to re-check "unchecked" papers (no abstract) when a later provider
  response supplies an abstract, instead of keeping them unjudged.
- Evaluate better resolution for arbitrary publication pages.
- Investigate citation-context enrichment where a suitable provider permits it.

## Analysis and visualization

- Community detection, centrality measures and clustering.
- Compare or merge two runs.
- WebGL rendering, if graphs above 1,000 papers become common.

## human_skill (later)

A version for people, in its own branch or repository. It starts from
`backup_v1_dec16`.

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
- Hosting, accounts and keys for this version are still open. See the deployment
  notes in `DOCUMENTATION.md` on `backup_v1_dec16`.
