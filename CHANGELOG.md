# Changelog

This file records changes as they are made. Each entry lists what changed, why,
the tests that were added or changed, and the result of that step's verification
gate. `DOCUMENTATION.md` describes the resulting behavior at a summary level.

## [Unreleased] — agent_skill

Goal of this branch: turn Citation Grapher from a web app that a person operates
into a skill that an agent operates. The user types `/citation-grapher <papers>`,
the agent asks for keywords, years, level and paper limit, runs the search with a
command-line tool, and answers questions from the saved graph. One self-contained
`graph.html` replaces the web UI. The web version is kept on `backup_v1_dec16`.

Every step has the same gate as before: the full suite and the step's new tests
must pass before the next step starts.

### Common papers on the graph page (2026-12-29)

**Why:** papers that several seeds share were only visible as a sort order. Finding
them by picking papers by hand often found nothing.

**Changed:** `graph.html` has a **Find common papers** button. It highlights and lists
the papers directly linked to at least two seeds, or, if there are none, what a seed
shares with its closest match. It follows the filters.

**Tests:** new `test_page_has_the_common_papers_button`. The behavior was checked in a
browser with small sample graphs: shared papers, separate seeds, one seed, nothing shared.

### Step 0 — Baseline (2026-12-16)

| Check | Result |
|---|---|
| `pytest` | 85 passed |
| `npm test` | 20 passed (6 files) |
| `npm run build` | passed |

### Step 1 — Run logic moved out of the API (2026-12-16)

**Why:** the command-line tool must create and control runs without a server.

**Changed**
- New `core/runs.py`: `create_run`, `continue_run`, `expand_run`, `stop_run` and
  `summarize`. Refused changes raise `RunStateError`.
- `api/routes.py` calls these functions and turns `RunStateError` into HTTP 409.

**Tests:** new `test_runs.py` (15 tests), covering every refused state change.

**Gate:** 100 backend tests passed, with the API tests unchanged.

### Step 2 — Web app removed, package reshaped (2026-12-16)

**Why:** an agent needs a package it can install and call from any folder, not a
server with a browser UI.

**Removed** (all still on `backup_v1_dec16`)
- `frontend/`, the FastAPI server (`main.py`, `api/`), Dockerfiles,
  `docker-compose.yml`, `.env.example`, Alembic and its migrations.
- Topic search, CSV import and filtered subset ZIPs, which only the web UI used.
- Untracked leftovers (`frontend/node_modules`, `data/`) stay on disk and are
  ignored by git. They can be deleted.

**Changed**
- `backend/app` is now `src/citation_grapher`, and `backend/tests` is `tests`.
- New `core/store.py`: every run has its own folder and `state.db`. The database
  carries a format number, and an unknown format is refused.
- `DiscoveryRunner` receives its settings and database sessions. The global
  runner, thread pool and startup recovery are gone.
- A file lock on the run folder replaces the five-minute lease. The lock
  disappears when its process dies, so an interrupted run can resume at once.
- The pause and the maximum are saved per run (`pause_at`, default 500, 0 = never;
  `max_papers`, default 1,000). `continue_run` can set the next pause.
- The pause is now checked before a paper is added. A run that ends exactly at
  the limit no longer asks, and a run with more seeds than the limit still pauses.
- Settings no longer read a `.env` file, because the tool runs inside other
  projects.

**Fixed**
- A stop request from another process was only noticed at the end of a level. It
  is now read before every lookup.
- A run cut short by its paper maximum during collection was reported as
  `collection_budget_reached`. It is now `partial_limit_reached`.

**Tests:** `test_api.py`, the subset export test and the CSV re-import check were
removed with their features. New `test_store.py`, plus seven runner tests for limits
and stopping.

**Gate:** 103 tests passed.

### Step 3 — Command line for runs (2026-12-16)

**Added**
- `citation-grapher` command with `validate`, `run`, `status`, `stop`, `resume`,
  `continue` and `expand`. `--json` prints one object on stdout. Progress goes to
  stderr.
- Exit codes: 0 done, 1 failed or interrupted, 2 bad input, 3 waiting for an
  answer, 4 finished but incomplete.
- `core/workspace.py` names run folders by date and first seed and remembers the
  latest run. `core/status.py` describes a run in a short, stable form, including
  how many papers are waiting at a pause.

**Tests:** new `test_cli.py` (16 tests). Two of them kill a real process
(SIGKILL, SIGTERM) in the middle of a lookup and resume the run.

**Gate:** 119 tests passed. A clean Python 3.10 install ran from a folder outside
the repository against the live databases, with `--pause-at 20`: 142 checked, 62
matched, 9 unchecked, 71 rejected, and an exact pause at 20 papers.

**Found:** the old `build/` folder still held the web version's `app` package and
would have been installed again. It was deleted.

### Step 4 — Inputs (2026-12-16)

**Added**
- `citation-grapher resolve` accepts titles, IDs, URLs, CSV/TSV, JSON, TXT/MD,
  BibTeX, single PDFs and folders of PDFs, in any mix. Every entry is reported as
  found, unclear (with candidates) or not found (with the reason).
- `inputs/resolver.py`: one exact title match is accepted. Versions of the same
  paper (same title and a shared author) are merged. Everything else is returned
  for the user to choose.
- `inputs/pdfs.py`: an ID in a PDF counts only if that paper's title is printed on
  the first two pages, because the ID may belong to a cited paper. PDFs are read
  locally with `pypdf`.
- `inputs/lists.py`: list formats. `resolve --out` writes a seeds file for `run`,
  and `--append` adds the user's choices.
- `run` refuses to start while a seed is unclear.

**Changed:** the unused topic searches in the providers became title searches.

**Tests:** new `test_inputs.py` (35 tests). A new `conftest.py` makes any test that
uses the network fail, after one test was found reaching a real database.

**Gate:** 154 tests passed. Live check with a title, an ACL URL, a CSV and a real
PDF: three papers found, the title and the PDF merged into one paper, and
"Attention Is All You Need" returned three candidates.

**Found:** OpenAlex now gives keyless users a shared allowance of $0.10 per day per
network address: about 100 title searches ($0.001) or 1,000 citation lists ($0.0001).
Large runs can use it up. See `TODO.md`.

### Step 5 — Graph page, report and questions (2026-12-16)

**Added**
- `render/`: every finished run writes `graph.json`, `graph.html` and `REPORT.md`.
  The page is one file with Cytoscape 3.34.4 built in. It has layered and
  connection layouts, filters, dark mode, and a list of the same papers. A content
  policy blocks all network access.
