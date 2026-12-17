"""`REPORT.md`: the result at a glance, including what is missing from it."""

from __future__ import annotations

import re
from collections import Counter

from ..ranking import ranked


# Pairs that were not merged, and what they have in common.
DUPLICATES = {
    "same title": "The same title. They were not merged, because no shared author was found or an older version made this run:",
    "similar title": "A shared author and nearly the same title. They were not merged:",
    "similar abstract": "**May be the same study under two titles:** a shared author and very similar abstracts. They were not merged:",
}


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

    def side(value, at_least=""):
        if value is None:
            return "not searched"
        if value["note"] == "none known":
            return value["note"]
        if matching := value.get("matching"):
            all_found = matching["collected"] >= matching["known"]
            return (f"{'all' if all_found else format(matching['collected'], ',') + ' of'} {_number(matching['known'])} that match the keywords; "
                    f"{value['collected']:,} of {at_least}{_number(value['known'])} in all"
                    + ("" if all_found else f", {value['note']}" if value["note"] else ""))
        text = f"{value['collected']:,} of {at_least}{_number(value['known'])}"
        if value["known"]:
            text += f" ({value['collected'] * 100 // value['known']}%)"
        return f"{text}, {value['note']}" if value["note"] else text

    lines = ["", "## How well this was searched", "",
             "Citations collected out of those the databases know, least covered first. Where little was collected, "
             "a missing paper says nothing about the literature. From very long lists, only the papers that match the keywords "
             "are collected completely. OpenAlex cannot find a match if it has no abstract of the paper.", "",
             "| Starting paper | Papers that cite it | Papers it cites |", "|---|---|---|",
             *[f"| {md(row['title'])} | {side(row['citing'], 'at least ' if row['databases'] else '')} | {side(row['references'])} |" for row in own[:20]]]
    if len(rows) > min(len(own), 20):
        lines += ["", f"All {len(rows)} papers that were followed are in `coverage.csv`."]
    return lines


def _databases_differ(graph: dict) -> list[str]:
    """Citations of starting papers that only one of the two databases reports."""
    rows = [row for row in graph["coverage"] if row["seed"] and row["databases"]]
    if not rows:
        return []
    whole = {row["id"] for row in rows if row["databases"]["semantic_scholar"]["complete"]}
    compared = {row["id"] for row in rows}
    by_id = {paper["id"]: paper for paper in graph["papers"]}
    single = []
    for edge in graph["citations"]:
        paper, databases = by_id[edge["source"]], edge["reported_by"]
        if edge["target"] in compared and not paper["seed"] and len(databases) == 1 and (
                databases == ["semantic_scholar"] or (databases == ["openalex"] and edge["target"] in whole)):
            single.append((paper, by_id[edge["target"]], databases[0]))
    single.sort(key=lambda item: (item[2] != "semantic_scholar", -(item[0]["cited_total"] or 0), item[0]["title"]))
    lines = ["", "## Where the two databases differ", "",
             "OpenAlex and Semantic Scholar were both asked who cites the starting papers. Neither is complete, so a citation that "
             "only one of them reports is usually real. Still, check it in the paper before you rely on it.", "",
             "| Starting paper | In both | Only OpenAlex | Only Semantic Scholar |", "|---|---|---|---|"]
    for row in rows[:20]:
        data = row["databases"]
        lines.append(f"| {md(row['title'])} | {data['both']} | "
                     f"{'not compared, list cut off' if data['only_openalex'] is None else data['only_openalex']} | "
                     f"{data['only_semantic_scholar']} |")
    lines += ["", "These numbers include papers that your keywords left out."
              + (f" `coverage.csv` has all {len(rows)} starting papers." if len(rows) > 20 else "")]
    if single:
        several = len(compared) > 1
        shown = _one_source_sample(single)
        lines += ["", f"{count(len(single), 'citation')} of this kind {'is' if len(single) == 1 else 'are'} in the graph"
                  + (f". The best cited of them, {len(shown)} in all:" if len(single) > len(shown) else ":"), "",
                  "| Paper | Year | Cited overall | Reported only by |" + (" Cites |" if several else ""),
                  "|---|---|---|---|" + ("---|" if several else ""),
                  *[f"| {md(paper['title'])} | **{paper['year']}** | **{_number(paper['cited_total'])}** | "
                    f"{'Semantic Scholar' if database == 'semantic_scholar' else 'OpenAlex'} |"
                    + (f" {md(target['title'])} |" if several else "") for paper, target, database in shown]]
    return lines


def _one_source_sample(single: list[tuple]) -> list[tuple]:
    """Up to 15, from both databases when both have some."""
    second = [item for item in single if item[2] == "semantic_scholar"]
    first = [item for item in single if item[2] != "semantic_scholar"]
    share = max(8, 15 - len(first))
    chosen = second[:share]
    return chosen + first[:15 - len(chosen)]


