"""Try a keyword filter on papers that should pass it, before a search is made with it."""

from __future__ import annotations

from .topics import KeywordExpression
from .topics.keywords import usable_abstract


NAMED = 20  # papers listed per outcome


def try_filter(expression: KeywordExpression, papers: list[dict], min_words: int) -> dict:
    """How many papers pass, and which group of the filter stops the others. Papers need a title and an abstract."""
    passed, failed, untested = [], [], []
    for paper in papers:
        if usable_abstract(paper.get("abstract"), min_words):
            missing = expression.missing_groups(paper["title"], paper["abstract"])
            (failed if missing else passed).append((paper, missing))
        elif expression.matches_title(paper["title"]):
            passed.append((paper, []))
        else:
            untested.append(paper)
    failed.sort(key=lambda item: len(item[1]))
    return {
        "tested": len(passed) + len(failed), "pass": len(passed), "fail": len(failed),
        "no_abstract": len(untested),
        "groups": [{
            "group": label,
            "stops": sum(number in missing for _, missing in failed),
            "stops_alone": sum(missing == [number] for _, missing in failed),
        } for number, label in enumerate(expression.group_labels)],
        "failed": [{"title": paper["title"], "missing": [expression.group_labels[number] for number in missing]}
                   for paper, missing in failed[:NAMED]],
        "not_tested": [paper["title"] for paper in untested[:NAMED]],
    }
