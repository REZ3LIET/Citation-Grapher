# Citation Grapher

A skill that lets an AI agent build and explore citation graphs for you. Give it one or more papers. It follows their citations forward and backward, keeps only the papers that match your keywords, and answers questions from the result.

It works with Claude Code. The same skill file also installs for Codex and other agents that read `SKILL.md` skills, but it has not been tested there yet. It uses free public databases (OpenAlex, arXiv, ACL Anthology, Semantic Scholar) and needs no API key. If you have a free OpenAlex key, it can use that.

## Install

You need Python 3.10 or newer, and [uv](https://docs.astral.sh/uv/) or pipx.

```bash
git clone <this repository>
uv tool install ./Citation-Grapher      # or: pipx install ./Citation-Grapher
citation-grapher install                # adds the skill to Claude Code
```

Use `citation-grapher install --platform codex` or `--platform agents` for other agents, and `--project` to install for one project only. `citation-grapher uninstall` removes the skill.

## Use

Start a new Claude Code session and type one of these:

```
/citation-grapher "Large Language Model Unlearning"
/citation-grapher https://arxiv.org/abs/2310.10683
/citation-grapher papers.csv
```

Lists can be CSV, TSV, JSON, text, Markdown, BibTeX, a PDF, or a folder of PDFs. PDFs are read on your computer and never uploaded.

The first time, the agent asks whether you have an OpenAlex API key. If you do, tell it which file or environment variable holds the key. Do not paste the key into the chat. The tool remembers the place, not the key.

The agent then:

1. finds the papers, and asks when a title is unclear;
2. asks for **keywords**, **years**, **level** (how many citation steps to follow) and a **paper limit**;
3. runs the search, and pauses at your limit to ask before it goes on;
4. summarizes the result, says what is missing, and answers your questions.

A keyword filter looks like this. Commas mean "any of":

```
(unlearning, attribution) AND ((llm, large language model) NOT (vlm, mllm))
```

## What you get

Each run has its own folder in `citation-grapher-out/`:

| File | Content |
|---|---|
| `graph.html` | Interactive graph. Opens in any browser, without a connection |
| `REPORT.md` | Summary, most-cited papers, and what is missing |
| `graph.json` | The complete result, used for follow-up questions |
| `papers.csv`, `citations.csv`, `graph.graphml` | For spreadsheets, Gephi and other tools |
| `run_metadata.json` | Settings, coverage and every rejected paper |

## How it works

```mermaid
flowchart LR
    A["Papers<br/>title · URL · list · PDFs"] --> B["resolve<br/>ask when unclear"]
    B --> C["Four questions<br/>keywords · years · level · limit"]
    C --> D["run<br/>follow citations,<br/>keep matching papers"]
    D -- "limit reached" --> E["Ask: continue or stop?"]
    E --> D
    D --> F["graph.html · REPORT.md · graph.json"]
    F --> G["papers · show · path<br/>answer questions"]
    D -. "expand: next level" .-> D
```

## Use it without an agent

Every step is a normal command:

```bash
citation-grapher resolve "Large Language Model Unlearning" --out seeds.json
citation-grapher run --seeds seeds.json --keywords "unlearning AND (llm, language model)" --from 2020 --level 1
citation-grapher papers --sort cited-here --limit 10
```

Run `citation-grapher --help` for the rest.

## Limits

- OpenAlex gives everyone on the same network address one small free allowance per day: roughly 1,000 citation lookups or 100 title searches. Large runs can use it up. Finished work is kept. A free key has about ten times as much, and you do not share it.
- For a paper with many citations, only the 300 best-cited citing papers are collected. The report says when this happens.
- Keywords are compared with titles and abstracts, not the full text.
- No citation database is complete.

## Develop

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/python -m pytest
```

See `DOCUMENTATION.md` for behavior, `CHANGELOG.md` for history and `TODO.md` for plans. The earlier web application is on the branch `backup_v1_dec16`.