- `query.py` with the commands `papers`, `show` and `path`, and `render` to rebuild
  the files.
- Incomplete results are explained in plain words, with the largest gap.

**Fixed: papers with more than 100 citations lost their OpenAlex results.** OpenAlex
now refuses `cursor` paging after the first page without a key (HTTP 401). The whole
lookup then failed, the first page was thrown away, and Semantic Scholar's 100
newest papers were used. The run blamed this on the paper having many citations.
- Citation lists are now read with numbered pages, which need no key.
- If a later page fails, the earlier pages are kept.
- A backup source used after a failure is reported as `provider_fallback`.

The same live search (arXiv 2310.10683, level 1) before and after:

| | Before | After |
|---|---:|---:|
| Papers checked | 142 | 332 |
| Papers kept | 72 | 170 |
| Citations | 100 | 1,678 |

**Tests:** new `test_render.py`, including hostile paper titles, plus tests for
paging and fallback.

**Gate:** 170 tests passed. Looked at in headless Chromium with the live graph and a
synthetic 1,000-paper graph, in light, dark and narrow views: no page errors, no
network requests, and ready in about one second. This led to four fixes: the legend
covered papers, headings wrapped, the connection layout overlapped, and it froze the
page without a notice.

### Step 6 — The skill (2026-12-16)

**Added**
- `skill/SKILL.md` and three reference files (keywords, inputs, troubleshooting).
  One text serves every agent.
- `install` and `uninstall` for Claude Code, Codex and generic `.agents` folders, for
  the user or one project. A skill that this tool did not install is never touched.

**Tests:** new `test_skill.py`. Every command and option in the skill text is checked
against the real command line.

**Gate:** 190 tests passed. The tool and the skill were installed, and Claude Code
lists the skill. The documented steps were followed live from an empty folder with a
title, a CSV and a PDF folder, at level 2: the run was killed and resumed, paused at
exactly 150 papers with 48 waiting, and was stopped with its results kept.

**Not checked:** typing `/citation-grapher` in a new session, which only a user can
do, and any agent other than Claude Code.

### Step 7 — Documentation (2026-12-16)

`README.md`, `DOCUMENTATION.md`, `CLAUDE.md` and `TODO.md` were rewritten for the
skill. The two-page UI plan moved to "human_skill (later)".

**Gate:** 190 tests passed on Python 3.11 and from a clean, non-editable install on
Python 3.10. No references to the web application are left outside the history files,
`TODO.md` and the pointers to its branch.

### Step 8 — Best-cited first, and an optional OpenAlex key (2026-12-16)

**Why:** user decisions after the first version. Runs that stop at a limit should
hold the best-known papers, and users who have a key should be asked where it is.

**Changed**
- Papers are added best-cited first, then newest first. It was least-cited first.
  This replaces the original ordering policy in `IMPLEMENTATION_PLAN.md`.
- OpenAlex citation lists are requested best-cited first. Only the first 300 are
  collected, so without this the best-cited papers could be missing.

**Added**
- `citation-grapher key` and `core/key.py`. The skill asks once whether the user has a
  key and where it is kept. Only the place is saved. The key is checked before it is
  saved and before each search.
- The key is sent as a header to OpenAlex only.

**Tests:** new `test_key.py`, which checks that the key never appears in output, URLs,
saved files or requests to other sites. Ordering and paging tests were updated.

**Gate:** 212 tests passed. Live: a fake key was rejected and not saved, and a run paused
at 20 papers held the best-cited ones (885 down to 107 citations). With the new order,
the sample search keeps 167 papers: fewer from 2026 (42, was 75) and more from 2025 and
2024 (124, was 94).

**Not checked:** a real OpenAlex key, because none was available.

### Step 9 — README for researchers (2026-12-16)

**Why:** the README was a plain technical page. It should show researchers what
the skill does, how to use it, and where it falls short. It is written for `main`,
so its install command works once this branch is merged.

**Changed**
- `README.md` rewritten around the skill: screenshots of a real graph (light and
  dark), quick start, the four questions, an example conversation, pros and cons.
- New `CONTRIBUTING.md`, linked from a Contributing section in the README.
- New `docs/images/` with the four screenshots.

**Tests:** `test_skill.py` now also checks every command, local link, image and
section link in both files.

**Gate:** 221 tests passed, also in a fresh clone set up as `CONTRIBUTING.md` says.
Installing from the GitHub address was tested on the `agent_skill` branch. The
README was rendered and checked in light, dark and narrow widths.

### Step 10 — Column names in lists (2026-12-16)

**Why:** a "Paper Link" column was ignored without a word, so each paper was found
by a title search, which costs about ten times more and is less certain.

**Changed**
- ID, link and title columns are recognized when the other words in their name are
  harmless: `Paper Link`, `Article URL`, `arXiv Link`, `DOI Link`. `Code Link` is not
  used, and neither are `Publication Title` and `Source title`, which are the journal
  in Zotero and Scopus exports.
- `resolve` reports `columns_not_used`. Links without `https://` work in lists.

**Tests:** 22 new in `test_inputs.py`. **Gate:** 243 passed.

### Step 11 — Counts that add up, and a fix for reversed citations (2026-12-16)

**Why:** papers found again were counted as new matches, so the counts did not add up.

**Changed**
- Papers already in the graph are not checked or counted again. `found_again` counts
  them per level. Their citations are still saved, even when the maximum is reached.
- A seed that does not match the filter is no longer listed as rejected.
- `papers_waiting` counts only new papers. New `papers_not_added` covers papers that
  were found but left out by the maximum or by `stop`.
- `REPORT.md` shows what each level added.

**Fixed: citations in the wrong direction.** A paper found from several papers, as
citing one and cited by another, got a citation in both directions for each of them.
This affected runs with several seeds or more than one level. Each link now keeps its
own direction. The report of an older run warns when it may contain such citations;
the search has to be run again.

**Tests:** new `test_coverage.py`; the wrong direction is covered there and in
`test_scheduler.py`.

### Step 12 — Duplicates merged (2026-12-16)

**Why:** a preprint and its published version were two papers, which split their
citations and inflated the counts.

**Changed**
- New `discovery/versions.py`: the same title and a shared author make the same
  paper. Name order does not matter. Generic titles such as "Editorial" never merge,
  and different papers with the same title stay apart. `resolve` uses the same rule.
- Versions are merged during collection, before they count toward a limit, also with
  seeds and across levels. The first version keeps its ID; the others are saved with
  it, with their reference lists. The citation total is the highest one.
