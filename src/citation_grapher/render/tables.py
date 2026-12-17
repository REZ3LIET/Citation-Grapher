"""Spreadsheet files. The numbers people sort by come first, the long text last."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..exports.writer import safe_cell, write_atomic
from ..ranking import ranked


def _cell(value):
    if value is None:
        return ""  # unknown is not zero
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        value = "; ".join(map(str, value))
    return safe_cell(value)


def _write(path: Path, columns: list[str], rows: list[list]) -> None:
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerows([columns, *[[_cell(value) for value in row] for row in rows]])
    write_atomic(path, text.getvalue())


def _databases(value: dict | None) -> list:
    if value is None:
        return [None] * 5
    return [value["openalex"]["collected"], value["semantic_scholar"]["collected"], value["both"],
            value["only_openalex"], value["only_semantic_scholar"]]


PAPER_COLUMNS = [
    "title", "authors", "year", "citations_total", "citations_in_graph", "seed_links", "you_have_it", "is_seed", "level",
    "status", "keywords", "title_keywords", "title_matches_filter", "publication", "published_in", "venue", "doi", "url", "paper_id",
    "other_versions", "cites_in_graph", "directions", "reached_from_seeds", "abstract",
]


def write_papers(path: Path, papers: list[dict]) -> None:
    _write(path, PAPER_COLUMNS, [[
        paper["title"], paper["authors"], paper["year"], paper["cited_total"], paper["cited_in_graph"],
        paper["seed_links"], paper["known"], paper["seed"], paper["level"], paper["status"], paper["keywords"],
        paper["title_keywords"], paper["title_matches"], paper["publication"], paper["published_in"], paper["venue"], paper["doi"],
        paper["url"], paper["id"], [version["canonical_id"] for version in paper["versions"]], paper["cites_in_graph"],
        paper["directions"], paper["from_seeds"], paper["abstract"],
    ] for paper in papers])


def write_tables(run_dir: Path, graph: dict) -> None:
    missing = (graph["your_list"] or {}).get("missing_why")
    if missing:
        _write(run_dir / "not_in_graph.csv", ["your_paper", "found_but_left_out_because"],
               [[item["entry"], item["left_out_because"]] for item in missing])
    else:
        (run_dir / "not_in_graph.csv").unlink(missing_ok=True)
    write_papers(run_dir / "papers.csv", ranked(graph["papers"]))
    for name in ("unchecked", "rejected"):
        _write(run_dir / f"{name}.csv", [
            "title", "authors", "year", "citations_total", "seed_links", "links", "reason", "missing_keyword_groups", "level",
            "url", "paper_id",
        ], [[
            item["title"], item["authors"], item["year"], item["cited_total"], item["seed_links"], item["links"],
            item["reason"], [graph["filter_groups"][number] for number in item["missing"] or ()], item["level"], item["url"],
            item["id"],
        ] for item in graph[name]])
    _write(run_dir / "coverage.csv", [
        "title", "paper_id", "is_seed", "level", "citing_papers_collected", "citing_papers_known", "citing_papers_note",
        "citing_matches_collected", "citing_matches_known",
        "references_collected", "references_known", "references_note",
        "citing_openalex", "citing_semantic_scholar", "citing_in_both", "citing_only_openalex", "citing_only_semantic_scholar",
    ], [[
        item["title"], item["id"], item["seed"], item["level"],
        *(item["citing"][key] if item["citing"] else None for key in ("collected", "known", "note")),
        *(((item["citing"] or {}).get("matching") or {}).get(key) for key in ("collected", "known")),
        *(item["references"][key] if item["references"] else None for key in ("collected", "known", "note")),
        *_databases(item["databases"]),
    ] for item in graph["coverage"]])
