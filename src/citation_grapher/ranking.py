"""The orders in which papers can be listed. Each key is a separate, visible signal; there is no combined score."""

def _unchecked(paper: dict) -> bool:
    """Papers that were never compared with the keywords come last in the orders that are about relevance."""
    return paper["status"] == "unchecked"


SORT_KEYS = {
    "seed-links": lambda paper: (_unchecked(paper), -paper["seed_links"], -len(paper["title_keywords"]), -paper["cited_in_graph"],
                                 -(paper["cited_total"] or 0)),
    "keyword-match": lambda paper: (_unchecked(paper), not paper["title_matches"], -len(paper["title_keywords"]), -len(paper["keywords"]),
                                    -paper["seed_links"], -paper["cited_in_graph"]),
    "cited-here": lambda paper: (-paper["cited_in_graph"], -(paper["cited_total"] or 0)),
    "cited-total": lambda paper: (-(paper["cited_total"] or 0),),
    "newest": lambda paper: (-(paper["year"] or 0), -paper["seed_links"], -paper["cited_in_graph"]),
    "oldest": lambda paper: (paper["year"] or 9999, -paper["seed_links"], -paper["cited_in_graph"]),
    "title": lambda paper: (),
}
DEFAULT_SORT = "seed-links"


def ranked(papers: list[dict], sort: str = DEFAULT_SORT) -> list[dict]:
    return sorted(papers, key=lambda paper: (*SORT_KEYS[sort](paper), paper["title"], paper["id"]))
