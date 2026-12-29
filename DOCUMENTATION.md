# Citation Grapher: Documentation

This document describes what Citation Grapher does. `CHANGELOG.md` lists how it
changed, and `README.md` shows how to install and use it.

## 1. Purpose and scope

Citation Grapher is a skill for AI agents. From one or more seed papers it builds
a graph of papers connected by citations, keeps only papers that match a keyword
filter, and answers questions from the saved result.

It has three parts:

```text
SKILL.md            what the agent does and asks
   │
citation-grapher    command line: resolve, run, query, render
   │
engine              providers, keyword filter, checkpointed discovery
   │
citation-grapher-out/<run>/    state, data files, report, graph page
```

There is no server and no shared database. The tool needs a connection to find
papers. Queries and the graph page work offline.

The skill text does not depend on one agent. `citation-grapher install` copies it
to the skills folder of Claude Code (default), Codex or a generic `.agents`
folder. Only Claude Code is tested.

## 2. Workflow

0. **Key**, once: ask whether the user has an OpenAlex key, and where it is kept.
1. **Resolve** the user's input into seed papers.
2. **Ask** for keywords, years, level and paper limit, and test the filter on known papers.
3. **Run** discovery until it ends or pauses.
4. **Report** the result and what is missing.
5. **Answer** questions from `graph.json`.

### 2.1 Input

`resolve` accepts titles, IDs, URLs, CSV, TSV, JSON, text, Markdown and BibTeX
lists, PDFs and folders of PDFs, in any mix. Every entry is reported as found,
ambiguous or unresolved. Repeated papers are merged.

- **IDs and URLs:** DOI, arXiv, OpenAlex and ACL Anthology (page or PDF).
- **Other web pages:** the DOI and title that the page states for search engines are
  looked up like any DOI or title. Only public addresses are read, with limits on size,
  time and redirects. If a site blocks programs, the tool says so and asks for the title
  or DOI; it does not try to get around it.
- **Titles:** one exact match (ignoring case and punctuation) is accepted.
  Versions of one paper, with the same title and a shared author, count as one,
  and the most-cited version is used. Anything else is returned as candidates. The
  tool never picks one.
- **Lists:** IDs are tried first, then the title. Columns that were not used are named.
- **Topics:** `suggest` takes a filter instead of papers and lists about 15: the best cited
  of any year, the best cited of recent years, and reviews. The user chooses among them.
- **PDFs:** read locally. An ID is looked for in the file name, the metadata and
  the first two pages, and accepted only if that paper's title is also on those
  pages. Otherwise a title from the metadata is used if it appears on the page. A
  scan can only be matched by its file name, which the user must confirm.

`run` does not start while a seed is unclear.

### 2.2 Commands and exit codes

| Command | Purpose |
|---|---|
| `resolve`, `validate` | Find papers; check and explain a keyword filter, and test it on known papers (`--papers`) |
| `suggest` | Suggest starting papers for a topic |
| `run`, `status`, `stop`, `resume`, `continue`, `expand` | Start and control a run |
| `papers`, `show`, `path` | Ask questions about a finished run |
| `known` | Mark the papers that the user already has |
| `grid` | Count papers per pair of the user's own categories, and find weak links between them |
| `render` | Rebuild the page, the report and `graph.json` |
| `key` | Show or set where the optional OpenAlex key is kept |
| `cache` | Show or remove the saved answers of the paper databases |
| `install`, `uninstall` | Add or remove the skill |

Every command accepts `--json`. Results go to stdout and progress to stderr.

| Code | Meaning |
|---|---|
| 0 | Done |
| 1 | Failed or interrupted |
| 2 | Bad input |
| 3 | Waiting for an answer: paused, or unclear papers |
| 4 | Finished but incomplete |

## 3. Paper databases

- **OpenAlex** is the main source for identifiers, titles, reference lists and
  citing papers. Without a key, it gives each network address a small shared
  allowance per day (in December 2026: $0.10, at $0.001 per title search and
  $0.0001 per citation page). Citation lists are read in numbered pages, because
  the other method (`cursor`) needs a key after the first page. They are read
  best-cited first, because long lists are cut off.
- **arXiv** supplies seeds and titles that OpenAlex does not have, and reference
  lists from arXiv HTML pages when OpenAlex has none.
