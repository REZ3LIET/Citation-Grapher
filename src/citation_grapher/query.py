"""Answer questions from a saved graph.json. No network, no database."""

from __future__ import annotations

import json
import re
from pathlib import Path

import networkx as nx

from .links import Links
from .providers.openalex import normalized_text
from .ranking import DEFAULT_SORT, SORT_KEYS, ranked
from .render.graph_json import ALL_MATCHES, FORMAT, KIND
from .render.tables import write_papers
from .topics import KeywordExpressionError, parse_expression


def load_rejected_abstracts(run_dir: Path) -> dict[str, str]:
    path = run_dir / "rejected_abstracts.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


class QueryError(Exception):
    def __init__(self, message: str, **details):
        super().__init__(message)
        self.details = details


def load_graph(run_dir: Path) -> dict:
    path = run_dir / "graph.json"
    if not path.is_file():
        raise QueryError(f"{run_dir.name} has no graph.json yet. The run must finish first.")
    graph = json.loads(path.read_text(encoding="utf-8"))
    if graph.get("kind") != KIND or graph.get("format") != FORMAT:
        raise QueryError(f"{path} was written by another version of citation-grapher. Rebuild it with "
                         f"`citation-grapher render --run {run_dir.name}`.")
    return graph


def card(paper: dict) -> dict:
    return {key: paper[key] for key in (
        "id", "title", "authors", "year", "venue", "url", "seed", "level", "status", "keywords",
        "cited_in_graph", "cites_in_graph", "cited_total", "seed_links", "title_keywords", "title_matches", "known",
        "publication", "published_in")} | {"authors": paper["authors"][:4]}


def find(graph: dict, text: str) -> dict:
    """The one paper meant by an ID, URL, title or distinctive part of a title."""
    value = text.strip()
    bare = re.sub(r"^https?://(?:dx\.)?(?:www\.)?(?:doi\.org|openalex\.org|arxiv\.org/(?:abs|pdf))/|^(?:doi|arxiv|openalex):\s*",
                  "", value, flags=re.I).lower().rstrip("/")
    bare_arxiv = re.sub(r"(v\d+)?(\.pdf)?$", "", bare)
    for paper in graph["papers"]:
        forms = [paper, *({**version, "id": version["canonical_id"]} for version in paper["versions"])]
        names = {str(form[key]).lower() for form in forms for key in ("id", "doi", "openalex_id", "url") if form[key]}
        if (value.lower() in names or bare in names
                or bare_arxiv in {form["arxiv_id"].lower() for form in forms if form["arxiv_id"]}):
            return paper
    wanted = normalized_text(value)
    matches = [paper for paper in graph["papers"] if wanted and normalized_text(paper["title"]) == wanted]
    if not matches:
        matches = [paper for paper in graph["papers"] if wanted and wanted in normalized_text(paper["title"])]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise QueryError(f"{len(matches)} papers match {value!r}. Use one of these IDs.",
                         candidates=[{"id": paper["id"], "title": paper["title"], "year": paper["year"]}
                                     for paper in matches[:10]])
    raise QueryError(f"No paper in this graph matches {value!r}")


def papers(graph: dict, *, text=None, keywords=(), year_from=None, year_to=None, level=None,
           seed=None, unchecked=None, new=False, preprints=True, sort=DEFAULT_SORT, limit=20,
           narrow: str | None = None, title_only: bool = False, save: Path | None = None) -> dict:
    """`narrow` is a second filter on top of the search's own. `save` gets every paper, not only those shown."""
    if new and graph["your_list"] is None:
        raise QueryError("No list of your papers is saved for this run. Add one with `citation-grapher known LIST`.")
    known = {keyword.casefold() for paper in graph["papers"] for keyword in paper["keywords"]}
    for keyword in keywords:
        if keyword.casefold() not in known:
            raise QueryError(f"No paper has the keyword {keyword!r}", known_keywords=sorted(known))
    try:
        second = parse_expression(narrow) if narrow else None
    except KeywordExpressionError as exc:
        raise QueryError(f"The filter is not valid: {exc}") from exc
    if save and save.exists():
        raise QueryError(f"{save} exists already. Choose another name.")
    if save and save.suffix.lower() != ".csv":
        raise QueryError("The list is saved as CSV, so the name has to end with .csv")
    seed_id = find(graph, seed)["id"] if seed else None
    wanted = normalized_text(text) if text else None
    chosen = []
    for paper in graph["papers"]:
        own = {keyword.casefold() for keyword in paper["keywords"]}
        if (any(keyword.casefold() not in own for keyword in keywords)
                or (year_from is not None and (paper["year"] or 0) < year_from)
                or (year_to is not None and (paper["year"] or 9999) > year_to)
                or (level is not None and paper["level"] != level)
                or (new and (paper["seed"] or paper["known"]))
                or (not preprints and paper["publication"] == "preprint")
                or (seed_id and seed_id not in paper["from_seeds"])
                or (unchecked is not None and (paper["status"] == "unchecked") != unchecked)
                or (second and not (second.matches_title(paper["title"]) if title_only
                                    else second.match(paper["title"], paper["abstract"], 0).status == "matched"))
                or (wanted and wanted not in normalized_text(
                    f"{paper['title']} {' '.join(paper['authors'])} {paper['abstract'] or ''}"))):
            continue
        chosen.append(paper)
    chosen = ranked(chosen, sort)
    shown = chosen[:limit] if limit else chosen
    if save:
        save.parent.mkdir(parents=True, exist_ok=True)
        write_papers(save, chosen)
    return {"total": len(chosen), "seeds": sum(paper["seed"] for paper in chosen), "shown": len(shown),
            **({"filter": second.explain(), "title_only": title_only} if second else {}),
            **({"saved": str(save.resolve())} if save else {}), "papers": [card(paper) for paper in shown]}