def _left_out(graph: dict, seeds: int) -> list[str]:
    rejected, groups = graph["rejected"], graph["filter_groups"]
    papers = [item for item in rejected if item["reason"] == "keywords"]
    if not papers:
        return []
    named = [item for item in papers if item["title"]][:15]
    several = len(groups) > 1 and any(item["missing"] for item in papers)
    lines = ["", "## Papers your keywords left out", "",
             f"{count(len(papers), 'paper')} did not match. "
             + ("Those that lack only one group of your filter come first, then those with the most links to the starting papers. "
                if several else "Those with the most links to the starting papers come first. ")
             + "If some belong to your topic, words are missing from the filter.", ""]
    if several:
        alone = Counter(item["missing"][0] for item in papers if item["missing"] and len(item["missing"]) == 1)
        lines += ["How many papers one group alone kept out:", "",
                  *[f"- {md(label)}: {alone[number]}" for number, label in enumerate(groups)], ""]
    if not named:
        return [*lines, "This older run saved only their IDs. Run the search again to see their titles."]
    lacks = lambda item: " and ".join(md(groups[number]) for number in item["missing"] or ())
    lines += ["| Paper | Year | Cited overall | Starting papers linked |" + (" Lacks |" if several else ""),
              "|---|---|---|---|" + ("---|" if several else ""),
              *[f"| {md(item['title'])} | **{item['year']}** | **{_number(item['cited_total'])}** | {item['seed_links']} of {seeds} |"
                + (f" {lacks(item)} |" if several else "") for item in named],
              "", "All of them are in `rejected.csv`. `papers --rejected --abstracts` shows their abstracts."]
    if graph["suggested_words"]:
        lines += ["", "**Words your filter may be missing.** They are common in papers that one group alone kept out, and rare in the "
                  "other rejected papers. Check them before you use them: many will not fit your topic.", ""]
        for entry in graph["suggested_words"]:
            named = lambda rows: ", ".join(f"{md(item['word'])} ({item['papers']})" for item in rows)
            lines.append(f"- For the group {md(entry['group'])}, from {entry['near_misses']} papers: {named(entry['words']) or 'none'}."
                         + (f" **Other names** for what it looks for: {named(entry['other_names'])}." if entry["other_names"] else "")
                         + (f" From your other groups they use {named(entry['words_of_other_groups'])}." if entry["words_of_other_groups"] else ""))
    return lines


def _unchecked(papers: list[dict], seeds: int) -> list[str]:
    linked = [item for item in papers if item["seed_links"]][:15]
    if not linked:
        return []
    return ["", "## Papers that could not be checked", "",
            "No abstract was found for them, and the title alone does not match. Those whose titles are closest to your keywords and to the matching papers come first:", "",
            "| Paper | Year | Cited overall | Starting papers linked | Title words it shares with matching papers |", "|---|---|---|---|---|",
            *[f"| {md(item['title'])} | **{item['year']}** | **{_number(item['cited_total'])}** | {item['seed_links']} of {seeds} | "
              f"{md(', '.join(item.get('words_like_matches', [])) or '-')} |"
              for item in linked],
            "", f"All {len(papers)} are in `unchecked.csv`."]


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
    if missing:
        left_out = sum(item["left_out_because"] is not None for item in account["missing_why"])
        lines.append(f"- {left_out} of these were found, but left out by your filter. `not_in_graph.csv` has all of them, with the reason.")
    return [*lines, *[f"- Not compared: {md(item['entry'])} ({md(item['reason'])})" for item in unclear]]


def _publication(papers: list[dict]) -> str:
    kinds = Counter(paper["publication"] for paper in papers)
    return (f"{kinds['published']} published, {count(kinds['preprint'], 'preprint')}, {kinds['unknown']} unknown. "
            "A preprint may have been published without the databases knowing it")


def _titles(titles: list[str]) -> str:
    more = f" and {len(titles) - 5} more starting papers" if len(titles) > 5 else ""
    return ", ".join(f"*{md(title)}*" for title in titles[:5]) + more


def _line(paper: dict) -> str:
    author = paper["authors"][0] if paper["authors"] else "Unknown author"
    more = " et al." if len(paper["authors"]) > 1 else ""
    return f"{md(paper['title'])} ({md(author)}{more}, {paper['year']})"


WHAT_ONE_MORE_ADDS = {
    "still finding many new papers": "One more like them would probably still add many new papers.",
    "slowing down": "One more like them would probably add some new papers, but mostly find the ones that are here.",
    "levelling off": "One more like them would probably add few new papers.",
}


def _levelling(entries: list[dict]) -> list[str]:
    """Whether the search keeps finding new papers, in words and numbers."""
    lines = []
    for entry in entries:
        name = f"- **Level {entry['level']}: "
        if entry["result"] is None:
            lines.append(f"{name}no statement**, because {entry['no_result_because']}.")
            continue
        whose = "starting paper" if entry["level"] == 1 else f"searched paper of level {entry['level'] - 1}"
        lines.append(
            f"{name}{entry['result']}.** On average, a {whose} is linked to {entry['found_per_paper']} of the papers found here, "
            f"and {entry['found_no_other_way_per_paper']} of them ({round(entry['share_found_no_other_way'] * 100)}%) are linked "
            f"to no other {whose}. {WHAT_ONE_MORE_ADDS[entry['result']]}")
    if not lines:
        return []
    lines = ["", "**Is the search levelling off?**", "", *lines]
    if any(entry["result"] for entry in entries):
        lines += ["", "This covers only papers that match your filter and are linked by citations. It is a hint, not proof that "
                 "the area is complete."]
    return lines


