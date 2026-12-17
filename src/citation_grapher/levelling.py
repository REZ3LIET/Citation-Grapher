"""Whether a search keeps finding new papers or comes back to the same ones. Works on saved data only.

The measure is the share of links that lead to a paper found in no other way. In a sample, this share
estimates how likely the next find is a new one (Good and Turing), and it does not depend on the order
of the searched papers.
"""

from __future__ import annotations

from collections import defaultdict


MIN_SEARCHED = 5  # with fewer searched papers the share says little
STILL_NEW, SLOWING = 0.5, 0.2
MIN_COLLECTED = 0.5  # of the citations that the databases know
MAX_UNANSWERED = 0.1  # of the lookups


def _no_result(searched: list[dict], links: int, complete: bool) -> str | None:
    """Why the numbers allow no statement, or None if they do."""
    if not complete:
        return "the search ended before this level was complete"
    if len(searched) < MIN_SEARCHED:
        return f"the citations of fewer than {MIN_SEARCHED} papers were followed"
    sides = [side for row in searched for side in (row["citing"], row["references"]) if side]
    unanswered = sum(side["note"] in ("lookup failed", "no data in the databases") for side in sides)
    if unanswered > len(sides) * MAX_UNANSWERED:
        return f"{unanswered} of {len(sides)} lookups gave no answer"
    # For a long list, what counts is the part that matches the keywords: the rest could not be new here.
    counted = [side.get("matching") or side for side in sides if (side.get("matching") or side)["known"]]
    known = sum(side["known"] for side in counted)
    collected = sum(min(side["collected"], side["known"]) for side in counted)
    if collected < known * MIN_COLLECTED:
        return f"only {collected * 100 // known}% of the known citations were collected"
    return None if links else "no new paper was found"


def levelling(papers: list[dict], citations: list[dict], coverage: list[dict], levels_done: int) -> list[dict]:
    """One entry per searched level, with `result` or the reason why there is none."""
    level_of = {paper["id"]: 0 if paper["seed"] else paper["level"] for paper in papers}
    result = []
    for level in range(1, max((row["level"] for row in coverage), default=-1) + 2):
        searched = [row for row in coverage if level_of[row["id"]] == level - 1]
        ids = {row["id"] for row in searched}
        found_by = defaultdict(set)
        for edge in citations:
            for parent, paper in ((edge["source"], edge["target"]), (edge["target"], edge["source"])):
                if parent in ids and level_of[paper] == level:
                    found_by[paper].add(parent)
        links = sum(map(len, found_by.values()))
        alone = sum(len(parents) == 1 for parents in found_by.values())
        share = alone / links if links else None
        reason = _no_result(searched, links, level <= levels_done)
        result.append({
            "level": level, "searched": len(searched), "new_papers": len(found_by),
            "found_per_paper": round(links / len(searched), 1) if searched else None,
            "found_no_other_way_per_paper": round(alone / len(searched), 1) if searched else None,
            "share_found_no_other_way": None if share is None else round(share, 2),
            "result": None if reason else "still finding many new papers" if share >= STILL_NEW
            else "slowing down" if share >= SLOWING else "levelling off",
            "no_result_because": reason,
        })
    return result
