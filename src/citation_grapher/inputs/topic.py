"""Suggest starting papers for a topic that is written as a keyword filter. The user chooses among them."""

from __future__ import annotations

import httpx

from ..core.config import Settings
from ..discovery.versions import KnownPapers, merge_version
from ..providers import ProviderRateLimited, Work
from ..topics import KeywordExpression
from ..topics.keywords import search_text
from .resolver import InputResolver, _card, _seed_id


SHOWN = {"well cited": 6, "recent": 5, "review": 4}
REVIEW = '("survey" OR "review" OR "overview")'
FEW = 3  # with fewer titles that fit, abstracts are searched, too


class TopicError(Exception):
    """No suggestions are possible, with the reason."""


def suggest_papers(expression: KeywordExpression, years: tuple[int, int], settings: Settings, fresh: bool = False) -> dict:
    """Papers about the topic: the best cited of any year, the best cited of `years`, and reviews."""
    search = search_text(expression)
    if search is None:
        raise TopicError("OpenAlex cannot search for this filter. A term with * needs at least three letters before it.")
    in_years = f"publication_year:{years[0]}-{years[1]}"
    title, anywhere = f"title.search.exact:{search}", f"title_and_abstract.search.exact:{search}"
    questions = {"well cited": ([title], [anywhere]), "recent": ([title, in_years], [anywhere, in_years]),
                 "review": ([anywhere, f"title.search.exact:{REVIEW}"],)}
    resolver = InputResolver(settings, fresh=fresh)
    known, chosen, why = KnownPapers(), {}, {}
    problems = []
    try:
        for reason, attempts in questions.items():
            found: list[Work] = []
            for filters in attempts:
                try:
                    found = resolver.client.search_works(filters, 25, resolver._consume)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 400:
                        raise TopicError("OpenAlex refuses this filter. Try fewer or simpler terms.") from exc
                    problems.append(reason)
                    break
                except (httpx.HTTPError, ProviderRateLimited):
                    problems.append(reason)
                    break
                found = [work for work in found if expression.match(work.title, work.abstract).status != "rejected"]
                if len(found) >= FEW:
                    break
            if reason == "review":  # a review of the topic itself says so in its title
                found.sort(key=lambda work: not expression.matches_title(work.title))
            new = 0
            for work in found:
                same = known.find(work)
                if same:
                    merge_version(chosen[same], work)
                    why[same] = [*why[same], *([reason] if reason not in why[same] else [])]
                elif new < SHOWN[reason]:
                    new += 1
                    known.add(work)
                    chosen[work.canonical_id], why[work.canonical_id] = work, [reason]
    finally:
        resolver.close()
    if not chosen and problems:
        raise TopicError("OpenAlex does not answer now, or today's allowance is used up")
    papers = []
    for identifier, work in chosen.items():
        card = _card(work, _seed_id(work))
        card.pop("abstract", None)
        papers.append({**card, "why": why[identifier], "title_matches": expression.matches_title(work.title),
                       "publication": (work.raw.get("publication") or {}).get("kind", "unknown")})
    return {"papers": papers, "not_answered": problems, "searches": resolver.requests}
