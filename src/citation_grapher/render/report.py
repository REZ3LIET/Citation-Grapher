"""`REPORT.md`: the result at a glance, including what is missing from it."""

from __future__ import annotations

import re
from collections import Counter


def md(text) -> str:
    """Paper text as plain Markdown text: no links, HTML, tables or line breaks."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(str(text or "").split()))


def count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def _line(paper: dict) -> str:
    author = paper["authors"][0] if paper["authors"] else "Unknown author"
    more = " et al." if len(paper["authors"]) > 1 else ""
    return f"{md(paper['title'])} ({md(author)}{more}, {paper['year']})"


def build_report(graph: dict) -> str:
    run, papers = graph["run"], graph["papers"]
    settings = run["settings"]
    seeds = [paper for paper in papers if paper["seed"]]
    found = [paper for paper in papers if not paper["seed"]]
    unchecked = [paper for paper in found if paper["status"] == "unchecked"]
    checked = sum(item["checked"] for item in run["keyword_counts"])
    rejected = sum(item["rejected"] for item in run["keyword_counts"])
    lines = [
        f"# Citation graph: {md(run['run'])}", "",
        f"**{count(len(papers), 'paper')}** ({count(len(seeds), 'seed')}, {len(found)} found) and "
        f"**{count(len(graph['citations']), 'citation')}**. "
        f"State: {run['state']}.", "",
        "## Search", "",
        f"- Keywords: `{settings['keywords']}`" if settings["keywords"] else "- Keywords: none",
    ]
    if settings["keywords_explained"]:
        lines.append(f"- Meaning: {md(settings['keywords_explained'])}")
    lines += [
        f"- Years: {settings['from']} to {settings['to']}",
        f"- Levels: {run['levels_done']} of {settings['level']} completed, direction: {settings['direction']}",
        f"- Checked {checked} papers; rejected {rejected} that do not match the keywords", "",
        "## Seeds", "", *[f"- {_line(paper)}" for paper in seeds], "",
        "## Most cited within this graph", "",
    ]
    ranked = sorted(found, key=lambda paper: (-paper["cited_in_graph"], -(paper["cited_total"] or 0), paper["title"]))
    top = [paper for paper in ranked if paper["cited_in_graph"]][:15]
    lines += [f"{number}. {_line(paper)}: cited by {count(paper['cited_in_graph'], 'paper')} here, "
              f"{paper['cited_total'] if paper['cited_total'] is not None else 'unknown number'} overall"
              for number, paper in enumerate(top, 1)] or ["No found paper is cited by another paper here."]

    by_keyword = Counter(keyword for paper in papers for keyword in paper["keywords"])
    by_year = Counter(paper["year"] for paper in papers)
    lines += ["", "## Papers per keyword", "", "| Keyword | Papers |", "|---|---|",
              *[f"| {md(keyword)} | {number} |" for keyword, number in by_keyword.most_common()],
              "", "## Papers per year", "", "| Year | Papers |", "|---|---|",
              *[f"| {year} | {number} |" for year, number in sorted(by_year.items(), reverse=True)],
              "", "## What is missing", ""]
    gaps = [f"- {item['meaning']} ({item['count']}x)" for item in run["incomplete_because"]]
    if run["outcome"] == "user_stopped":
        gaps.append("- The run was stopped before it finished.")
    if unchecked:
        gaps.append(f"- {count(len(unchecked), 'paper')} without a usable abstract, kept without a keyword check (`unchecked`).")
    gaps += [f"- Seed not used: {md(item['input'])} ({item['status']})" for item in run["seed_problems"]]
    lines += gaps or ["- No lookup failed or was cut short."]
    lines += ["- No citation database is complete, so this graph does not prove that a paper or citation does not exist.",
              "- Keywords were compared with titles and abstracts only, not the full text.", ""]
    return "\n".join(lines)
