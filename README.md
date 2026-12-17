<div align="center">

# Citation Grapher

**Give your AI agent one paper. Get back a map of the research around it.**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache_2.0-2a78d6)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-2a78d6)](https://www.python.org/downloads/)
[![Claude Code skill](https://img.shields.io/badge/Claude_Code-skill-eb6834)](#quick-start)

[Quick start](#quick-start) · [Using the skill](#using-the-skill) · [What you get](#what-you-get) · [Pros and cons](#pros-and-cons) · [Contributing](#contributing)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/graph-dark.png">
  <img src="docs/images/graph-light.png" alt="An interactive citation graph of 281 papers around one orange seed paper, with a search box, keyword buttons and a sorted list of papers with their years and citation counts" width="900">
</picture>

<sub>A real result. One paper in, 548 papers checked, 281 in the graph, 2,671 citations mapped. The search took 14 seconds.</sub>

</div>

## Why use it

Finding related work usually means opening one reference list after another and losing track of what you have already seen. Citation Grapher is a skill that lets an AI agent do that part, under your rules.

- **Start from a paper you already know.** Give a title, a link, a reading list or a folder of PDFs.
- **Look both ways.** See the work a paper builds on and the work that came after it.
- **You decide what is relevant.** Papers that don't match your keywords are left out, and you can review them in their own list.
- **See what is new to you.** Compare the result with your own library.
- **Ask questions about the result.** The agent answers from the saved graph, not from memory.

**This tool provides researchers the coverage to identify the gaps in literature.** It also shows how well each area was searched, so you can judge whether an empty area is a real gap. Use it alongside keyword search, not instead of it: it finds papers through citations, so work that none of your papers connect to won't appear.

## Quick start

You need [Claude Code](https://claude.com/claude-code), Python 3.10 or newer, and [uv](https://docs.astral.sh/uv/) (or pipx).

```bash
uv tool install git+https://github.com/REZ3LIET/Citation-Grapher
citation-grapher install
```

The second command adds the skill to Claude Code. Start a new session and type:

```
/citation-grapher "Large Language Model Unlearning"
```

That's all. Searching needs no API key and no extra account.

## Using the skill

### 1. Give it papers

```
/citation-grapher "Large Language Model Unlearning"
/citation-grapher https://arxiv.org/abs/2310.10683
/citation-grapher reading-list.csv
/citation-grapher my-pdfs/
/citation-grapher self-correction in language models, 2025 to 2026
```

Links and IDs can come from arXiv, DOI, OpenAlex or ACL Anthology, and many other paper pages work, too. If a site blocks programs, the agent asks you for the title or DOI. Lists can be CSV, TSV, JSON, text, Markdown or BibTeX. If a title fits more than one paper, the agent shows you the choices. If you give only a topic, it suggests well-cited papers, recent ones and reviews, and you pick where to start.

### 2. Answer four questions

| Question | What it controls | Good first answer |
|---|---|---|
| **Keywords** | Which papers stay in the graph | One of the filters the agent suggests |
| **Years** | The earliest and latest year of the papers to find. Your starting papers can be older or newer | The last few years |
| **Level** | How many citation steps to follow, from 1 to 3 | 1. You can go deeper later |
| **Paper limit** | When to pause and ask you before going on | 500 |

Before it searches, the agent tests your keywords on your starting papers, and on your own reading list if you have one. If papers you care about don't pass, you see which part of the filter stops them. It also tells you about how much of the free daily allowance the search will use.

### 3. Explore

The agent runs the search, summarizes what it found and what is missing, and gives you the graph. Then keep asking:

> - Which papers do the others here cite most?
> - What was published in 2026?
> - Which of these papers discuss privacy?
> - How is *Offset Unlearning* connected to *Who's Harry Potter?*
> - Which of these are not in `my-library.bib` or my PDF folder yet?
> - Which papers did my keywords leave out, and why?
> - Show only papers that have been published, without preprints.
> - Make a grid of privacy and copyright against benchmarks and attacks.
> - Do the papers on attacks and the papers on vision cite each other?
> - Is the search still finding new papers, or is it levelling off?
> - Keep only the papers on reasoning, and save them as a spreadsheet.
> - Go one level deeper. How much will that cost?

<details>
<summary><b>See an example conversation</b></summary>

<br>

Shortened and reworded, with the numbers from the graph pictured above.

> **You:** `/citation-grapher https://arxiv.org/abs/2310.10683`
>
> **Agent:** Found *Large Language Model Unlearning* (Yuanshun Yao et al., 2024). Which keywords, years, level and paper limit do you want?
>
> **You:** `(unlearning, attribution) AND ((llm, large language model) NOT (vlm, mllm))`, 2020 to 2026, level 1, limit 500.
>
> **Agent:** I checked 548 papers. The graph has 281: your starting paper and 280 others. The papers cited most within it are:
>
> 1. *Negative Preference Optimization* (2024), cited by 189 papers here
> 2. *Rethinking machine unlearning for large language models* (2025), 150
> 3. *The WMDP Benchmark* (2024), 147
>
> Two things to know: at least 688 papers cite yours, and I collected 517 of them. Also, 9 papers have no usable abstract, so they couldn't be checked against your keywords.
>
> **You:** Make a grid of privacy and copyright against benchmarks and attacks.
>
> **Agent:** A paper can be in more than one cell:
>
> | | Benchmark | Attack |
> |---|---|---|
> | **Privacy** | 47 | 24 |
> | **Copyright** | 34 | 13 |
>
> One more paper fits privacy and attack by its title, but your keywords left it out. Not all papers citing yours were collected, so a low number here doesn't prove that little exists.
>
> **You:** How is *Offset Unlearning* connected to *Who's Harry Potter?*
>
> **Agent:** Directly. *Offset Unlearning for Large Language Models* (2025) cites it.

</details>

<details>
<summary><b>Write your own keyword filter</b></summary>

<br>

A filter is checked against each paper's title and abstract.

| Write | Meaning |
|---|---|
| `unlearning, attribution` | Any of these |
| `unlearning AND llm` | Both |
| `llm NOT vlm` | The first, without the second |
| `(unlearning, forgetting) AND (llm, language model)` | At least one from each group |
| `unlearn*` | Any word that starts with this |

Write `AND`, `OR` and `NOT` in capitals. Plurals and upper or lower case don't matter. A good filter has one group per idea, and each group lists the different words authors use for it. Two groups are usually enough.

</details>

## What you get

Select a paper to see its abstract, its link, and every paper here that it cites or that cites it.

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/paper-selected-dark.png">
  <img src="docs/images/paper-selected-light.png" alt="One selected paper with its citations highlighted in the graph, and its abstract, keywords and link in the side panel" width="900">
</picture>
</div>

<br>

Each search has its own folder inside `citation-grapher-out/`:

| File | Use it to |
|---|---|
| `graph.html` | Explore the graph in any browser, even offline |
| `REPORT.md` | Read the summary, the top papers and what is missing |
| `papers.csv`, `citations.csv` | Sort and filter in a spreadsheet, with year and citation counts in the first columns |
| `rejected.csv` | Review the papers that your keywords or years left out, and which keywords each one lacks |
| `unchecked.csv` | Look through papers that have no abstract, so your keywords couldn't be checked |
| `coverage.csv` | See how many of each paper's known citations were collected |
| `graph.graphml` | Continue in Gephi or another network tool |
| `graph.json` | Let the agent answer more questions later |
| `run_metadata.json` | Check the settings and technical details of the search |

## Pros and cons

| 👍 Pros | 👎 Cons |
|---|---|
| Searches are free and need no API key or extra account | Without a key, everyone on your network shares a small daily allowance |
| Tests your keywords before the search, and shows why each paper was left out | Keywords are matched with titles and abstracts, not the full text, so a narrow filter can miss relevant papers |
| Follows citations in both directions, up to 3 steps | Every step is much larger than the one before, so 1 step is the best start |
| Finds the matching papers even among thousands that cite a famous paper | Up to about 1,000 per starting paper, and only if the database has their abstracts |
| Estimates the cost before it starts | For deeper levels, only an upper limit, once the level before is done |
| Asks two databases who cites your starting papers, and shows where they differ | The second one is slow at times, so a search with many starting papers takes longer |
| Repeating a search with other keywords on the same day takes seconds and almost no allowance | Answers are up to a day old, unless you ask for a fresh search |
| Looks for missing abstracts in two more places | Papers that still have none are only listed, not followed, unless you ask |
| Marks preprints and can hide them | A preprint may have been published without the databases knowing it |
| Asks when a title is unclear instead of guessing | Needs an AI agent and Python, and has been tested only with Claude Code |
| Shows how much of each starting paper's citations was collected | No citation database is complete, so a missing link doesn't prove that there is none |
| Tells you if the search still finds many new papers, and which of your categories rarely cite each other | Both are hints from the papers collected here. Judging what they mean is up to you |
| PDFs are read on your computer, and the files are not sent to the paper databases | If the tool can't identify a PDF, your agent may read its first page |
| Merges a preprint with its published version, and points out what may be one study under two titles | It merges only when the titles are the same and an author matches. The rest is listed for you to check |
| The graph opens offline, and the data exports to other tools | A citation doesn't mean that two papers cover the same thing. You still have to read them |

**A good fit for** starting a related-work section, getting to know a new topic, or finding what followed a paper.

**Not a good fit for** tracking this week's papers, or as the only source for a systematic review.

## How it works

```mermaid
flowchart LR
    A["Your papers"] --> B["Find them in<br/>open databases"]
    B --> C["Follow citations<br/>both ways"]
    C --> D{"Match your<br/>keywords and years?"}
    D -- yes --> E["Keep"]
    D -- no --> F["Leave out,<br/>list for review"]
    E -- next level --> C
    E --> G["Graph, report<br/>and answers"]
```

The data comes from [OpenAlex](https://openalex.org), [arXiv](https://arxiv.org), the [ACL Anthology](https://aclanthology.org) and [Semantic Scholar](https://www.semanticscholar.org). Every link in the graph is a citation found in at least one of them. Keywords only filter papers; they never create links.

## Contributing

This project gets better when researchers use it on their own topics. You don't have to write code to help:

- **Report a problem:** a wrong paper, a missing citation, or a step where the agent got confused. [Open an issue](https://github.com/REZ3LIET/Citation-Grapher/issues).
- **Suggest a feature** that would help your literature searches.
- **Share a keyword filter** that worked well in your field.

If you do write code, good places to start are testing the skill with Codex or another agent, adding a paper source, or picking an item from [TODO.md](TODO.md). [CONTRIBUTING.md](CONTRIBUTING.md) explains how to set up the project and send a change.

## More

<details>
<summary><b>Use a free OpenAlex key for larger searches</b></summary>

<br>

Without a key, everyone on the same network address shares an allowance of roughly 1,000 citation lookups or 100 title searches a day. If it runs out, finished work is kept. A free [OpenAlex key](https://openalex.org/settings/api-key) gives you about ten times as much, for you alone.

The agent asks about this once. Tell it which file or environment variable holds the key, and don't paste the key into the chat. The tool remembers only the place. You can also set it yourself:

```bash
citation-grapher key --from ~/.secrets/openalex.env
```

</details>

<details>
<summary><b>Use it with another agent, update it, open older results, or remove it</b></summary>

<br>

The skill is one `SKILL.md` file with no Claude-specific parts. It also installs for Codex and for agents that read `~/.agents/skills`, but nobody has tested it there yet.

```bash
citation-grapher install --platform codex
citation-grapher install --platform agents
citation-grapher install --project
```

`--project` installs the skill for the current project only. To update, run `uv tool upgrade citation-grapher` and then `citation-grapher install` again. `citation-grapher uninstall` removes the skill.

**Results from an older version** need one extra step before you can ask questions about them:

```bash
citation-grapher render --run NAME
```

If the search had several starting papers or more than one level, run it again instead. An older version could save some of those citations in the wrong direction, and rebuilding can't correct them.

</details>

<details>
<summary><b>Use it without an agent</b></summary>

<br>

Every step is a normal command:

```bash
citation-grapher resolve "Large Language Model Unlearning" --out seeds.json
citation-grapher run --seeds seeds.json --keywords "unlearning AND (llm, language model)" --from 2020 --level 1
citation-grapher papers --sort cited-here --limit 10
citation-grapher papers --rejected
citation-grapher known my-library.bib ~/papers
citation-grapher papers --new
citation-grapher grid --row "Privacy=privacy, private" --row "Copyright=copyright*" --column "Benchmark=benchmark*" --column "Attack=attack*, adversarial"
```

Run `citation-grapher --help` for the rest.

</details>

[Detailed behavior](DOCUMENTATION.md) · [Changelog](CHANGELOG.md) · [Planned work](TODO.md) · [Earlier web version](https://github.com/REZ3LIET/Citation-Grapher/tree/backup_v1_dec16)

Released under the [Apache 2.0 license](LICENSE).