- **ACL Anthology** pages supply metadata for ACL URLs.
- **Semantic Scholar** is the second source for papers that cite a seed (section 3.4),
  and the backup when OpenAlex fails or has none. It also supplies missing abstracts
  (section 6.3) and later venues of preprints (section 8.4). It lists up to 1,000 papers per
  request, newest first. Without a key, it often refuses the first try.

IDs are looked up in batches of up to 100. OpenAlex may keep an arXiv paper under its
published DOI, so answers are matched by the arXiv ID, too. Whatever a batch does not
find is looked up on its own.

### 3.1 OpenAlex key (optional)

A free key has about ten times the allowance and does not share it. The user names a
file or an environment variable that holds the key. The tool checks the key with one
request and then saves only its place, in `~/.config/citation-grapher/`. "No key" is
remembered too, so the question is asked once. `CITATION_GRAPHER_OPENALEX_API_KEY`
comes before the saved choice.

The key is sent in a header, to OpenAlex only. It never appears in a URL, output,
error message or saved run. If a saved key is missing or rejected, searches stop
with a message instead of going on without it.

### 3.2 Failures

Throttled requests are retried a limited number of times. If a later page of a
citation list fails, the earlier pages are kept. When a failed OpenAlex lookup is
replaced by the backup, the run reports it (`provider_fallback`).

### 3.3 Saved answers

Answers of OpenAlex and the arXiv API are saved in `~/.cache/citation-grapher/` and
reused for 24 hours, by all searches. They use no allowance and do not count toward
the request limit. `--fresh` on `resolve` and `run` asks again, `cache --clear` removes
them, and `CITATION_GRAPHER_CACHE_HOURS` changes the time (0 = off). The report says
how many answers were reused and from when the oldest one is.

Not saved: errors, the API key, arXiv papers' web pages, and Semantic Scholar's
answers, because its terms do not say whether that is allowed. If the file cannot be
used, the search goes on without it.

### 3.4 Two databases for the seeds

For each seed, both databases are asked who cites it. The lists are matched by ID, or by
title and a shared author. The OpenAlex record is kept, and a missing abstract is taken
from Semantic Scholar. Papers that only Semantic Scholar lists are looked up in OpenAlex
for their reference lists. If that list names the seed, both databases agree.

A seed gets the OpenAlex papers (section 3.5) and all papers that only Semantic Scholar
lists and that may match the keywords, up to 1,000. Others fill the list up to 600, for
review. Every citation keeps the databases that report it. The report shows where
they differ, but never calls a paper missing from a list that was cut off. If Semantic
Scholar does not answer, the OpenAlex papers stay and the report says so.

### 3.5 Long citation lists

| Papers that cite it, in the chosen years | What is read from OpenAlex |
|---|---|
| up to 300 | all |
| up to about 1,300 | all, in up to 10 more pages |
| more | the 300 best cited, and those that match the keywords: up to 1,000 for a seed, 300 for other papers |

Ten more pages cost as much as one page with keywords ($0.001), and they leave nothing
out. For longer lists, the filter is sent to OpenAlex, which compares it with titles and
abstracts. That question may be too wide, never too narrow: `NOT` is left out, plurals are
added, and a `*` after fewer than three letters is dropped with its word. Each paper is
still checked here. Papers whose abstract OpenAlex lacks cannot be found this way.

The report gives both numbers, for example "all 829 that match the keywords; 1,129 of at
least 6,389 in all". Only if matching papers are missing is the run `partial`. If OpenAlex
refuses the filter, the 300 best cited stay and the report says so.

### 3.6 Cost estimate

`run --estimate` asks the first questions of the search and starts nothing. The answers are
saved, so the search reuses them. It gives the lookups and their price, beside what is left
of the day's allowance. Papers of a deeper level are not known before the level above is
done, so only then does `expand --estimate` give a number for it. That is an upper limit,
because saved citation totals include all years.

## 4. Paper identity and citation integrity

Identity precedence is conservative:

1. normalized DOI;
2. OpenAlex work ID when no DOI is available;
3. canonical arXiv DOI derived from an arXiv ID;
4. authoritative ACL Anthology ID; or
5. exact normalized title with compatible author and year evidence.

Typical canonical IDs include:

```text
doi:10.48550/arxiv.2604.15847
openalex:W123456789
acl:2025.coling-main.524
semantic_scholar:<paper-id>
```

### Versions of one paper

Databases often list a preprint and its published version separately. Papers with the
same title and a shared author are merged while papers are collected, before they count
toward a limit. Initials, accents and hyphens in names make no difference ("A. M.
Brilliant" is "Andrew Michael Brilliant"). Some preprint servers give every version its own
DOI; these are merged, too, even if the title changed. The first version keeps its ID and the others are saved with it. All
versions are looked up together, and the highest citation total is shown. Generic
titles such as "Editorial" are never merged.

The report lists other pairs for the user to judge: the same title without a shared author,
nearly the same title with one, and very similar abstracts with one. The last may be one
study under two titles. Abstracts are compared by the words that are rare in the search.

### Citation direction

A citation edge always points from the citing paper to the cited paper:

```text
citing paper ──cites──> cited paper
```

Keywords never create an edge. An edge is stored only when a provider
or source bibliography supplies citation evidence.

### Source-attested unresolved references

Backward retrieval attempts each selected bibliography entry independently.
One failed lookup does not abort later entries. Resolution proceeds through:

1. explicit DOI/arXiv identifiers and OpenAlex batch lookup;
2. native arXiv metadata for OpenAlex-missing arXiv works;
3. authoritative ACL links;
4. punctuation-safe exact title search; and
5. conservative title, first-author, and year validation.

If an entry still cannot be canonically resolved but has enough source metadata
and a year, it can be retained as a provisional node such as:

```text
bibliography:arxiv:<source-id>:ref:<position>
```

Its provenance is `source_attested_unresolved`. This does not claim a canonical
identity; it records that the source paper explicitly contained the citation.
The raw bibliography text and reference position remain attached as evidence.

## 5. Discovery

Seeds are level 0. The papers they cite and the papers that cite them are level 1,
and so on up to level 3. Levels are completed and saved one at a time. A finished
run can be expanded by one or more levels.

For each paper found:

1. it is dropped if its year is missing or outside the range;
2. it is dropped if its title and abstract do not match the keywords;
3. if it has no usable abstract, it waits until the lookups of the level are done
   (section 6.3);
4. otherwise it is merged with earlier finds and waits to be added.

A paper that is already in the graph is not checked or counted again
(`found_again`), but its citations are saved. Therefore, papers kept = seeds +
matched, unless the maximum or `stop` left some out (`papers_not_added`). Reports name
the matched papers first, because seeds are no finds. Dropped papers are listed in
`rejected.csv`, unchecked ones in `unchecked.csv`.

- **Direction:** `both` (default), `forward` (papers that cite) or `backward`
  (papers that are cited). With `both`, the references of the seeds are looked up
  first. Deeper levels start with citing papers, because the many reference lists there
  could use up the request limit.
- **Order:** within a level, cited papers are added first, then citing papers. In both
  groups, papers with the most links to the graph so far come first (on level 1, links to
  seeds), then the most cited, then the newest. Links are also taken from saved reference
  lists, so they count before both papers were looked up. Seeds do not take turns: at a
  pause, a seed on a separate topic may have few papers yet.
- **Maximum:** it saves time, so no further lookups are made once enough papers are found.
  The best papers of all answers so far are added, and the report says how many seeds
  were not completely looked up.
- **Seeds** are always kept. The keywords and years apply only to the papers found, so a
  2024 seed can be used to find the papers of 2025 and 2026 that cite it. Only a seed that
  is not found, or has no known year, is not used. A run fails only if no seed can be used.
- **Last step:** citations between all kept papers are completed, and each paper is
  tagged with the keywords it mentions.

### 5.1 Limits

| Limit | Default | Change with |
|---|---:|---|
| Pause | 500 papers | `--pause-at` (0 = never) |
| Maximum | 1,000 papers | `--max-papers` (up to 10,000) |
| Pages per citation list | 3 (300 papers) | `CITATION_GRAPHER_MAX_PAGES_PER_QUERY` |
| Matching pages per long list | 10 for seeds, 3 for others | `CITATION_GRAPHER_MATCHING_PAGES_PER_SEED`, `CITATION_GRAPHER_MATCHING_PAGES_PER_PAPER` |
| Papers per citation list, matching ones not counted | 600 | `CITATION_GRAPHER_MAX_CANDIDATES_PER_PARENT_DIRECTION` |
| Requests per run | 1,500 | `CITATION_GRAPHER_MAX_PROVIDER_REQUESTS_PER_RUN` |

The pause and the maximum count **relevant papers kept**: keyword matches and seeds.
Rejected and unchecked papers never count (unchecked ones do with `--include-unchecked`). Both values are saved with the
run.

A run pauses when it holds exactly the pause number of papers and another one is
waiting. It then reports how many new papers are waiting. `continue` goes on to the maximum,
`continue --pause-at N` goes on to the next pause, and `stop` ends the run and
keeps the results.

### 5.2 Saving, stopping and resuming

Every lookup is saved as it finishes. If the process ends for any reason, the run is
reported as `interrupted`, and `resume` goes on from the last finished lookup. A
lock on the run folder stops two processes from working on one run; it disappears
when its process ends. `stop` works from another terminal and takes effect after
the current lookup.

### 5.3 States and outcomes

| State | Meaning |
|---|---|
| `running`, `interrupted` | Not finished, with or without an active process |
| `paused` | At the pause, waiting for the user |
| `completed` | Finished, with every lookup successful and complete |
| `partial` | Finished, but something is missing |
| `failed` | No result |

Outcomes give the reason, for example `partial_limit_reached` (maximum),
`provider_retrieval_incomplete`, `collection_budget_reached` (requests used up),
`user_stopped`, `no_citation_candidates` and `insufficient_resolved_seeds`.

## 6. Keyword filtering

A Boolean keyword filter decides which papers are relevant. The agent suggests
filters, `validate` explains them in plain English, and the user chooses.

### 6.1 Writing a filter

```text
(unlearning, attribution) AND ((llm, "large language model") NOT (vlm, mllm))
```

- A comma inside parentheses means "any of"; `OR` means the same.
- `AND` requires both sides; `A NOT B` means A and not B; a leading `NOT` is
  allowed.
- Precedence is `NOT`, then `AND`, then `OR`; parentheses group.
- Operators must be UPPERCASE. Lowercase `and`/`or`/`not` are ordinary words,
  so `question and answering` is one phrase.
- Multi-word terms work with or without quotes. A trailing `*` matches a word
  prefix (`unlearn*`).

`validate --papers` tests a filter on papers that should pass, such as the seeds or the
user's reading list. It names the papers that fail and the keyword groups they lack, and
counts how many papers each group stops, alone or together with others. Papers without an
abstract are reported as not tested. `resolve` saves abstracts in the seeds file, so
testing on seeds needs no requests. `run` reports how many seeds pass, too.

### 6.2 How papers are matched

A term matches case-insensitively as a whole word or phrase in the title or the
abstract. Hyphens, underscores, and other punctuation count as spaces, and the
last word may be plural (`llm` matches `LLMs`; `large language model` matches
`large-language models`). `llm` does not match inside a longer word.

Each paper found during discovery is checked before it is admitted:

| Result | When | What happens |
| --- | --- | --- |
| matched | The abstract is long enough and the filter is satisfied | Kept, expanded, and counted |
| rejected | The abstract is long enough and the filter is not satisfied | Not in the graph and not expanded; listed with the keyword groups it lacks in `rejected.csv` and by `papers --rejected` |
| unchecked | No usable abstract found, and the title alone does not match | Listed in `unchecked.csv` and by `papers --unchecked`; not in the graph, not counted, not followed |

Seeds are always kept, whether or not they match. After discovery, every
retained paper is tagged with the keyword terms it mentions; these tags drive
the filters on the graph page and in `papers`. The introduction and full text are
not checked.

### 6.3 Papers without an abstract

An abstract of fewer than 20 words does not count. When all citations of a level are
collected, missing abstracts are asked for together: arXiv first, then Semantic Scholar.
An abstract is used only if it comes with a similar title. Then the keywords decide. If
there is still no abstract, a paper is kept only if its title alone matches. All others
go to the separate list. If a database does not answer, the run is `partial`
(`abstracts_not_looked_up`).

`run --include-unchecked` keeps these papers in the graph, marked as unchecked, and
follows their citations. Runs of versions before December 17, 2026 did this always.

### 6.4 Why papers were left out

For each rejected paper, the missing keyword groups and the abstract are saved. Lists of
rejected papers start with those that lack only one group. From these, the report names
words per group that are much more common there than in the other rejected papers. These
are hints for a wider filter. For language models, usual other names ("reasoning model",
"LRM") are offered, too, with the number of papers that each would bring back. The tool
never changes the filter.

Unchecked papers are sorted by their titles: first by the keyword groups that the title
contains, then by the words that it shares with titles of matching papers.

### 6.5 A second filter

`papers --filter` narrows a finished search with another filter, without requests. It looks
at titles and abstracts, or at titles only with `--title-only`. `--save` writes the whole list
as a CSV file with the columns of `papers.csv`, and never overwrites a file.

## 7. Coverage

The researcher identifies the gaps in the literature. The tool shows the coverage
behind them, and never calls something a gap. An empty area may only be one that was
not searched, so a result is never presented as complete when it is not:

- A failed lookup, a reached limit or a citation list cut short makes the run
  `partial`. `status` and `REPORT.md` explain each reason in plain words, with the
  least complete lookup (for example "300 of 653 collected").
- `REPORT.md` shows, for each seed, how many of its known citing papers and references
  were collected, least covered first. `coverage.csv` covers all followed papers.
- Rejected papers are listed with the keyword groups they lack (section 6.4).
- A seed that no database lists as cited gets a warning at the top of the report.
- For each level, the report shows how many papers were new and how many were reached
  from several seeds, and says whether the search is levelling off (section 7.1).
- Papers without a usable abstract are listed and counted separately.
- Seeds that could not be used are listed with the reason.
- `literature_coverage_complete` is always false, because no database is complete.

### 7.1 Levelling off

The measure is the share of links that lead to a paper found through **no other** searched
paper of the same level. It estimates how likely the next find is a new paper, and does
not depend on the order of the searched papers.

| Share | Result |
|---|---|
| 50% or more | still finding many new papers |
| 20% to 50% | slowing down |
| under 20% | levelling off |

There is no statement if the level was not completed, fewer than 5 papers were followed,
more than a tenth of the lookups gave no answer, or less than half of the known citations
were collected (for a long list: of those that match the keywords). The result covers only papers that match the filter and are linked by
citations, so it is a hint and no proof.

### 7.2 Weak links between categories

For two categories, `grid` counts the citations between papers that are in only one of
them. It compares this with the number to expect if papers cited without regard to the
categories, given how much each paper cites, how often papers are cited here, and that
later papers cannot be cited. Fewer than half of the expected citations is a weak link.
With fewer than 10 expected, the pair is not judged.

Missing data must not look like a weak link. Only papers with a known reference list
count as citing, and only papers with an OpenAlex ID as cited. If that leaves less than
half of a category, the pair is not judged. Seeds are left out, because the search itself
created their links. Why a link is weak is for the researcher to find out.

## 8. Results

Each run folder in `citation-grapher-out/` is named after the date and the first
seed. `latest` names the run that commands use by default.

### 8.1 Graph page

`graph.html` is one file with everything built in. It makes no network requests.

- **Layers** (default): cited work to the left of the seeds, citing work to the
  right, further levels further out. **Connections** arranges papers by their links.
- Seeds are orange diamonds, matches are blue circles, unchecked papers (if included)
  are hollow.
  Larger means cited more often within the graph.
- Filters: text, years, keywords (a paper must have all the chosen ones),
  unchecked papers and preprints. Seeds stay visible for orientation. With a list of known papers, a
  switch hides those.
- The list can be sorted, and shows each paper's year and both citation counts.
- Choosing a paper shows its abstract, keywords, citations and the path to the
  nearest seed. The list beside the graph holds the same papers.
- **Find common papers** highlights and lists the papers with a direct citation link
  (citing or cited) to at least two seeds. If there are none, it finds the paper that
  shares the most links with a seed and shows what those two have in common. It
  follows the filters, and the page says which of the two cases it used.

Paper text comes from outside sources. It is inserted as text only, and only http
and https links can be opened.

### 8.2 Questions

`papers`, `show` and `path` read `graph.json` and nothing else. Papers can be named
by ID, URL, title or part of a title. If several fit, the candidates are returned.
Papers can be sorted by separate signals; there is no combined score:

- `seed-links` (default): directly linked to the most seeds, then most keywords in the
  title, then most cited here;
- `keyword-match`: the title alone passes the filter, then keywords in the title;
- citations in the graph or overall, year, or title.

In the first two, unchecked papers come last. `show` also explains papers that were left out.

`known` compares the graph with the user's own lists by ID, then by exact title. The
list is saved with the run, so it still applies after `expand`. It also reads PDFs and
folders of PDFs, without requests. A PDF is recognized by its own arXiv ID together with
the title, by its built-in title, or by a title on the first page that is followed by the
first author. Anything else is reported as unclear or as not in the graph. The beginning
of the first page is saved in the run folder (`known.json`). The listed papers that are
not in the graph are written to `not_in_graph.csv`, with the reason if it is known.

`grid` counts papers
per pair of categories, each written as a keyword filter. Next to each count it gives
the rejected papers whose title fits, because a cell may be empty only because of the
run's filter. It also compares the rows with each other, and the columns with each other
(section 7.2).

`path` gives the shortest chain of citations, in either direction, and says who
cites whom.

### 8.3 Data files

Completed and partial runs also write files for other tools. `graph.json` holds
the same papers and citations for agents.

#### `papers.csv`

One row per paper, the papers linked to the most seeds first. The main columns come
first: `title`, `authors`, `year`, `citations_total` (database count),
`citations_in_graph` and `seed_links`. Then `you_have_it`, `is_seed`, `level`,
`status` (`seed`, `matched` or `unchecked`), `publication` and `published_in`, the keywords, links and IDs, and the
abstract last. An unknown citation count is empty, not 0. Text that a spreadsheet
would run as a formula is escaped.

#### `rejected.csv`, `unchecked.csv` and `coverage.csv`

`rejected.csv` lists the papers left out by the keywords or the years, with the
reason, missing keyword groups, year, citations and links to seeds. `unchecked.csv` lists
the papers that could not be checked. The abstracts of rejected papers are in
`rejected_abstracts.json`, because they are large. `coverage.csv` has a row for every paper
whose citations were followed: collected and known citing papers and references, and
failed lookups.

#### `citations.csv`

Columns:

```text
citing_paper_id
cited_paper_id
citation_provenance
retrieval_date
citation_context
```

Both endpoints are guaranteed to exist in `papers.csv`.

#### `run_metadata.json`

Contains configuration, final status, counters, coverage, warnings, exclusions,
provider limitations, and reproducibility notes. The configuration includes the
keyword expression, and coverage includes the `keyword_filter` block (section 7).

#### `graph.graphml`

Contains the directed retained graph for interoperable graph tools.

### 8.4 Preprints

Each paper is marked `published`, `preprint` or `unknown`, from the venue, link, DOI and type
in the databases. A named venue counts more than an arXiv DOI, and publishers of proceedings
are known by their DOI or site. At the end of a run, Semantic Scholar is asked once about the kept
papers without a named venue. If so, they count as published. Workshops count as venues,
too. Preprints can be hidden in lists (`--no-preprints`) and on the page, but they are always
searched. A preprint may have been published without the databases knowing it, so the
tool never says that a paper was not peer reviewed.

## 9. Settings and privacy

Settings are environment variables that start with `CITATION_GRAPHER_`; the fields
are in `core/config.py`. The tool does not read `.env` files.

Only IDs, titles and citation lookups are sent to the paper databases, plus the
OpenAlex key if there is one (section 3.1). A web page that the user gives as a paper is
opened on its own site, without the key. Saved answers (section 3.3) stay on the
computer, too. PDFs, lists,
keywords and results stay on the computer.

## 10. Known limitations

- Papers are found through citations only. Work that no seed connects to is not found,
  so keyword search is still needed.
- Versions of a paper with different titles are not merged.
- Keywords are compared with titles and abstracts, not the full text.
- Some publisher sites block programs, so their links cannot be read.
- Papers without an abstract anywhere are not followed, so papers that only they lead to
  are not found unless they are included.
- Keywords cannot tell apart two meanings of one word. `NOT` terms can help.
- Semantic Scholar is asked about seeds only, and its reference lists are not used.
- Codex and other agents are not tested yet.

`TODO.md` lists planned work.