- All versions are looked up in one request. Tested live: 35 citing papers instead
  of 26.
- Pairs with nearly the same title and a shared author are listed in the report.
- `graph.json` has format 2. `citation-grapher render` rebuilds older ones.

**Tests:** 13 new, including an interruption after each lookup with the same result.

### Step 13 — How well the area was searched (2026-12-16)

**Why:** an empty area in a graph may be one that nobody looked at. The researcher
decides what is a gap; the tool shows how far an absence can be trusted.

**Changed**
- `REPORT.md` shows, for each starting paper, how many citing papers and references
  were collected out of those known, with failed lookups. `coverage.csv` has every
  paper that was followed.
- Rejected papers keep their title, authors, year, citations and links, and are
  listed once per run. New `rejected.csv`, `papers --rejected` and a report section,
  with the most links to the starting papers first.

**Tests:** 5 new. 6,000 rejected papers take 1.7 seconds in total.

### Step 14 — Rankings, and year and citations in every list (2026-12-16)

**Changed**
- New signals per paper: `seed_links`, `title_keywords` and `title_matches`. There is
  no combined score. New orders `seed-links` (default) and `keyword-match`, defined
  once in `ranking.py`.
- `papers.csv` starts with title, authors, year, `citations_total`,
  `citations_in_graph` and `seed_links`, in the default order, and ends with the
  abstract. It is written by the new `render/tables.py`. **Renamed or removed
  columns:** `provider_citation_count` is `citations_total`, `internal_in_count` is
  `citations_in_graph`, `internal_out_count` is `cites_in_graph`, `topics` is
  `keywords`; `relevance_scores` and `provenance` are gone.
- `graph.html` has a sort menu, and shows year and both citation counts in bold. The
  report uses tables with the same numbers. An unknown count is not shown as 0.

**Tests:** 3 new, and screenshots in light, dark and narrow widths.
**Gate:** 271 passed.

### Step 15 — Mark the papers you already have (2026-12-16)

**Changed**
- New `citation-grapher known LIST` and `run --known LIST` compare a graph with the
  user's own lists, by ID of any version and then by exact title. No requests.
- New `papers --new`, a "Hide papers I have" switch in `graph.html`, the column
  `you_have_it`, and a report section with entries that were not found or not clear.
- The list is saved in the run folder, so it still applies after `expand`.

### Step 16 — Category grid (2026-12-16)

**Changed**
- New `citation-grapher grid --row NAME=FILTER --column NAME=FILTER` counts papers per
  pair of categories. It also shows rejected papers whose titles fit, papers in no
  cell, and whether the seeds were fully searched. Empty cells say "none found".

**Fixed, found in live runs**
- A run failed when a paper cited two versions of the same paper.
- `graph.html` did not load because of an error in its script.

**Tests:** 16 new in steps 15 and 16. **Gate:** 287 passed.

**Live runs:** the sample search kept 166 papers (331 checked). A search with two
seeds from a CSV kept 281 papers and merged 5 versions; all 3,438 citations agree with
the reference list of the citing paper.

### Step 17 — Skill and documentation (2026-12-16)

**Changed**
- `SKILL.md`: the agent never states that something is a gap. It reports how well each
  seed was searched, looks through rejected papers for missing keywords, and offers
  `known` and `grid`. It still asks four questions.
- `README.md`: what the tool does for finding gaps, the new features and limits, new
  numbers and pictures. `graph.html` shortens very long author lists.
- `README.md` also says what to do with older results: rebuild them with `render`, or
  run the search again if its citations may be in the wrong direction.
- The page, `status` and the report say "Least complete: 300 of 653 collected" instead
  of "Largest gap", so that missing data is not confused with a gap in the literature.
- `DOCUMENTATION.md`, `CLAUDE.md` and `TODO.md` follow the changes in steps 10 to 16.

**Tests:** every command in the skill and the README is checked with the real parser.
**Gate:** 296 passed, and 295 in a clean Python 3.10 install before the last README
edit. The README was checked in light, dark and narrow widths. An older run was
rebuilt from a copy.

### Step 18 — IDs looked up together, and lost answers fixed (2026-12-16)

**Why:** a list of 82 papers needed 82 lookups, twice.

**Changed**
- Lists and seeds with 5 or more IDs are looked up in batches of up to 100. 50 arXiv IDs
  now take 1 second instead of 6, with the same result.
- arXiv papers are requested together, with the 3 seconds between requests that arXiv
  asks for. A run did not keep to that before.
- List requests ask only for the fields that are used, which makes them a third smaller.

**Fixed:** OpenAlex returns many arXiv papers under their published DOI. When a reference
list was read from arXiv, those answers were thrown away. In a live check, 35 of 38
references now have OpenAlex data instead of 25, with 11 requests instead of 21.

**Tests:** 8 new. Live, 12 IDs gave the same data in a batch and one by one.

### Step 19 — Answers reused for a day (2026-12-16)

**Changed**
- New `providers/cache.py` saves answers of OpenAlex and the arXiv API for 24 hours.
  New `--fresh` on `resolve` and `run`, and `citation-grapher cache [--clear]`.
- Semantic Scholar's answers are not saved, because its terms do not say whether that is
  allowed.

**Tests:** 12 new in `test_cache.py`, for example a damaged file, two searches at once,
and a check that the API key never reaches the file.

### Step 20 — OpenAlex and Semantic Scholar combined for starting papers (2026-12-16)

**Why:** neither database is complete. OpenAlex lists were cut off after the 300
best-cited papers, so new papers were left out.

**Changed**
- Both databases are asked who cites a starting paper, with at most 600 papers in all.
  New `discovery/combine.py`. Deeper levels work as before.
- Semantic Scholar is read with 1,000 papers per request instead of 100.
- `REPORT.md` shows where the two databases differ, and which data was used.
  `coverage.csv` has five new columns, and `graph.json` (now format 3) names the
  databases for every citation. Older results need `citation-grapher render`.

**Tests:** 16 new, mostly in `test_combine.py`. **Gate:** 332 passed, also in a clean
Python 3.10 install before the last small fix.

**Live run** with the sample paper and the same settings as before:

| | Before | Now |
|---|---|---|
| Papers checked | 331 | 548 |
| Papers in the graph | 166 | 281 |
| Citations | 1,500 | 2,671 |
| Time | 12 s | 14 s |

- Of the 119 new papers, 117 are from 2025 and 2026.
- 4 earlier papers are now rejected: they had no abstract, and the abstract from
  Semantic Scholar does not match the keywords.
