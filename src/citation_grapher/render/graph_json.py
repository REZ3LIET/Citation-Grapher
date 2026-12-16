"""`graph.json`: the complete result, and the only file the query commands read."""

from __future__ import annotations

from sqlalchemy import select

from ..core.runner import loads
from ..core.store import RunStore
from ..models import CitationRecord, PaperRecord
from .layout import assign_layers, place


KIND = "citation-grapher-graph"
FORMAT = 1


def build_graph(store: RunStore, status: dict) -> dict:
    with store.sessions() as session:
        records = session.scalars(
            select(PaperRecord).where(PaperRecord.run_id == store.run_id).order_by(PaperRecord.canonical_id)
        ).all()
        edges = session.scalars(
            select(CitationRecord).where(CitationRecord.run_id == store.run_id).order_by(
                CitationRecord.citing_paper_id, CitationRecord.cited_paper_id)
        ).all()
    papers = []
    for record in records:
        provenance = loads(record.provenance_json, {})
        papers.append({
            "id": record.canonical_id, "title": record.title, "authors": loads(record.authors_json, []),
            "year": record.year, "venue": record.venue, "abstract": record.abstract,
            "doi": record.doi, "arxiv_id": record.arxiv_id, "openalex_id": record.openalex_id, "url": record.url,
            "seed": record.is_seed, "level": record.depth,
            "status": record.classification_status,  # seed, matched, unchecked or unfiltered
            "keywords": loads(record.topics_json, []),
            "directions": provenance.get("directions", []),
            "from_seeds": [item for item in provenance.get("frontiers", []) if item != record.canonical_id],
            "cited_total": record.provider_citation_count,
            "cited_in_graph": record.internal_in_count, "cites_in_graph": record.internal_out_count,
        })
    citations = [{"source": edge.citing_paper_id, "target": edge.cited_paper_id} for edge in edges]
    layers = assign_layers(papers, citations)
    positions, headings = place(papers, layers)
    for paper in papers:
        paper["layer"] = layers[paper["id"]]
        paper["x"], paper["y"] = positions[paper["id"]]
    skip = {"files", "folder", "next", "progress"}
    return {
        "kind": KIND, "format": FORMAT,
        "note": "Each citation points from the citing paper (source) to the cited paper (target).",
        "run": {key: value for key, value in status.items() if key not in skip},
        "layers": headings, "papers": papers, "citations": citations,
    }
