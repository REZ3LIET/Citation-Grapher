"""Answer questions from a saved graph.json. No network, no database."""

from __future__ import annotations

import json
import re
from pathlib import Path

import networkx as nx

from .providers.openalex import normalized_text
from .render.graph_json import FORMAT, KIND


SORT_KEYS = {
    "cited-here": lambda paper: (-paper["cited_in_graph"], -(paper["cited_total"] or 0)),
    "cited-total": lambda paper: (-(paper["cited_total"] or 0),),
    "newest": lambda paper: (-(paper["year"] or 0), -paper["cited_in_graph"]),
    "oldest": lambda paper: (paper["year"] or 9999, -paper["cited_in_graph"]),
    "title": lambda paper: (),
}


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
        raise QueryError(f"{path} was written by another version. Run `citation-grapher render` to rebuild it.")
    return graph


def card(paper: dict) -> dict:
    return {key: paper[key] for key in (
        "id", "title", "authors", "year", "venue", "url", "seed", "level", "status", "keywords",
        "cited_in_graph", "cites_in_graph", "cited_total")} | {"authors": paper["authors"][:4]}


def find(graph: dict, text: str) -> dict:
    """The one paper meant by an ID, URL, title or distinctive part of a title."""
    value = text.strip()
    bare = re.sub(r"^https?://(?:dx\.)?(?:www\.)?(?:doi\.org|openalex\.org|arxiv\.org/(?:abs|pdf))/|^(?:doi|arxiv|openalex):\s*",
                  "", value, flags=re.I).lower().rstrip("/")
    bare_arxiv = re.sub(r"(v\d+)?(\.pdf)?$", "", bare)
    for paper in graph["papers"]:
        names = {str(paper[key]).lower() for key in ("id", "doi", "openalex_id", "url") if paper[key]}
        if value.lower() in names or bare in names or (paper["arxiv_id"] and paper["arxiv_id"].lower() == bare_arxiv):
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
           seed=None, unchecked=None, sort="cited-here", limit=20) -> dict:
    known = {keyword.casefold() for paper in graph["papers"] for keyword in paper["keywords"]}
    for keyword in keywords:
        if keyword.casefold() not in known:
            raise QueryError(f"No paper has the keyword {keyword!r}", known_keywords=sorted(known))
    seed_id = find(graph, seed)["id"] if seed else None
    wanted = normalized_text(text) if text else None
    chosen = []
    for paper in graph["papers"]:
        own = {keyword.casefold() for keyword in paper["keywords"]}
        if (any(keyword.casefold() not in own for keyword in keywords)
                or (year_from is not None and (paper["year"] or 0) < year_from)
                or (year_to is not None and (paper["year"] or 9999) > year_to)
                or (level is not None and paper["level"] != level)
                or (seed_id and seed_id not in paper["from_seeds"])
                or (unchecked is not None and (paper["status"] == "unchecked") != unchecked)
                or (wanted and wanted not in normalized_text(
                    f"{paper['title']} {' '.join(paper['authors'])} {paper['abstract'] or ''}"))):
            continue
        chosen.append(paper)
    chosen.sort(key=lambda paper: (*SORT_KEYS[sort](paper), paper["title"], paper["id"]))
    shown = chosen[:limit] if limit else chosen
    return {"total": len(chosen), "shown": len(shown), "papers": [card(paper) for paper in shown]}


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