- 20 citations that only one database reports were checked in the papers, 10 from each
  database. All 20 are real.
- A second search with another filter took 5 seconds and one request.
- A search with 12 starting papers took 75 seconds and 65 requests. Of 4,919 citations,
  4,884 are in the reference list of the citing paper; the other 35 are those that only
  Semantic Scholar reports.

### Step 21 — Skill and documentation for steps 18 to 20 (2026-12-16)

`SKILL.md`, the references, `README.md` (numbers and pictures, too), `DOCUMENTATION.md`,
`CLAUDE.md` and `TODO.md` follow these changes. From `TODO.md`, matching keywords in the
full text was dropped.

### Step 22 — Papers added in a new order (2026-12-16)

**Why:** papers were added best-cited first, with starting papers taking turns. So a much-cited
paper with one link came before a paper linked to most starting papers.

**Changed**
- Within a level, cited papers are added first, then citing papers. In both groups: most links to the
  graph so far, most cited, newest. `in_order` replaces `schedule_balanced`.
- Links are also taken from saved reference lists, so a link to a starting paper counts before that
  paper was looked up. This needs no requests.
- Starting papers no longer take turns.
- On level 1, references are looked up before citing papers, so that the maximum cannot cut them off.
- At the maximum, the answers collected so far are used completely and the best papers are chosen from
  them. Before, the rest of the last answer was dropped. No further lookups are made, as before, and
  `status` and the report now say how many papers were not completely looked up.
- A run that is already paused keeps its order.

**Tests:** 10 new. **Gate:** 342 passed.

### Step 23 — Whether a search levels off (2026-12-16)

- New `levelling.py`: the share of links that lead to a paper found in no other way. The report says
  "still finding many new papers", "slowing down" or "levelling off", with the numbers, or gives the
  reason why there is no statement.
- `graph.json` has the same result under `levelling`.

**Tests:** 13 new. **Gate:** passed. The saved run with 12 starting papers: 27.5 of 49.6 papers per starting
paper (55%) were found through no other one, so it is still finding many new papers.

### Step 24 — Weak links between categories (2026-12-16)

- `grid` compares the citations between two rows, or two columns, with how many are to be expected. New
  `links.py`. For weak pairs, it names the papers and citations that connect them.
- `graph.json` has `references_known` for every paper and is now format 4. Older results need
  `citation-grapher render`.

**Tests:** 11 new, one with an expectation calculated by hand. **Gate:** passed. On the saved run with 12
starting papers, 9 of 11 pairs are not weak. Attack and vision have 24 citations instead of 79, and vision and
recommender 7 instead of 16.

### Step 25 — PDFs for `known` (2026-12-16)

- `known` and `run --known` read PDFs and folders of PDFs, without requests.
- An ID that a PDF only cites is never taken for its own, and a title that is the beginning of a longer one
  is not accepted. Doubtful files are listed as not compared.

**Tests:** 14 new in `test_known_pdfs.py`. **Gate:** 380 passed. Of 12 real arXiv PDFs, the 11 that are in the
graph were recognized, and the other one was not. Without their arXiv stamp and file name, 10 of 11 were still
recognized; the code was then changed for the last one, which prints its title twice. 204 files took 13 seconds.

### Step 26 — Documentation and final check for steps 22 to 25 (2026-12-16)

`SKILL.md`, the references, `README.md`, `DOCUMENTATION.md`, `CLAUDE.md` and `TODO.md` follow these changes.

- 380 tests pass, also in a clean Python 3.10 install.
- The sample search, run again live, gives the same 281 papers and 2,671 citations, with 9 requests.
- A live search with two levels and a maximum of 30 papers stopped looking up at the maximum. The report
  says so, and that 13 found papers were left out.
- The graph page was opened in light and dark.

### Step 27 — Seeds from outside the years (2026-12-17)

**Why:** a 2024 seed was not used in a search for papers of 2025 and 2026, although the papers that
cite it are exactly what such a search is for.

- The years limit only the papers found. Seeds are used whatever their year, and other versions of a
  seed are merged into it whatever their year.
- The skill suggests `--direction forward` when only papers newer than the seeds are wanted.
- A seed without a known year is still not used, and is reported.

**Tests:** 5 new in `test_coverage.py`. **Gate:** 385 passed. A live search from a 2024 seed for 2025 and
2026, forward only, now keeps 282 papers besides the seed (130 of 2025, 152 of 2026). Before, it failed.

### Step 28 — Missing abstracts are looked up, and unchecked papers get their own list (2026-12-17)

**Why:** an agent reported that 589 of the 731 papers in a saved search could not be checked, because the
databases had no abstract. arXiv, Semantic Scholar and Crossref have one for 242 of them, and none of the
242 matches the filter. So nearly all of these papers were noise, and their citations were followed, too.

- When the lookups of a level are done, missing abstracts are asked for together: arXiv, then Semantic
  Scholar. This is a step of its own, so an interrupted run goes on there.
- A paper that still has none is kept only if its title alone matches. The others are in `unchecked.csv` and
  `papers --unchecked`: not in the graph, not counted, not followed. `run --include-unchecked` keeps them.
- The report, `status` and the graph page name the matching papers first, apart from the seeds.
- Older runs keep their papers. `render` gives them the new first line.

**Tests:** new `test_unchecked.py`. **Gate:** 404 passed.

### Step 29 — Filters tested before the search (2026-12-17)

- `validate FILTER --papers LIST`: which known papers pass, which fail, and what each keyword group stops.
- `resolve --out` saves abstracts, so testing on seeds needs no requests. At most 50 titles of other lists
  are looked up by default (`--look-up`).
- `run` reports how many seeds pass the filter.

**Tests:** new `test_filter_test.py`. **Gate:** 414 passed. In the saved search, 6 of 9 seeds pass.

### Step 30 — Why papers were left out (2026-12-17)

- The missing keyword groups and the abstract of each rejected paper are saved. Papers that lack only one
  group come first. `papers --rejected --abstracts` and `show` use them.
- The report suggests words per group, from at least 10 papers that lack only that group. The filter is never
  changed automatically.

**Tests:** new `test_rejected.py`.

### Step 31 — More links accepted (2026-12-17)

- ACL Anthology links work without the last `/` and as `.pdf`. A report blamed a wrong DOI, but the tool
  builds none: these forms were not read at all.
- Other paper pages are read for the DOI and title that they state. Sites that block programs are named as
  such. Only public addresses are opened, and the OpenAlex key is never sent there.