def _left_out_card(graph: dict, item: dict) -> dict:
    missing = item["missing"]
    return {key: value for key, value in item.items() if key != "missing"} | {
        "missing_groups": None if missing is None else [graph["filter_groups"][number] for number in missing]}


def left_out(graph: dict, which: str = "rejected", *, text=None, year_from=None, year_to=None, limit=20,
             abstracts: dict[str, str] | None = None) -> dict:
    """Papers that the keywords left out, or that could not be checked: most links to the seeds first."""
    wanted = normalized_text(text) if text else None
    listed = [item for item in graph[which] if item["reason"] in {"keywords", "no abstract"}]
    chosen = [item for item in listed
              if (year_from is None or (item["year"] or 0) >= year_from)
              and (year_to is None or (item["year"] or 9999) <= year_to)
              and (not wanted or wanted in normalized_text(f"{item['title'] or ''} {' '.join(item['authors'])}"))]
    return {"total": len(chosen), "shown": min(len(chosen), limit or len(chosen)),
            **({"left_out_by_year": len(graph["rejected"]) - len(listed)} if which == "rejected" else {}),
            "papers": [_left_out_card(graph, item) | ({"abstract": abstracts.get(item["id"])} if abstracts is not None else {})
                       for item in (chosen[:limit] if limit else chosen)]}


def show_left_out(graph: dict, text: str, abstracts: dict[str, str]) -> dict | None:
    """A paper that is not in the graph, but was found and left out."""
    items = [{**item, "versions": [], "doi": item["id"].removeprefix("doi:") if item["id"].startswith("doi:") else None,
              "openalex_id": item["id"].removeprefix("openalex:") if item["id"].startswith("openalex:") else None, "arxiv_id": None}
             for item in [*graph["rejected"], *graph["unchecked"]] if item["title"]]
    try:
        identifier = find({"papers": items}, text)["id"]
    except QueryError as exc:
        if exc.details:
            raise
        return None
    item = next(item for item in [*graph["rejected"], *graph["unchecked"]] if item["id"] == identifier)
    return {"in_graph": False, **_left_out_card(graph, item), "abstract": abstracts.get(identifier)}


def _categories(texts: list[str], kind: str) -> list[tuple[str, object]]:
    result = []
    for text in texts:
        name, equals, filter_text = (part.strip() for part in text.partition("="))
        if not name or not equals:
            raise QueryError(f"Write each {kind} as NAME=FILTER, for example \"LLM=llm, language model\". Got {text!r}")
        if name in (known for known, _ in result):
            raise QueryError(f"Two {kind}s are named {name!r}")
        try:
            result.append((name, parse_expression(filter_text)))
        except KeywordExpressionError as exc:
            raise QueryError(f"The filter of {kind} {name!r} is not valid: {exc}") from exc
    return result


def _category_links(graph: dict, categories: list[tuple[str, set[str]]], limit: int) -> list[dict]:
    """Every pair of the categories, the weakly linked ones first."""
    links = Links(graph)
    by_id = {paper["id"]: paper for paper in graph["papers"]}
    result = []
    for index, (first, first_ids) in enumerate(categories):
        for second, second_ids in categories[index + 1:]:
            pair = links.compare(first_ids, second_ids)
            both = ranked([by_id[key] for key in pair["in_both"]])
            across = sorted(pair["citations"], key=lambda item: (-by_id[item[1]]["cited_in_graph"], item))
            # One example per cited paper first: a single popular paper says little about the whole link.
            examples = {target: (source, target) for source, target in reversed(across)}
            across.sort(key=lambda item: examples[item[1]] != item)
            cut = limit or None
            result.append({
                "first": first, "second": second, "result": pair["result"], "papers_in_both": len(both),
                "citations": len(across), "expected_citations": round(pair["expected"]),
                # Who connects the two, for the pairs where one wants to know.
                "connected_by": {
                    "papers_in_both": [{key: paper[key] for key in ("id", "title", "year")} for paper in both[:cut]],
                    "citations": [{"citing": by_id[source]["title"], "citing_id": source, "cited": by_id[target]["title"],
                                   "cited_id": target} for source, target in across[:cut]],
                } if pair["result"] == "weak" else None,
            })
    return sorted(result, key=lambda item: item["result"] != "weak")


