"""Papers that cite another paper: the long lists in OpenAlex, and for seeds also those of Semantic Scholar."""

from __future__ import annotations

from ..providers import ProviderBudgetExceeded, Work
from ..topics import KeywordExpression
from ..topics.keywords import search_text
from .versions import KnownPapers


# This many ordinary pages cost as much as one page of a keyword search, and they leave nothing out.
ORDINARY_PAGES_PER_SEARCH = 10


def _lookup_id(work: Work) -> str | None:
    if work.arxiv_id:
        return f"arxiv:{work.arxiv_id}"
    return f"https://doi.org/{work.doi}" if work.doi else None


def _reported_by(work: Work, *databases: str) -> None:
    # A new dictionary, because the same record may be in use for another seed.
    work.raw = {**work.raw, "reported_by": sorted({*work.raw.get("reported_by", []), *databases})}


class _Collected:
    """The combined list, where a paper can be found under any of its IDs or by title and author."""

    def __init__(self, works: list[Work]):
        self.works: dict[str, Work] = {}
        self.by_arxiv: dict[str, Work] = {}
        self.known = KnownPapers()
        for work in works:
            self.add(work)

    def add(self, work: Work) -> None:
        self.works[work.canonical_id] = work
        self.known.add(work)
        if work.arxiv_id:
            self.by_arxiv[work.arxiv_id.lower()] = work

    def find(self, work: Work) -> Work | None:
        if work.arxiv_id and work.arxiv_id.lower() in self.by_arxiv:
            return self.by_arxiv[work.arxiv_id.lower()]
        same = self.known.find(work)
        return self.works[same] if same else None


def _confirm(own: Work, other: Work) -> None:
    """Semantic Scholar lists a paper that is already there. The OpenAlex record stays, and only gains what it lacks."""
    _reported_by(own, "semantic_scholar")
    own.abstract = own.abstract or other.abstract
    own.arxiv_id = own.arxiv_id or other.arxiv_id