**Tests:** new `test_pages.py`. **Gate for steps 30 and 31:** 446 passed. Live: NeurIPS, ICLR, Nature and
both ACL forms found; IEEE and OpenReview reported as blocking; a local address refused.

### Step 32 — Order, warnings and shorter output (2026-12-17)

- Unchecked papers come last, and keywords in the title break ties between papers linked to equally many seeds.
- A seed without any known citing paper gets a warning at the top of the report and in `status`.
- `status --all` and "no run found" name the folder that was searched.
- `known` and `run --known` print counts only. Papers of the list that are not in the graph are in
  `not_in_graph.csv`.

**Tests:** new `test_warnings.py`. **Gate:** 450 passed, and one test of the old order was corrected.

### Step 33 — Preprints marked (2026-12-17)

- Papers are `published`, `preprint` or `unknown`. Semantic Scholar is asked once for later venues of the kept
  preprints.
- `papers --no-preprints`, a checkbox on the graph page, and two columns in `papers.csv`.
- `graph.json` has format 5 for steps 28 to 33. Older results need `citation-grapher render` once.

**Tests:** new `test_publication.py`. **Gate:** 467 passed.

### Step 34 — Documentation and final check for steps 28 to 33 (2026-12-17)

The search from the report was repeated live, with the same settings:

| | Before | After |
|---|---:|---:|
| Matching papers, besides 9 seeds | 133 | 123 |
| Unchecked papers | 589, in the graph | 128, separate list |
| Lookups | 370 | 201 |
| `graph.json` | 4.9 MB | 2.6 MB |

- The 10 papers lost are all on level 2 and were reachable only through unchecked papers.
  `--include-unchecked` is the way to follow those. No new paper was found.
- 81 of the kept papers are published, 48 are preprints and 3 are unknown (seeds included). 10 arXiv papers got a
  later venue; a check by hand had found 8.
- One keyword group alone kept out 998, 124 and 13 papers.
- The filter test, preprints, left-out papers and new limits are in the skill, its references, `README.md`,
  `DOCUMENTATION.md` and `CLAUDE.md`. Two finished items left `TODO.md`.

**Final check:** 470 tests pass, also in a clean Python 3.10 install. Two saved searches, rendered again, have
the same papers and citations (854 and 3,993; 731 and 1,247). The graph page was opened in light and dark: the
checkbox and every sort order work, without script errors or network requests.

### Step 35 — Publication status and duplicates corrected (2026-12-17)

**Why:** a second agent report, from a search on self-correction. One paper was listed twice, one study had two
titles, and ICML papers were marked as preprints.

- A named venue now counts more than an arXiv DOI. Step 33 had this the wrong way round, so 12 ICML papers were
  called preprints. DOIs and sites of proceedings publishers count as published, too. Papers without a named
  venue are looked up at Semantic Scholar, not only preprints.
- Authors match with initials, accents and hyphens ("A. M. Brilliant", "Andrew Michael Brilliant"). Versions of
  one preprint with a DOI each (`.v3`, `/v1`) are one paper, even if the title changed.
- The report lists the same titles that were not merged, and pairs with a shared author and very similar abstracts
  ("may be the same study under two titles").
- `graph.json` has format 6 for steps 35 to 39.

**Tests:** new `test_same_paper.py`. **Gate:** 494 passed. In the saved search, `render` alone corrects 13 preprints
and 7 unknown papers, and lists exactly the two reported pairs.

### Step 36 — Long citation lists asked for matching papers (2026-12-17)

**Why:** for *Self-Refine*, the search read the 600 best of 6,389 citing papers and rejected most of them. OpenAlex
can list only the citing papers that fit the keywords: 829.

- Up to about 1,300 citing papers, the rest of the list is read. Ten ordinary pages cost as much as one page with
  keywords, and nothing is left out.
- Above that, OpenAlex is asked for the papers that match: up to 1,000 for a seed and 300 for other papers. The
  question may be too wide, never too narrow (no `NOT`, plurals added), and every paper is still checked here.
- From Semantic Scholar's list, matching papers come first.
- The report gives both numbers. A list whose matching papers were all collected is no longer "cut off", and
  levelling off uses the matching part.
- A filter that OpenAlex refuses, an allowance that runs out, and a failed page keep what was found, and are reported.

**Tests:** new `test_long_lists.py`. **Gate:** 516 passed.

### Step 37 — Costs estimated before a search (2026-12-17)

- `run --estimate` asks the first questions of the search and starts nothing. Their answers are reused if the search
  follows. It names the long lists and how many of their papers match.
- `expand --estimate` gives an upper limit for the next level. Before level 1 is done, deeper levels cannot be estimated.

**Tests:** new `test_estimate.py`: the estimate is within 20% of real use for lists of 0 to 6,000 papers.
**Gate:** 526 passed.

### Step 38 — Filters (2026-12-17)

- "reasoning model" can be suggested: "model" counts as part of a name. `validate` and the report offer usual other
  names for language models, with the number of left-out papers that each would bring back. They are never added.
- `papers --filter`, `--title-only` and `--save` narrow a finished search and write a CSV file, without requests.
- Unchecked papers are sorted by the keyword groups and typical words in their titles.

**Tests:** new `test_narrow.py`. On a saved search with 388 matches, the filter `reasoning, math*` leaves 250, or 103 by
title only.

### Step 39 — Start from a topic (2026-12-17)

- New command `suggest`: about 15 starting papers for a filter (best cited, recent, reviews). The user chooses.

**Tests:** new `test_topic.py`. Live: 3 searches ($0.003) gave 15 papers for "self-correction, 2025 to 2026".

### Step 40 — Skill and documentation for steps 35 to 39 (2026-12-17)

- Skill, its references, README (with new pictures), `DOCUMENTATION.md`, `CLAUDE.md` and `TODO.md` updated.
- The graph page described its default order wrongly for one seed ("most cited here"). Keywords in the title come first.
- The grid no longer counts a seed as "not fully searched" if all papers that match the keywords were collected.

**Gate:** 548 passed.
**Still open:** a full live search with the new version (done in Step 41).

### Step 41 — Live check of steps 35 to 40 (2026-12-18)

- The self-correction search (21 seeds, 2025 to 2026) found 979 matching papers instead of 388, and no paper of the
  earlier search is missing. All papers that match the keywords were collected for *Self-Refine* (884 of 6,520 in
  all) and *LLMs Cannot Self-Correct* (297 of 1,647). It reached the maximum of 1,000 papers.
