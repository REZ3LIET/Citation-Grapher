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
- `inputs/`: `resolver.py` turns titles, IDs, URLs, lists and PDFs into papers; `lists.py` reads list formats; `pdfs.py` reads PDFs locally.
- `core/store.py`: one folder and one `state.db` per run, with a format number (`SCHEMA_VERSION`) and a file lock. `core/workspace.py` names and finds run folders.
- `core/runner.py`: `DiscoveryRunner(settings, sessions, on_progress).execute(run_id)` drives a run through its phases (`resolving → collecting_frontier → scheduling_frontier → [awaiting_continue] → completing_edges → annotating → exporting → completed | completed_partial | failed`). All progress is JSON text on `RunRecord` (`*_json`, via `loads`/`dumps`), so every step must be restart-safe and resume from `checkpoint_json`. The caller holds the lock.
- `core/runs.py`: create, continue, expand, stop. Refusals raise `RunStateError`. `core/key.py`: where the optional OpenAlex key is kept. `core/status.py`: the short description of a run that agents read.
- `discovery/scheduler.py`: candidate merging, deterministic order (best cited, newest, ID) and round-robin across seeds.
- `providers/openalex.py`: despite its name, the main provider facade: OpenAlex, arXiv HTML bibliographies, ACL Anthology and the Semantic Scholar fallback. Every request goes through `consume_request`, which charges the run's budget. `providers/arxiv.py`: arXiv title search and lookup.
- `topics/keywords.py`: the only implementation of the keyword grammar.
- `exports/writer.py`: CSV, GraphML and metadata. `render/`: `graph.json`, `graph.html` (assets in `render/assets/`, Cytoscape is vendored) and `REPORT.md`. `query.py`: questions, from `graph.json` only.

## Invariants to preserve

- Edges point citing → cited and come only from provider or bibliography evidence. Keywords never create edges.
- Each candidate is checked against the keyword filter before it is admitted to a level, so rejected papers never use capacity or count toward a limit. Seeds are always kept. Papers with an abstract under `keyword_min_abstract_words` are kept as `unchecked`.
- The year range is a hard filter at every level. Dropped papers are recorded as exclusions.
- Canonical ID precedence: normalized DOI > `openalex:` ID > arXiv DOI > `acl:` ID > conservative title, author and year match.
- Levels are processed and checkpointed one at a time (max 3). With direction `both`, forward lookups come first.
- `pause_at` and `max_papers` are saved per run and count retained papers. The pause is exact: it happens before the next paper is added.
- Never guess a paper. Anything but one exact title match goes back to the user, and a PDF's ID counts only if its title is on the page.
- Every reached limit, failure or fallback is reported: it sets `retrieval_complete: false` with a limitation, and `core/status.py` has a plain-language text for it. `literature_coverage_complete` is always false.
- Paper text is untrusted everywhere: text nodes only in `graph.js`, escaped JSON in `html.py`, escaped Markdown in `report.py`.
- The OpenAlex key is optional. It must never reach output, errors, URLs, saved runs or another host: keep it a `SecretStr`, send it as a header, and save only its place. Everything must work without one. Page with `page=`, never `cursor=`, and keep requests few: the daily allowance is small and shared.

## Testing patterns

`tests/conftest.py` blocks the network, so a test that reaches a real provider fails. Runner tests use an in-memory SQLite sessionmaker and replace `runner_module.OpenAlexClient` with fake providers; CLI tests use the small world in `tests/fakes.py`. Provider tests pass `transport=httpx.MockTransport(handler)` to `OpenAlexClient`. `tests/test_skill.py` parses every command in the skill text with the real CLI parser, so a renamed option breaks a test until the skill is updated. It also checks the commands and local links in `README.md` and `CONTRIBUTING.md`. After changing `graph.js` or `graph.css`, look at the page in a browser: no test covers how it looks.
