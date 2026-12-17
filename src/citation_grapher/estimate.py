"""What a search will cost, before it starts.

For the first level the search's own first questions are asked. Their answers are saved and reused, so they
cost nothing extra if the search follows within a day. Deeper levels follow papers that are not known before the
level above is done, so they can be estimated only for a finished level, from the totals saved with its papers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .core.config import Settings
from .discovery.combine import ORDINARY_PAGES_PER_SEARCH
from .providers import Work
from .providers.openalex import SEMANTIC_SCHOLAR_PAGE
from .topics import KeywordExpression
from .topics.keywords import search_text

# OpenAlex's prices in December 2026. A key has a larger allowance, but the same prices.
LIST_USD, SEARCH_USD = 0.0001, 0.001


@dataclass
class Cost:
    lists: int = 0  # OpenAlex requests for records and lists
    searches: int = 0  # OpenAlex requests with keywords
    free: int = 0  # requests to Semantic Scholar and arXiv
    long_lists: list[dict] = field(default_factory=list)

    @property
    def dollars(self) -> float:
        return round(self.lists * LIST_USD + self.searches * SEARCH_USD, 4)

    @property
    def requests(self) -> int:
        return self.lists + self.searches + self.free

    def as_dict(self) -> dict:
        return {"requests": self.requests, "usd": self.dollars, "searches": self.searches, "free_requests": self.free}


def _pages(number: int | None) -> int:
    return max(1, math.ceil((number or 0) / 100))


def _references(work: Work, settings: Settings) -> int:
    return _pages(min(len(work.referenced_works), settings.max_candidates_per_parent_direction)) if work.referenced_works else 0


def _citing(cost: Cost, known: int, settings: Settings, matching_pages: int, searchable: bool, matches: int | None = None) -> None:
    """The questions about one paper's citing papers. Without `matches` the most that can be asked is counted."""
    pages, usual = _pages(known), settings.max_pages_per_query
    cost.lists += min(pages, usual)
    if pages <= usual or not matching_pages:
        return
    if pages - usual <= ORDINARY_PAGES_PER_SEARCH:
        cost.lists += pages - usual
    elif searchable:
        cost.searches += matching_pages if matches is None else min(_pages(matches), matching_pages)


def first_level(client, works: list[Work], expression: KeywordExpression, years: tuple[int, int], direction: str,
                settings: Settings) -> tuple[Cost, Cost]:
    """The whole first level, and the part of it that was asked just now."""
    spent = Cost()

    def ask_list() -> None:
        spent.lists += 1

    def ask_search() -> None:
        spent.searches += 1

    cost = Cost(lists=1, free=3)  # looking up the seeds; missing abstracts and venues at the end
    search = search_text(expression)
    for work in works:
        if direction != "forward":
            cost.lists += _references(work, settings)
            cost.free += not work.referenced_works
        if direction == "backward":
            continue
        known = matches = 0
        if work.openalex_ids:
            _, known, _, _ = client._citing_pages(work, *years, range(1, 2), settings.max_candidates_per_parent_direction, 100,
                                                  None, True, ask_list)
            known = known or 0
            if search and _pages(known) - settings.max_pages_per_query > ORDINARY_PAGES_PER_SEARCH:
                _, report = client.more_citing(work, *years, range(1, 2), search, ask_search)
                matches = report["known_total"] or 0
                cost.long_lists.append({"title": work.title, "citing_papers": known, "match_the_keywords": matches})
        _citing(cost, known, settings, settings.matching_pages_per_seed, bool(search), matches)
        if work.doi or work.arxiv_id:
            cost.free += min(_pages(known / (SEMANTIC_SCHOLAR_PAGE / 100)), settings.matching_pages_per_seed)
            cost.lists += 1 if known else 0  # records of the papers that only the second database lists
    return cost, spent


def next_level(works: list[Work], expression: KeywordExpression | None, direction: str, settings: Settings) -> Cost:
    """An upper limit, because the saved totals are of all years."""
    cost = Cost(free=3)
    search = search_text(expression) if expression else None
    for work in works:
        if direction != "forward":
            cost.lists += _references(work, settings)
            cost.free += not work.referenced_works
        if direction != "backward":
            _citing(cost, work.citation_count or 0, settings, settings.matching_pages_per_paper, bool(search))
            cost.free += not work.citation_count
    return cost
