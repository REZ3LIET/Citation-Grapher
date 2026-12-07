# Changelog

This file records changes as they are made. Each entry lists what changed, why,
the tests that were added or changed, and the result of that step's verification
gate. `DOCUMENTATION.md` describes the resulting behavior at a summary level.

## [Unreleased] — simplify_search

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