- The estimate said $0.018; the search cost $0.012, because answers from the day before were reused.
- Fix: a maximum reached only after missing abstracts were found was not named in `incomplete_because`. It now is,
  with the number of papers that fit but were not added.
- The README example was searched again (360 papers instead of 281, all 686 citing papers collected), with new
  numbers and pictures.

**Tests:** a new test in `test_unchecked.py`. **Gate:** 549 passed.

## simplify_search

Goal of this branch:
- Remove the GROBID PDF-upload feature.
- Replace semantic topic relevance with a Boolean keyword filter on title and
  abstract. The filter runs while papers are being collected, so only matching
  papers are kept, expanded, and counted toward the 500 pause and the 1,000
  limit.

Every step has a gate. The full backend tests, frontend tests, and production
build must pass, and so must the step's new tests, before the next step starts.

### Step 0 — Baseline (2026-12-07)

The branch is unchanged except for an earlier `.gitignore` edit.

| Check | Result |
|---|---|
| `pytest` | 43 passed |
| `npm test` | 16 passed (6 files) |
| `npm run build` | passed |

Environment notes:
- `sentence-transformers` is installed in `.venv`.
- Docker is not available in this dev container, so Compose files are checked
  by parsing them, not with `docker compose config`.

### Step 1 — Remove GROBID and PDF seed upload (2026-12-07)

**Why:** PDF upload was the only feature that used GROBID, and discovery never
called it. Removing it drops a roughly 4 GB Java service from deployment.

**Changed**
- Removed `backend/app/providers/grobid.py`, which held `identify_pdf` and the
  unused `extract_pdf_references`.
- `backend/app/api/routes.py`: removed `POST /api/seed-pdfs/identify` and its
  import.
- `backend/app/core/config.py`: removed `grobid_base_url`.
- `frontend/src/features/configuration/StudyConfiguration.tsx`: removed the
  "Or add a paper PDF" field, `addPdf`, and `pdfStatus`.
- `frontend/src/api/client.ts`: removed `identifyPdf`.
- `frontend/src/styles.css`: removed the `.pdf-seed` rules.
- `docker-compose.yml`: removed the `grobid` service, the `pdf` profile, and the
  backend's `CITATION_GRAPHER_GROBID_BASE_URL`.
- `.env.example`: removed `CITATION_GRAPHER_GROBID_BASE_URL`.
- `python-multipart` stays because CSV import uploads files.

**Tests**
- New: `test_api.py::test_pdf_seed_identification_route_is_removed` checks that
  the route returns 404.
- Changed: the first test in `StudyConfiguration.test.tsx` now asserts that the
  page has no PDF or GROBID field. It used to assert that the field was present.

**Docs**
- `DOCUMENTATION.md`:
  - Removed §3.4 (PDF seed) and §4.5 (GROBID), and renumbered §4.6 to §4.5.
  - Added a "PDF upload is not supported" note in §3.1.
  - Updated the tech table, the API table (§15), the config table (§16), Docker
    (§18), deployment (§20), and limitations (§22).
- `README.md` and `CLAUDE.md`: removed the GROBID, PDF, and `pdf` profile
  mentions. This was moved up from step 6 so that no document describes a
  removed feature.
- `TODO.md`: ticked the GROBID item.

**Gate:** passed.
- `pytest`: 44 passed (the 43 baseline tests plus 1 new).
- `npm test`: 16 passed.
- `npm run build`: passed.
- Compose YAML parses, and its services are `backend` and `frontend`.

### Step 2 — Keyword expression engine (2026-12-07)

**Why:** Relevance will be decided by a Boolean keyword expression on title and
abstract. This step adds the parser and matcher on their own. Nothing calls
them yet, so app behavior is unchanged.

**Changed**
- New `backend/app/topics/keywords.py`:
  - `parse_expression(text)` returns a `KeywordExpression`, or raises
    `KeywordExpressionError` with a message and a 0-based `position`.
  - `KeywordExpression` has three members:
    - `.terms`: the terms, in order, without duplicates.
    - `.explain()`: a plain-English description of the expression.
    - `.match(title, abstract, min_abstract_words=20)`: returns a
      `KeywordMatch` with a status (`matched`, `rejected`, or `unchecked`),
      the matched terms, and the fields where each term was found.
  - Grammar:
    - `,` and `OR` both mean OR.
    - `A NOT B` means A AND NOT B, and a leading `NOT` is allowed.
    - Precedence is NOT, then AND, then OR.
    - Phrases can be quoted, and unquoted multi-word terms are allowed.
  - Operators must be UPPERCASE. Lowercase `and`, `or`, and `not` are ordinary
    words, so `question and answering` stays a single term.
  - Matching:
    - Matching is case-insensitive and on whole words.
    - Punctuation, hyphens, and underscores count as spaces.
    - The last word may carry a plural `s` or `es`.
    - A trailing `*` marks a prefix wildcard.
  - If the abstract has fewer than `min_abstract_words` words, the status is
    `unchecked`. The terms found in the title are still reported.

**Tests**
- New `backend/tests/test_keywords.py` with 35 cases:
  - the user's example expression against 6 abstracts;
  - precedence, comma and `OR` equivalence, leading and binary `NOT`;
  - lowercase operators treated as words, unquoted phrases;
  - case, word boundaries, plurals, punctuation and hyphen equivalence,
    wildcards;
  - the fields where each term was found, and the `unchecked` status;
  - flattening of nested groups;
  - 13 error cases, each with its message and position.

**Docs:** none. The engine is not user-visible yet.

**Gate:** passed.
- `pytest`: 79 passed (44 from before plus 35 new).
- `npm test`: 16 passed.
- `npm run build`: passed.

### Step 3 — Keyword expression validation endpoint (2026-12-07)

**Why:** The config page will validate the expression as the user types. The
backend parser is the only implementation of the grammar, so the frontend
calls it through an endpoint rather than keeping a TypeScript copy.

**Changed**
- `backend/app/schemas.py`: added `KeywordValidateRequest` (expression of at
  most 2,000 characters) and `KeywordValidateResponse` (`valid`, `error`,
  `position`, `terms`, `explanation`).
- `backend/app/api/routes.py`: added `POST /api/keyword-expression/validate`.
  - A parse error still returns 200, with `valid: false`, the message, and the
    position.
  - An expression longer than 2,000 characters returns 422.
- `frontend/src/api/client.ts`: added `api.validateKeywords(expression)`.
- `frontend/src/types/index.ts`: added the `KeywordValidation` type.
- The UI does not use the endpoint yet. That happens in step 4.