def grid(graph: dict, row_texts: list[str], column_texts: list[str], limit: int = 5) -> dict:
    """Papers per pair of categories. Each category is a keyword filter, and a paper can fit several.

    Rejected papers that fit by title are counted beside it: an empty cell may come from the run's filter.
    """
    table_rows, columns = _categories(row_texts, "row"), _categories(column_texts, "column")

    def names(categories, title, abstract):
        return {name for name, expression in categories if expression.match(title, abstract, 0).status == "matched"}

    kept = [(paper, names(table_rows, paper["title"], paper["abstract"]), names(columns, paper["title"], paper["abstract"]))
            for paper in ranked(graph["papers"])]
    by_keywords = [item for item in graph["rejected"] if item["reason"] == "keywords"]
    left_out = [(names(table_rows, item["title"], None), names(columns, item["title"], None))
                for item in by_keywords if item["title"]]

    def short(papers):
        return [{key: paper[key] for key in ("id", "title", "year", "cited_in_graph", "cited_total", "seed_links", "seed")}
                for paper in (papers[:limit] if limit else papers)]

    cells = []
    for row, _ in table_rows:
        for column, _ in columns or [(None, None)]:
            fitting = [paper for paper, in_rows, in_columns in kept if row in in_rows and (column is None or column in in_columns)]
            cells.append({
                "row": row, "column": column, "papers": len(fitting),
                "rejected_by_title": sum(row in in_rows and (column is None or column in in_columns)
                                         for in_rows, in_columns in left_out),
                "top": short(fitting),
            })
    def members(categories, position):
        return [(name, {entry[0]["id"] for entry in kept if name in entry[position]}) for name, _ in categories]

    outside = [paper for paper, in_rows, in_columns in kept if not in_rows or (columns and not in_columns)]
    followed = [item["citing"] for item in graph["coverage"] if item["seed"] and item["citing"]]
    return {
        "rows": [name for name, _ in table_rows], "columns": [name for name, _ in columns], "cells": cells,
        # Rows with columns need no comparison: the cells count the papers that they share.
        "links": {"rows": _category_links(graph, members(table_rows, 1), limit),
                  "columns": _category_links(graph, members(columns, 2), limit)},
        "papers": len(kept), "in_no_cell": len(outside), "in_no_cell_top": short(outside),
        "judged_by_title_only": sum(not paper["abstract"] for paper, _, _ in kept),
        "rejected_titles_compared": len(left_out), "rejected_without_title": len(by_keywords) - len(left_out),
        "seeds_not_fully_searched": sum(side["note"] not in (None, ALL_MATCHES) for side in followed), "seeds": len(followed),
    }


def show(graph: dict, text: str, limit: int = 20) -> dict:
    paper = find(graph, text)
    by_id = {item["id"]: item for item in graph["papers"]}

    def side(mine: str, other: str) -> dict:
        linked = [by_id[edge[other]] for edge in graph["citations"] if edge[mine] == paper["id"]]
        linked.sort(key=lambda item: (*SORT_KEYS["cited-here"](item), item["title"]))
        return {"total": len(linked), "papers": [
            {"id": item["id"], "title": item["title"], "year": item["year"]} for item in (linked[:limit] if limit else linked)]}

    return {**card(paper), "authors": paper["authors"], "doi": paper["doi"], "abstract": paper["abstract"],
            "cites": side("source", "target"), "cited_by": side("target", "source")}


def path(graph: dict, start: str, end: str) -> dict:
    first, last = find(graph, start), find(graph, end)
    by_id = {item["id"]: item for item in graph["papers"]}
    directed = nx.DiGraph()
    directed.add_nodes_from(by_id)
    directed.add_edges_from((edge["source"], edge["target"]) for edge in graph["citations"])
    try:
        ids = nx.shortest_path(directed.to_undirected(as_view=True), first["id"], last["id"])
    except nx.NetworkXNoPath:
        return {"connected": False, "steps": []}
    steps = []
    for index, identifier in enumerate(ids):
        step = {"id": identifier, "title": by_id[identifier]["title"], "year": by_id[identifier]["year"]}
        if index + 1 < len(ids):
            step["then"] = "cites" if directed.has_edge(identifier, ids[index + 1]) else "is cited by"
        steps.append(step)
    return {"connected": True, "citations_apart": len(ids) - 1, "steps": steps}
