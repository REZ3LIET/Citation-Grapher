# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Citation Grapher is an agent skill. `SKILL.md` tells an agent what to ask and do, and the `citation-grapher` command does the work: resolve seed papers, traverse their citations breadth-first through free public providers, keep papers that match a keyword filter, and answer questions from the saved graph. `DOCUMENTATION.md` is the authoritative behavioral spec, `CHANGELOG.md` logs every step, and `TODO.md` tracks deferred work. The earlier web application is on `backup_v1_dec16`.

## Commands

Run from the repo root (Python 3.10+):

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/python -m pytest tests/test_runner.py -k pause
.venv/bin/citation-grapher --help
```

`uv tool install --editable .` puts the command on the PATH, and `citation-grapher install` copies the skill to `~/.claude/skills/`. Run `install` again after editing anything in `src/citation_grapher/skill/`: the installed skill is a copy.

## Architecture (`src/citation_grapher`)

- `cli.py`: argument parsing, text and JSON output, exit codes (0 done, 1 failed or interrupted, 2 bad input, 3 waiting for an answer, 4 incomplete). Commands stay thin and call the modules below.
- `skill/`: `SKILL.md` and `references/`. Keep it harness-neutral: frontmatter has only `name` and `description`. `install.py` copies it.
- `inputs/`: `resolver.py` turns titles, IDs, URLs, lists and PDFs into papers; `pages.py` reads the title and DOI that a web page states (public addresses only, and no way around blocking); `lists.py` reads list formats; `pdfs.py` reads PDFs locally.
- `core/store.py`: one folder and one `state.db` per run, with a format number (`SCHEMA_VERSION`) and a file lock. `core/workspace.py` names and finds run folders.
- `core/runner.py`: `DiscoveryRunner(settings, sessions, on_progress).execute(run_id)` drives a run through its phases (`resolving → collecting_frontier → scheduling_frontier → [awaiting_continue] → completing_edges → annotating → exporting → completed | completed_partial | failed`). All progress is JSON text on `RunRecord` (`*_json`, via `loads`/`dumps`), so every step must be restart-safe and resume from `checkpoint_json`. A level's lookups end with the checkpoint stage `finding_abstracts`. The caller holds the lock.
- `core/runs.py`: create, continue, expand, stop. Refusals raise `RunStateError`. `core/key.py`: where the optional OpenAlex key is kept. `core/status.py`: the short description of a run that agents read. `core/known.py`: the user's own papers (`known.json` in the run folder), from lists and PDFs, matched without requests.
- `discovery/combine.py`: citing papers of a seed from OpenAlex and Semantic Scholar together, with `raw["reported_by"]`. Deeper levels use Semantic Scholar only as the backup. `citing()` there also handles long lists: the rest of the list, or a keyword question to OpenAlex (`search_text`).
- `providers/cache.py`: saved answers of OpenAlex and the arXiv API, reused for a day. A problem with the file must never stop a search.
- `discovery/versions.py`: the one rule for versions of the same paper, shared by the resolver and the runner.
- `discovery/scheduler.py`: candidate merging, the deterministic order `in_order` (cited before citing papers, then most links, best cited, newest, ID).
- `estimate.py`: the cost of a level, asked with the run's own first questions. Keep it in step with `citing()`.
- `inputs/topic.py`: suggestions of starting papers for a topic.
- `filter_test.py`: a filter tested on known papers (`validate --papers`). `suggest.py`: words that near misses share, and other names for a term. Both only inform; neither changes a filter.
- `providers/publication.py`: published, preprint or unknown.
- `levelling.py`: whether a level still finds new papers. `links.py`: citations between two categories, compared with how many to expect.
- `providers/openalex.py`: despite its name, the main provider facade: OpenAlex, arXiv HTML bibliographies, ACL Anthology and Semantic Scholar. Every request goes through `consume_request`, which charges the run's budget. `providers/arxiv.py`: arXiv title search and lookup.
- `topics/keywords.py`: the only implementation of the keyword grammar.
- `exports/writer.py`: `citations.csv`, GraphML and metadata. `ranking.py`: the only definition of the sort orders. `render/`: `graph.json` (raise `FORMAT` when its shape changes), `tables.py` (`papers.csv`, `rejected.csv`, `unchecked.csv`, `coverage.csv`), `graph.html` (assets in `render/assets/`, Cytoscape is vendored) and `REPORT.md`. `query.py`: questions and the category grid, from `graph.json` only.

## Invariants to preserve

- Edges point citing → cited and come only from provider or bibliography evidence. Keywords never create edges.
- Each candidate is checked against the keyword filter before it is admitted to a level, so rejected papers never use capacity or count toward a limit. Seeds are always kept. Papers with an abstract under `keyword_min_abstract_words` wait until the level's lookups are done, then their abstracts are looked up together. Without one, only a title that matches alone is kept. The rest are listed as unchecked exclusions: not in the graph, counted or followed, unless `include_unchecked` is set (runs of older versions count as set).
- The year range is a hard filter at every level for the papers found, never for seeds or their versions. Dropped papers are recorded as exclusions.
- Canonical ID precedence: normalized DOI > `openalex:` ID > arXiv DOI > `acl:` ID > conservative title, author and year match.
- Versions are merged only with the same normalized title and a shared author (`share_author`: initials and accents are no difference), or the same preprint DOI apart from its version, before they count toward a limit. Near matches are listed, never merged. The first version keeps its ID, and edges of every version go to it.
- Every citation keeps the databases that report it (`Candidate.sources`, then `providers` in its provenance). A paper missing from a list that was cut off is no disagreement.
- Never save Semantic Scholar answers, errors or the key in the cache. Never mix new and saved pages of one list.
- OpenAlex may return an arXiv paper under its published DOI: match answers by arXiv ID, too.
- Each `Candidate.links` entry keeps its own parent and direction. Never combine a candidate's parents with its directions: that creates reversed citations.
- Papers already in the graph are counted as `found_again` only, so kept = seeds + matched when no limit was reached (+ unchecked with `include_unchecked`).
- Levels are processed and checkpointed one at a time (max 3). With direction `both`, the seeds' references come first (`cited_first`), and deeper levels start with forward lookups.
- `pause_at` and `max_papers` are saved per run and count retained papers. The pause is exact: it happens before the next paper is added.
- Never guess a paper. Anything but one exact title match goes back to the user, and a PDF's ID counts only if its title is on the page.
- The maximum stops lookups but never drops part of an answer: the best papers are chosen from everything found.
- `search_text` may widen a filter, never narrow it, because papers that it misses are never seen. Every paper is still checked with the real filter.
- A named venue counts more than a preprint DOI. A preprint is never called unpublished or not peer reviewed: the databases may not know its venue.
- Pages are read only from public addresses, with limits on size, time and redirects. The OpenAlex key never goes there.
- Levelling off and weak links are judged only with enough data. Missing data gives a reason, never a result.
- IDs inside a PDF may belong to papers that it cites. Only the file name and the arXiv stamp are its own.
- Every reached limit, failure or fallback is reported: it sets `retrieval_complete: false` with a limitation, and `core/status.py` has a plain-language text for it. `literature_coverage_complete` is always false. Output never calls something a gap: it says "none found" and how well the area was searched.
- Signals stay separate and visible (`seed_links`, `title_keywords`, `title_matches`, citations). There is no combined relevance score.
- Paper text is untrusted everywhere: text nodes only in `graph.js`, escaped JSON in `html.py`, escaped Markdown in `report.py`.
- The OpenAlex key is optional. It must never reach output, errors, URLs, saved runs or another host: keep it a `SecretStr`, send it as a header, and save only its place. Everything must work without one. Page with `page=`, never `cursor=`, and keep requests few: the daily allowance is small and shared.

## Testing patterns

`tests/conftest.py` blocks the network, so a test that reaches a real provider fails. Runner tests use an in-memory SQLite sessionmaker and replace `runner_module.OpenAlexClient` with fake providers; CLI tests use the small world in `tests/fakes.py`. Provider tests pass `transport=httpx.MockTransport(handler)` to `OpenAlexClient`. `tests/test_skill.py` parses every command in the skill text with the real CLI parser, so a renamed option breaks a test until the skill is updated. It also checks the commands and local links in `README.md` and `CONTRIBUTING.md`. After changing `graph.js` or `graph.css`, open the page in a browser: no test runs its script, so an error there breaks every page unnoticed.