def citing(
    provider, work: Work, min_year: int, max_year: int, max_pages: int, limit: int, consume_request,
    expression: KeywordExpression | None = None, matching_pages: int = 0,
) -> tuple[list[Work], dict]:
    """provider.forward(), and if that list is cut off, the rest of it, or else all papers of it that match the keywords.

    report["matching"] says how many of those there are, if they were asked for.
    """
    found, report = provider.forward(work, min_year, max_year, max_pages, limit, consume_request)
    known, read = report.get("known_total"), report.get("pages")
    if (not expression or not matching_pages or report.get("provider") != "openalex" or not report.get("capped")
            or report.get("reason") == "later_page_failed" or not known or not read or len(found) != read * 100):
        return found, report
    last = -(-known // 100)
    if last - read <= ORDINARY_PAGES_PER_SEARCH:
        more, extra = provider.more_citing(work, min_year, max_year, range(read + 1, last + 1), None, consume_request)
    else:
        search = search_text(expression)
        if search is None:
            report["matching"] = {"known": None, "collected": 0, "complete": False, "reason": "filter_refused"}
            return found, report
        more, extra = provider.more_citing(work, min_year, max_year, range(1, matching_pages + 1), search, consume_request)
        report["matching"] = {"known": extra["known_total"], "collected": len(more), "complete": extra["complete"],
                              "reason": extra["reason"]}
    there = {paper.canonical_id for paper in found}
    for paper in more:
        if paper.canonical_id not in there:
            there.add(paper.canonical_id)
            found.append(paper)
    report.update({"retrieved": len(found), "pages": read + extra["pages"], "capped": not extra["complete"],
                   "reason": None if extra["complete"] else extra["reason"] or "page_or_candidate_budget"})
    return found, report


def citing_from_both(
    provider, work: Work, min_year: int, max_year: int, max_pages: int, limit: int, consume_request,
    expression: KeywordExpression | None = None, matching_pages: int = 0,
) -> tuple[list[Work], dict]:
    """Like citing(), and every paper says in raw["reported_by"] which databases list the citation.

    The OpenAlex papers come first. Of the papers that only Semantic Scholar lists, those that may match the
    keywords are added, up to the number of matching pages, and the best cited of the others up to the limit.
    """
    found, report = citing(provider, work, min_year, max_year, max_pages, limit, consume_request, expression, matching_pages)
    if not found:
        return found, report
    if report.get("fallback_from"):  # forward() got nothing from OpenAlex and has asked Semantic Scholar already
        first, second = report["provider_attempts"]
        if first.get("failed"):
            return found, report  # there is nothing to compare with, and OpenAlex would not answer now either
        listed, found = found, []
        report = {**report, "known_total": first.get("known_total") or 0, "capped": False, "reason": None}
    else:
        for paper in found:
            _reported_by(paper, "openalex")
        try:
            listed, second = provider.semantic_scholar_citing(work, max(max_pages, matching_pages), consume_request)
        except ProviderBudgetExceeded:
            listed, second = [], {"provider": "semantic_scholar", "retrieved": 0, "failed": True, "reason": "run_request_budget"}
        report["provider_attempts"] = [*report.get("provider_attempts", []), second]
    if second.get("unsupported"):
        return found, report
    if not listed and second.get("failed"):
        report["second_source_incomplete"] = second.get("reason")
        return found, report

    collected = _Collected(found)
    only_second = []
    for paper in listed:
        own = collected.find(paper)
        if own:
            _confirm(own, paper)
        elif paper.year is None or min_year <= paper.year <= max_year:
            only_second.append(paper)
    wanted = {id(paper) for paper in only_second
              if expression and matching_pages and expression.match(paper.title, paper.abstract).status != "rejected"}
    only_second.sort(key=lambda paper: (id(paper) not in wanted, -(paper.citation_count or 0), -(paper.year or 0), paper.canonical_id))
    room = max(0, limit - (len(found) if not matching_pages else min(len(found), max_pages * 100)))
    chosen = only_second[:max(room, min(len(wanted), matching_pages * 100))]
    # OpenAlex may know these papers, too: it gives their reference lists and their usual IDs.
    records, lookup_failed = provider.lookup_many(
        [identifier for paper in chosen if (identifier := _lookup_id(paper))], consume_request)
    added = []
    for paper in chosen:
        record = records.get(_lookup_id(paper))
        own = collected.find(record) if record else collected.find(paper)
        if own:
            _confirm(own, paper)
            continue
        if record:
            if set(record.referenced_works) & set(work.openalex_ids):
                _reported_by(record, "openalex")  # it was only beyond the pages that were read
            _confirm(record, paper)
            paper = record
        else:
            _reported_by(paper, "semantic_scholar")
        if paper.canonical_id == work.canonical_id:
            continue
        collected.add(paper)
        added.append(paper)

    in_years = [paper for paper in [*found, *added] if paper.year is not None and min_year <= paper.year <= max_year]
    sources = [set(paper.raw["reported_by"]) for paper in in_years]
    only_there = sum(item == {"semantic_scholar"} for item in sources)
    openalex_known = report.get("known_total")
    complete = not second.get("capped")
    report["by_database"] = {
        "openalex": {"collected": len(found), "known": openalex_known},
        "semantic_scholar": {"collected": len(listed), "complete": complete},
        "both": sum(len(item) == 2 for item in sources),
        # When a list was cut off, a paper missing from it says nothing.
        "only_openalex": sum(item == {"openalex"} for item in sources) if complete else None,
        "only_semantic_scholar": only_there,
    }
    report["retrieved"] = len(in_years)
    # OpenAlex's own total can be behind its reference lists.
    report["known_total"] = None if openalex_known is None else max(openalex_known + only_there, len(in_years))
    report["capped"] = bool(report.get("capped") or not complete or (
        len(chosen) < (len(wanted) if matching_pages and expression else len(only_second))))
    if report.get("matching"):
        extra = sum(paper.raw["reported_by"] == ["semantic_scholar"] and expression.match(paper.title, paper.abstract).status == "matched"
                    for paper in added)
        report["matching"]["collected"] += extra
        if report["matching"]["known"] is not None:
            report["matching"]["known"] += extra
    if report["capped"]:
        report["reason"] = report.get("reason") or "page_or_candidate_budget"
    if lookup_failed or second.get("failed"):
        report["second_source_incomplete"] = second.get("reason") or "openalex_lookup_failed"
    return [*found, *added], report