**Tests**
- New: `test_api.py::test_keyword_expression_validation_endpoint` checks a
  valid expression (terms and explanation), an invalid one (message and
  position 9), and the 2,001-character limit (422).

**Docs:** added the endpoint to the API table in `DOCUMENTATION.md` §15.

**Gate:** passed.
- `pytest`: 80 passed.
- `npm test`: 16 passed.
- `npm run build`: passed.
- Manual: started the backend on port 8011 with a scratch database and called
  the endpoint with `curl`.
  - The user's example expression came back valid, with its explanation.
  - `(a, b AND` returned "Expected a keyword or '(' at the end" at position 9.
  - The removed PDF route returned 404.

### Step 4 — Discovery filtered by keywords (backend and config page together) (2026-12-07)

**Why:**
- Before this step, every year-valid candidate took a place in the level's
  capacity, and with the default settings every candidate was stored. The
  500-paper pause therefore filled with off-topic papers.
- Relevance came from Sentence-Transformers cosine scores against "guiding
  topics", and filtering was opt-in and ran only after a whole level had been
  collected.
- Now each candidate is checked against the user's keyword expression when it
  is found, before it is admitted. Papers that do not match never use capacity
  and never count toward the limits.

**Changed (backend)**
- `schemas.py` `RunCreate`: replaced `topics`, `topic_filter`, and
  `topic_filter_threshold` with `keyword_expression`.
  - It is required and at most 2,000 characters.
  - It is parsed during validation, so an invalid expression returns 422 with
    the error position.
  - It is stored with whitespace normalized.
- `core/runner.py` `_collect_frontier`: after the year filter, each new
  candidate is matched on title and abstract.
  - `rejected`: recorded as a `keyword_mismatch` exclusion with its level and
    counted in `counters.keyword_excluded` and the per-seed
    `excluded_by_keyword`. The paper is not stored, linked, or expanded.
  - `matched` and `unchecked`: continue as before.
  - Papers already admitted at this level, or already rejected at this level,
    are not checked again. Rejected IDs are saved in the checkpoint
    (`keyword_rejected`), so a paper cited by several parents is excluded only
    once, even across a restart.
  - Per-level counts (`checked`, `matched`, `rejected`, `unchecked`) are kept
    in `coverage.keyword_filter.levels`. They are committed together with the
    operation's checkpoint, so a restart does not count anything twice.
- `core/runner.py`: removed `_prune_by_topic` and `_topic_annotator`.
- `core/runner.py` `_annotate` now tags papers instead of scoring them with
  embeddings:
  - `topics` holds the matched terms.
  - `relevance_scores` holds every term with 1.0 or 0.0.
  - `classification_status` is `seed`, `matched`, or `unchecked`. It is
    `unfiltered` for older runs that have no expression.
  - `coverage.keyword_filter` also records the expression, its explanation,
    the terms, the policy, and `retained_by_status`.
- `core/config.py`: removed `topic_threshold` and `embedding_model`, and added
  `keyword_min_abstract_words` (default 20).
- `api/routes.py`: removed the defaulting of the threshold.
- Removed `topics/annotator.py`. `topics/__init__.py` now exports the keyword
  API.
- `pyproject.toml`: removed the `embeddings` extra, which pulled in
  sentence-transformers and PyTorch.
- `backend/Dockerfile`: now installs `.` without extras.
- `.env.example`: removed `TOPIC_THRESHOLD` and `EMBEDDING_MODEL`, and added
  `KEYWORD_MIN_ABSTRACT_WORDS`.

**Changed (frontend)**
- `StudyConfiguration.tsx`:
  - The "Guiding topics" box, the filter checkbox, and the relevance slider
    are replaced by a required **Keyword filter** field with a syntax hint.
  - The field is checked against the backend 300 ms after typing stops. A
    valid expression shows the plain-English explanation and the terms. An
    invalid one shows the error and its character position.
  - The start buttons stay disabled until the expression is valid.
  - Runs are created with `keyword_expression`.
  - Rewrote "How to use it" step 2.
- `styles.css`: added styles for the keyword hint, explanation, and term chips.

**Tests**
- Replaced:
  - `test_schemas_and_topics.py`: the annotator test and the threshold test
    became keyword validation cases, and a test checks that the error message
    names the position.
  - `test_runner.py`: the two topic-filter tests and their fake annotator were
    replaced.
  - `test_api.py`: the threshold-defaulting test was replaced.
- New in `test_runner.py`:
  - Mismatches are dropped, while seeds and unchecked papers are kept. Covers
    statuses, edges, exclusions, counters, coverage, seed diagnostics, and
    tags.
  - Six off-topic papers that arrive first do not use the level capacity or
    the 4-paper pause.
  - A paired baseline: the same input without a filter pauses at the limit.
  - A legacy config runs unfiltered.
  - A crash in the middle of collection, followed by a restart, does not
    duplicate exclusions for a paper cited by both seeds.
- New in `test_api.py`: creating a run stores the normalized expression, and
  an invalid expression returns 422.
- Frontend:
  - Topic search followed by a valid filter enables the start button.
  - The run request contains `keyword_expression` and no `topics` fields.
  - An invalid filter shows its position and blocks submission.

**Docs**
- `DOCUMENTATION.md`:
  - §10 is rewritten as "Keyword filtering", covering syntax, matching rules,
    and the matched, rejected, and unchecked table.
  - Also updated §1, the tech table, the architecture sketch, §3.1, the §6
    flow, §7 (what counts toward the limits), §9 (the coverage block), the
    §16 config table, §17 setup, §20 (no PyTorch), and §22.
  - Fixed a sentence in §20 that a step 1 edit had broken.
- `README.md`: updated the features list, the mermaid nodes, and the install
  command.
- `CLAUDE.md`: updated the install command, the `topics/keywords.py` entry, the
  routes, and the invariants. These were pulled forward from step 6 so that no
  document describes the removed topic or embedding behavior.

**Gate:** passed.
- `pytest`: 84 passed. It now runs in about 1 s instead of about 9 s, because
  no embedding model is loaded.
- `npm test`: 17 passed.
- `npm run build`: passed.
- Clean install: in a fresh venv, `pip install -e '.[dev]'` succeeded,
  sentence-transformers was not installed, `app.main` imported, and `pytest`
  passed (84).