def _levels(run: dict, papers: list[dict], seeds: int, levelling: list[dict]) -> list[str]:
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
    return [*lines, *_levelling(levelling)]


def build_report(graph: dict) -> str:
    run, papers = graph["run"], graph["papers"]
    settings = run["settings"]
    seeds = [paper for paper in papers if paper["seed"]]
    found = [paper for paper in papers if not paper["seed"]]
    unchecked = [paper for paper in found if paper["status"] == "unchecked"]
    matched = len(found) - len(unchecked)
    checked = sum(item["checked"] for item in run["keyword_counts"])
    rejected = sum(item["rejected"] for item in run["keyword_counts"])
    lines = [
        f"# Citation graph: {md(run['run'])}", "",
        f"**{count(matched, 'paper')}** "
        f"{'found' if not settings['keywords'] else 'matches your keywords' if matched == 1 else 'match your keywords'}, "
        f"besides {count(len(seeds), 'seed')}. **{count(len(graph['citations']), 'citation')}** between them. "
        f"State: {run['state']}.", "",
        *([f"**Not found this way:** no database lists a paper of these years that cites {_titles(run['seeds_without_citing_papers'])}, "
           "so follow-up work has to be looked for elsewhere.", ""] if run.get("seeds_without_citing_papers") else []),
        "## Search", "",
        f"- Keywords: `{settings['keywords']}`" if settings["keywords"] else "- Keywords: none",
    ]
    if run.get("papers_not_added"):
        lines[2] += f" {count(run['papers_not_added'], 'relevant paper')} found but not added."
    if unchecked:
        lines[2] += (f" **{count(len(unchecked), 'more paper')} in this graph could not be checked** against the keywords, for "
                     "lack of an abstract. Many of these are probably off topic.")
    if graph["unchecked"]:
        lines[2] += (f" {count(len(graph['unchecked']), 'more paper')} could not be checked, because no abstract was found. "
                     "Not in the graph, but listed in `unchecked.csv`.")
    if settings["keywords_explained"]:
        lines.append(f"- Meaning: {md(settings['keywords_explained'])}")
    lines += [
        f"- Years: {settings['from']} to {settings['to']}, for the papers found. Seeds can be from any year",
        f"- Levels: {run['levels_done']} of {settings['level']} completed, direction: {settings['direction']}",
        f"- Checked {checked} papers; rejected {rejected} that do not match the keywords",
        f"- Publication: {_publication(found)}",
        *([f"- {count(run['preprints_not_looked_up'], 'preprint')} could not be looked up at Semantic Scholar for a later venue"]
          if run.get("preprints_not_looked_up") else []),
        f"- Data: {', '.join(graph['databases'])}",
        *([f"- {count(run['answers_reused'], 'answer')} of the paper databases reused from earlier searches, the oldest "
           f"from {run['oldest_answer'].replace('T', ' ')[:16]}. `--fresh` asks for everything again."]
          if run.get("answers_reused") else []), "",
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
    lines += _databases_differ(graph)
    lines += _levels(run, papers, len(seeds), graph["levelling"])
    lines += _left_out(graph, len(seeds))
    lines += _unchecked(graph["unchecked"], len(seeds))
    lines += _your_list(graph["your_list"])
    merged = sum(len(paper["versions"]) for paper in papers)
    if merged or graph["possible_duplicates"]:
        lines += ["", "## Duplicates", ""]
    if merged:
        lines.append(f"{count(merged, 'extra version')} of a paper merged (same title and a shared author).")
    if graph["possible_duplicates"]:
        by_id = {paper["id"]: paper for paper in papers}
        for reason, text in DUPLICATES.items():
            pairs = [item["papers"] for item in graph["possible_duplicates"] if item["why"] == reason]
            if pairs:
                lines += [*([""] if lines[-1] else []), text, "",
                          *[f"- {_line(by_id[first])} / {_line(by_id[second])}" for first, second in pairs[:20]]]
            if len(pairs) > 20:
                lines.append(f"- and {len(pairs) - 20} more")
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
    if graph["unchecked"]:
        gaps.append(f"- {count(len(graph['unchecked']), 'paper')} could not be checked, because neither the title matches nor an "
                    "abstract was found. Their citations were not followed.")
    gaps += [f"- Seed not used: {md(item['input'])} ({item['status']})" for item in run["seed_problems"]]
    lines += gaps or ["- No lookup failed or was cut short."]
    lines += ["- No citation database is complete, so this graph does not prove that a paper or citation does not exist.",
              "- Keywords were compared with titles and abstracts only, not the full text.", ""]
    return "\n".join(lines)
