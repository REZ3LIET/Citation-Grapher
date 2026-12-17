"""`graph.json`: the complete result, and the only file the query commands read."""

from __future__ import annotations

from sqlalchemy import select

from ..core import known
from ..core.runner import loads
from ..core.store import RunStore
from ..levelling import levelling
from ..discovery.versions import possible_duplicates, share_author
from ..models import CitationRecord, PaperRecord, RejectedAbstract
from ..providers.openalex import normalized_text
from ..topics import parse_expression
from ..core.config import Settings
from ..providers.publication import is_preprint_doi, publication
from ..suggest import suggest_words, title_words, typical_words
from ..topics.keywords import usable_abstract
from .layout import assign_layers, place


KIND = "citation-grapher-graph"
FORMAT = 6

DATABASES = {"openalex": "OpenAlex", "semantic_scholar": "Semantic Scholar", "arxiv": "arXiv",
             "source_bibliography": "arXiv", "acl_anthology": "ACL Anthology"}


REJECTED_FOR = {"keyword_mismatch": "keywords", "outside_year_range": "years", "missing_year": "no year"}

ALL_MATCHES = "all that match the keywords"  # the note of a long list that was collected as far as it matters


def _left_out(exclusions: list[dict], papers: list[dict], reasons: dict[str, str]) -> list[dict]:
    """Papers that were left out for one of the reasons, the ones with most links to the seeds first."""
    seeds = {paper["id"] for paper in papers if paper["seed"]}
    kept = {}
    for paper in papers:
        kept.setdefault(normalized_text(paper["title"]), []).extend(paper["authors"])
    result = []
    for item in exclusions:
        if item["reason"] not in reasons:
            continue  # another list, or a seed that could not be used; the status reports those
        if share_author(item.get("authors", []), kept.get(normalized_text(item.get("title") or ""), [])):
            continue  # another version of this paper is in the graph
        parents = {parent for parent, _direction in item.get("links", [])}
        result.append({
            "id": item["value"], "title": item.get("title"), "authors": item.get("authors", []), "year": item.get("year"),
            "url": item.get("url"), "cited_total": item.get("citation_count"), "reason": reasons[item["reason"]],
            "missing": item.get("missing"), "level": item.get("level"), "seed_links": len(parents & seeds), "links": len(parents),
        })
    # Papers that only one keyword group kept out come first: they are the likeliest mistakes.
    result.sort(key=lambda item: (item["reason"] != "keywords", len(item["missing"] or ()) != 1, -item["seed_links"], -item["links"],
                                  -(item["cited_total"] or 0), item["title"] or "", item["id"]))
    return result


def _coverage(attempts: list[dict], papers: list[dict]) -> list[dict]:
    """For every paper that was followed: how much of its citations was collected."""
    by_id = {paper["id"]: paper for paper in papers}
    rows = {}
    for attempt in attempts:
        paper = by_id.get(attempt["parent"])
        if paper is None:
            continue
        row = rows.setdefault(paper["id"], {"id": paper["id"], "title": paper["title"], "seed": paper["seed"],
                                            "level": paper["level"], "citing": None, "references": None,
                                            "databases": None})
        known, collected = attempt.get("known_total"), attempt.get("retrieved") or 0
        if known is None and not collected:  # the backup was asked because OpenAlex knows none, and it does not count
            known = next((item["known_total"] for item in attempt.get("provider_attempts", [])
                          if item.get("known_total") is not None), None)
        matching = attempt.get("matching")
        fallback = attempt.get("fallback_from") and not attempt.get("by_database")
        note = ("lookup failed" if attempt.get("failed") else "no data in the databases" if attempt.get("unsupported")
                else "backup source" if fallback else "cut off" if attempt.get("capped")
                else ALL_MATCHES if matching
                else "none known" if not collected and not known
                else "some entries not identified" if known and collected < known else None)
        row["citing" if attempt["direction"] == "forward" else "references"] = {
            "collected": collected, "known": known, "note": note,
            # For long lists: the papers that also match the keywords, which were asked for separately.
            "matching": {key: matching[key] for key in ("collected", "known")} if matching and matching["known"] is not None else None}
        row["databases"] = attempt.get("by_database") or row["databases"]

    def share(side):
        if side is None:
            return 1.0
        if side["note"] in ("lookup failed", "no data in the databases"):
            return -1.0
        if side["matching"]:
            side = side["matching"] | {"note": side["note"]}
        if side["known"] is None:
            return 0.0 if side["note"] else 1.0
        return side["collected"] / side["known"] if side["known"] else 1.0
    return sorted(rows.values(), key=lambda row: (
        not row["seed"], min(share(row["citing"]), share(row["references"])), row["title"]))


def _publication(record: PaperRecord) -> dict:
    """Older runs saved no venue type, so for them only the DOI of a preprint server says something."""
    saved = loads(record.raw_json, {}).get("publication") or {
        "kind": "preprint" if is_preprint_doi(record.doi) else "unknown", "venue": None}
    if saved["kind"] != "published":  # what the record itself says; runs before format 6 overlooked some of it
        # The type of the source was not saved, so an unknown record is judged by its DOI and link alone.
        better = publication(record.doi, record.venue if saved["kind"] == "preprint" else None, url=record.url)
        saved = better if better["kind"] == "published" else saved
    return {"publication": saved["kind"], "published_in": saved["venue"]}


def rejected_abstracts(store: RunStore) -> dict[str, str]:
    with store.sessions() as session:
        return dict(session.execute(select(RejectedAbstract.canonical_id, RejectedAbstract.abstract)).all())