- Live run against the real providers: seed `arXiv:2310.10683` ("Large
  Language Model Unlearning"), the user's example expression, level 1, both
  directions.
  - Checked 131 candidates: 55 matched, 63 rejected (`keyword_mismatch`), and
    13 unchecked.
  - Retained 69 papers: the seed, 55 matched, and 13 unchecked.
  - The seed is tagged `unlearning`, `llm`, and `large language model`.
  - The outcome was `completed_partial` because the 600-candidates
    per-direction cap was reached. That cap existed before this change.

**Notes and follow-ups**
- Unchecked papers can be clearly off-topic. For example, an environmental
  modelling paper with no abstract was kept, as the "keep unchecked" policy
  requires. Step 5 adds an explorer toggle to hide them.
- `DOCUMENTATION.md` §12 still describes "embedding topics" for the explorer
  filter. Step 5 updates it.

### Step 5 — Explorer, paper list, and progress page for keyword results (2026-12-07)

**Why:** After step 4, `relevance_scores` hold 1 or 0 for each keyword, not
cosine scores. The explorer still showed percentages, a minimum-relevance
slider, and wording about "topic relevance", and the progress page had no
count of keyword exclusions.

**Changed**
- `features/explorer/Explorer.tsx`:
  - Removed the minimum-relevance slider. Typed and chip keyword logic is now
    evaluated against a threshold of 0.
  - Added a **Hide unchecked (n)** toggle. It appears only when the run has
    unchecked papers, it is cleared by Reset graph, and its state is recorded
    as `hide_unchecked` in subset-export filters instead of
    `minimum_relevance`.
  - The detail panel's "Topic relevance" score bars are replaced by **Matched
    keywords**: a note on the paper's status (matched, unchecked, seed, or
    unfiltered), matched terms highlighted, and missing terms struck through.
  - Labels now say "Keyword logic", "Keywords", "Run keywords", and "Keyword
    match".
- `features/explorer/DiscoveredPapers.tsx`:
  - Shows the matched keyword tags without percentages.
  - Shows an "unchecked" badge, or "No matched keywords".
  - Removed the `minRelevance` prop.
- `features/discovery/DiscoveryProgress.tsx`: added an **Excluded by
  keywords** metric (`counters.keyword_excluded`) for runs that have a keyword
  expression.
- `features/configuration/StudyConfiguration.tsx`: updated the "Explore and
  export" step text.
- `styles.css`:
  - The metric grid uses `auto-fit`, so five cards fit.
  - Added styles for the badge, the toggle, and the keyword hit and miss terms.
- `exports/writer.py`: unchanged. The CSV column names stay the same, and the
  keyword fields fill the existing `topics`, `relevance_scores`, and
  `classification_status` columns.

**Tests**
- Changed: the `DiscoveredPapers` test now checks for matched-keyword tags
  with no percentages. It used to check for "82%" and "61%".
- New:
  - `DiscoveredPapers`: the unchecked badge.
  - `Explorer`: the Hide unchecked toggle filters both the list and the graph,
    Reset clears it, the detail panel shows "Matched keywords" and the seed
    note, and the relevance slider is gone.
  - `DiscoveryProgress`: the "Excluded by keywords" metric appears only for
    keyword-filtered runs.
  - `test_runner.py::test_keyword_run_exports_and_reimports_with_keyword_fields`:
    a keyword run is exported, then `run_metadata.json` and `papers.csv` are
    checked, then the files are imported through `/api/import`. The statuses
    and the 1/0 scores survive the round trip.

**Docs**
- `DOCUMENTATION.md`:
  - §10.2: the progress counter and the unchecked badge.
  - §11 and §11.2: the explorer lists and the Hide unchecked filter. The
    relevance filter was removed.
  - §12 and §12.1: renamed to keyword filtering in the explorer. They now
    state that this filter is separate from the run's filter, and the
    embedding fallback text was removed.
  - §13: what `topics`, `relevance_scores`, and `classification_status` mean
    for keyword runs, and the `keyword_filter` entry in `run_metadata.json`.

**Gate:** passed.
- `pytest`: 85 passed.
- `npm test`: 20 passed.
- `npm run build`: passed.

**Notes and follow-ups**
- Visual check not done. There is no browser in this environment, so the
  explorer was not checked by eye on the live step-4 run. Component tests
  cover the behavior, and the step-4 run's `/graph` data has the fields the
  UI reads. The user should open the explorer on a keyword run once.
- Existing issue, not introduced here: `test_api.py` and the new round-trip
  test write imported runs to the real `data/citation_grapher.db`, because
  `/api/import` uses the app database. A test-database fixture would isolate
  them.

### Step 6 — Final doc sweep and consistency check (2026-12-07)

**Changed**
- `IMPLEMENTATION_PLAN.md`: added a header note. It says the "guiding topics
  never prune" policy and GROBID are superseded by keyword filtering, points
  to this changelog, and names `DOCUMENTATION.md` as the description of current
  behavior. The plan's original text is kept as history.
- `TODO.md`:
  - Ticked the keyword-filter and plan-sync items.
  - Added deferred items for matching against the introduction or full text,
    with the arXiv HTML option and its request cost, and for re-checking
    unchecked papers when an abstract becomes available.
  - The relevance-ranking item now refers to keyword matches instead of
    semantic similarity.
- `frontend/src/features/explorer/topicFilters.ts`: corrected an outdated
  comment about embedding topics.
- `README.md` and `CLAUDE.md` were already updated in steps 1 and 4.

**Consistency check:** searched for
`grobid|sentence-transformers|topic_filter|TopicAnnotator|identifyPdf|embedding|guiding topic`
across the code, the docs, and the config files. The remaining hits are all
expected:
- history: this changelog, `TODO.md`, the superseded plan text, and two
  "removed/replaced" notes in `DOCUMENTATION.md`;
- negative assertions in tests.

**Gate:** passed.
- `pytest`: 85 passed.
- `npm test`: 20 passed.
- `npm run build`: passed.

### Branch summary

| | Baseline | Now |
|---|---|---|
| Backend tests | 43 | 85 |
| Frontend tests | 16 | 20 |
| Backend test time | ~9 s | ~1 s |
| Python extras | `dev`, `embeddings` (PyTorch) | `dev` |
| Compose services | backend, frontend, grobid | backend, frontend |

- Discovery keeps only papers that match the user's Boolean keyword filter on
  title and abstract. Seeds are always kept. Papers with no abstract are kept
  and labelled "unchecked".
- The filter is applied before a paper takes a place in the level or counts
  toward the paper limits, so the 500-paper pause no longer fills with
  off-topic papers.
- The filter is written and validated live on the config page.
- GROBID, PDF upload, and Sentence-Transformers are removed.
- Nothing is committed. The user commits.
