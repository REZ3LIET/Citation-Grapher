"""`REPORT.md`: the result at a glance, including what is missing from it."""

from __future__ import annotations

import re
from collections import Counter

from ..ranking import ranked


def md(text) -> str:
    """Paper text as plain Markdown text: no links, HTML, tables or line breaks."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(str(text or "").split()))


def count(number: int, word: str, several: str | None = None) -> str:
    return f"{number} {word if number == 1 else several or word + 's'}"


def _number(value) -> str:
    return "unknown" if value is None else f"{value:,}"


def _who(paper: dict) -> str:
    return md(paper["authors"][0]) + (" et al." if len(paper["authors"]) > 1 else "") if paper["authors"] else "Unknown"


def _table(papers: list[dict], seeds: int) -> list[str]:
    """Year and citation counts in their own columns, so they can be compared at a glance."""
    linked = seeds > 1
    return ["| # | Paper | Year | Cited here | Cited overall |" + (" Starting papers linked |" if linked else ""),
            "|---|---|---|---|---|" + ("---|" if linked else ""),
            *[f"| {number} | {md(paper['title'])} ({_who(paper)}) | **{paper['year'] or 'unknown'}** | "
              f"**{_number(paper['cited_in_graph'])}** | **{_number(paper['cited_total'])}** |"
              + (f" {paper['seed_links']} of {seeds} |" if linked else "")
              for number, paper in enumerate(papers, 1)]]


def _searched(rows: list[dict], seeds: int) -> list[str]:
    """How much of each starting paper's citations was collected: an empty area may be one nobody looked at."""
    own = [row for row in rows if row["seed"]]
    if not own:
        return []

    def side(value):
        if value is None:
            return "not searched"
        text = f"{value['collected']:,} of {_number(value['known'])}"
        if value["known"]:
            text += f" ({value['collected'] * 100 // value['known']}%)"
        return f"{text}, {value['note']}" if value["note"] else text

    lines = ["", "## How well this was searched", "",
             "Citations collected out of those the database knows, least covered first. Where little was collected, "
             "a missing paper says nothing about the literature.", "",
             "| Starting paper | Papers that cite it | Papers it cites |", "|---|---|---|",
             *[f"| {md(row['title'])} | {side(row['citing'])} | {side(row['references'])} |" for row in own[:20]]]
    if len(rows) > min(len(own), 20):
        lines += ["", f"All {len(rows)} papers that were followed are in `coverage.csv`."]
    return lines


def _left_out(rejected: list[dict], seeds: int) -> list[str]:
    papers = [item for item in rejected if item["reason"] == "keywords"]
    if not papers:
        return []
    named = [item for item in papers if item["title"]][:15]
    lines = ["", "## Papers your keywords left out", "",
             f"{count(len(papers), 'paper')} did not match. Those with the most links to the starting papers come first. "
             "If some belong to your topic, their titles show which words are missing from the filter.", ""]
    if not named:
        return [*lines, "This older run saved only their IDs. Run the search again to see their titles."]
    lines += ["| Paper | Year | Cited overall | Starting papers linked |", "|---|---|---|---|",
              *[f"| {md(item['title'])} | **{item['year']}** | **{_number(item['cited_total'])}** | {item['seed_links']} of {seeds} |"
                for item in named]]
    return [*lines, "", "All of them are in `rejected.csv`."]


def _your_list(account: dict | None) -> list[str]:
    if account is None:
        return []
    missing, unclear = account["not_in_graph"], account["unclear"]
    lines = ["", "## Compared with your own list", "",
             f"- **{count(account['new'], 'paper')}** in this graph are new to you; **{account['already_yours']}** are in your list.",
             f"- {count(len(missing), 'entry', 'entries')} of your list "
             f"{'is' if len(missing) == 1 else 'are'} not in this graph."]
    lines += [f"  - {md(title)}" for title in missing[:15]]
    if len(missing) > 15:
        lines.append(f"  - and {len(missing) - 15} more")
    return [*lines, *[f"- Not compared: {md(item['entry'])} ({md(item['reason'])})" for item in unclear]]


def _line(paper: dict) -> str:
    author = paper["authors"][0] if paper["authors"] else "Unknown author"
    more = " et al." if len(paper["authors"]) > 1 else ""
    return f"{md(paper['title'])} ({md(author)}{more}, {paper['year']})"


def _levels(run: dict, papers: list[dict], seeds: int) -> list[str]:
    """What each level added, and how often the search came back to papers it already had."""
    if not run["keyword_counts"]:
        return []
    lines = ["", "## What each level added", "",
             "| Level | Checked | New papers | Already in the graph |" + (" Reached from several seeds |" if seeds > 1 else ""),
             "|---|---|---|---|" + ("---|" if seeds > 1 else "")]
    for item in run["keyword_counts"]:
        added = [paper for paper in papers if paper["level"] == item["level"] and not paper["seed"]]
        row = f"| {item['level']} | {item['checked']} | {len(added)} | {item.get('found_again', 'unknown')} |"
        if seeds > 1:
            row += f" {sum(len(paper['from_seeds']) > 1 for paper in added)} |"
        lines.append(row)
    return [*lines, "", "When most papers found are already in the graph, or are reached from several seeds, the search is "
            "levelling off. That is a hint that the area is covered, not proof."]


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
    if run.get("papers_not_added"):
        lines[2] += f" {count(run['papers_not_added'], 'relevant paper')} found but not added."
    if settings["keywords_explained"]:
        lines.append(f"- Meaning: {md(settings['keywords_explained'])}")
    lines += [
        f"- Years: {settings['from']} to {settings['to']}",
        f"- Levels: {run['levels_done']} of {settings['level']} completed, direction: {settings['direction']}",
        f"- Checked {checked} papers; rejected {rejected} that do not match the keywords", "",
        "## Seeds", "", *[f"- {_line(paper)}" for paper in seeds], "",
    ]
    if len(seeds) > 1:
        closest = [paper for paper in ranked(found) if paper["seed_links"]][:15]
        lines += ["## Closest to your starting papers", "", "These cite, or are cited by, the most starting papers.", "",
                  *_table(closest, len(seeds)), ""]
    top = [paper for paper in ranked(found, "cited-here") if paper["cited_in_graph"]][:15]
    lines += ["## Most cited within this graph", "",
              *(_table(top, len(seeds)) if top else ["No found paper is cited by another paper here."])]

    lines += _searched(graph["coverage"], len(seeds))
    lines += _levels(run, papers, len(seeds))
    lines += _left_out(graph["rejected"], len(seeds))
    lines += _your_list(graph["your_list"])
    merged = sum(len(paper["versions"]) for paper in papers)
    if merged or graph["possible_duplicates"]:
        lines += ["", "## Duplicates", ""]
    if merged:
        lines.append(f"{count(merged, 'extra version')} of a paper merged (same title and a shared author).")
    if graph["possible_duplicates"]:
        by_id = {paper["id"]: paper for paper in papers}
        lines += [*([""] if merged else []), "These pairs share an author and have nearly the same title. They were not merged:", "",
                  *[f"- {_line(by_id[first])} / {_line(by_id[second])}" for first, second in graph["possible_duplicates"][:20]]]
        if len(graph["possible_duplicates"]) > 20:
            lines.append(f"- and {len(graph['possible_duplicates']) - 20} more")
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