def build_graph(store: RunStore, status: dict, abstracts: dict[str, str] | None = None) -> dict:
    min_words = Settings().keyword_min_abstract_words
    with store.sessions() as session:
        records = session.scalars(
            select(PaperRecord).where(PaperRecord.run_id == store.run_id).order_by(PaperRecord.canonical_id)
        ).all()
        edges = session.scalars(
            select(CitationRecord).where(CitationRecord.run_id == store.run_id).order_by(
                CitationRecord.citing_paper_id, CitationRecord.cited_paper_id)
        ).all()
        run = store.run(session)
        exclusions, coverage = loads(run.exclusions_json, []), loads(run.coverage_json, {})
    expression = parse_expression(status["settings"]["keywords"]) if status["settings"]["keywords"] else None
    seeds = {record.canonical_id for record in records if record.is_seed}
    seed_links = {record.canonical_id: set() for record in records}
    for edge in edges:
        for paper, other in ((edge.citing_paper_id, edge.cited_paper_id), (edge.cited_paper_id, edge.citing_paper_id)):
            if other in seeds:
                seed_links[paper].add(other)
    papers, unpaired = [], 0
    for record in records:
        provenance = loads(record.provenance_json, {})
        unpaired += ("links" not in provenance and len(provenance.get("parents", [])) > 1
                     and len(provenance.get("directions", [])) > 1)
        title = expression.match(record.title, None, 0) if expression else None
        papers.append({
            "id": record.canonical_id, "title": record.title, "authors": loads(record.authors_json, []),
            "year": record.year, "venue": record.venue, "abstract": record.abstract,
            "doi": record.doi, "arxiv_id": record.arxiv_id, "openalex_id": record.openalex_id, "url": record.url,
            "versions": [{key: version.get(key) for key in ("canonical_id", "openalex_id", "doi", "arxiv_id", "url")}
                         for version in loads(record.raw_json, {}).get("merged_versions", [])],
            **_publication(record), "seed": record.is_seed, "level": record.depth,
            "status": record.classification_status,  # seed, matched, unchecked or unfiltered
            # What the keywords were compared with. None for seeds and unchecked papers.
            "checked_by": None if record.classification_status != "matched"
            else "title and abstract" if usable_abstract(record.abstract, min_words) else "title",
            "keywords": loads(record.topics_json, []),
            "title_keywords": title.matched_terms if title else [],
            "title_matches": title is not None and title.status == "matched",
            "seed_links": len(seed_links[record.canonical_id]),  # seeds it cites or is cited by
            "directions": provenance.get("directions", []),
            "from_seeds": [item for item in provenance.get("frontiers", []) if item != record.canonical_id],
            "cited_total": record.provider_citation_count,
            "references_known": bool(loads(record.raw_json, {}).get("referenced_works")),
            "cited_in_graph": record.internal_in_count, "cites_in_graph": record.internal_out_count,
        })
    citations, used = [], set()
    for edge in edges:
        provenance = loads(edge.provenance_json, {})
        # Runs of older versions have one "provider" for citations between kept papers.
        databases = provenance.get("providers") or [name for name in (provenance.get("provider"),) if name]
        used.update(databases)
        citations.append({"source": edge.citing_paper_id, "target": edge.cited_paper_id, "reported_by": databases})
    own_list = known.mark(papers, known.load(store.run_dir))
    layers = assign_layers(papers, citations)
    positions, headings = place(papers, layers)
    for paper in papers:
        paper["layer"] = layers[paper["id"]]
        paper["x"], paper["y"] = positions[paper["id"]]
    skip = {"files", "folder", "next", "progress"}
    if unpaired:
        status = {**status, "incomplete_because": [*status["incomplete_because"], {
            "reason": "older_version_directions", "count": unpaired,
            "meaning": "This run was made by an older version that could reverse some citations. Run the search again."}]}
    left_out = _left_out(exclusions, papers, REJECTED_FOR)
    unchecked = _left_out(exclusions, papers, {"no_abstract": "no abstract"})
    if expression:
        typical = typical_words([paper["title"] for paper in papers if paper["status"] == "matched"],
                                [item["title"] for item in left_out if item["title"] and item["missing"]])
        for item in unchecked:
            lacking = expression.missing_groups(item["title"], None)
            item["title_groups"] = [number for number in range(len(expression.group_labels)) if number not in lacking]
            item["words_like_matches"] = title_words(item["title"], typical)
        unchecked.sort(key=lambda item: (-len(item["title_groups"]), -len(item["words_like_matches"]), -item["seed_links"]))
    known.why_missing(own_list, [*left_out, *unchecked])
    followed = _coverage(coverage.get("retrieval_attempts", []), papers)
    return {
        "kind": KIND, "format": FORMAT,
        "note": "Each citation points from the citing paper (source) to the cited paper (target).",
        "run": {key: value for key, value in status.items() if key not in skip},
        "databases": sorted({DATABASES[name] for name in used if name in DATABASES}) or ["OpenAlex"],
        "layers": headings, "papers": papers, "citations": citations,
        "rejected": left_out,
        "suggested_words": suggest_words(expression, left_out, abstracts or {}) if expression else [],
        "filter_groups": expression.group_labels if expression else [],  # "missing" has numbers of these
        "unchecked": unchecked, "coverage": followed,
        "levelling": levelling(papers, citations, followed, status["levels_done"]),
        "your_list": own_list,
        "possible_duplicates": possible_duplicates(papers, (abstracts or {}).values()),
    }
