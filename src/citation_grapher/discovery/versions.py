"""Recognize the same paper under another ID, such as a preprint and its published version."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from difflib import SequenceMatcher

from ..providers import Work
from ..providers.openalex import normalized_text


# Titles that one author can use for several different texts.
GENERIC_TITLES = {"", "untitled", "editorial", "introduction", "preface", "foreword", "correction",
                  "corrigendum", "erratum", "abstract", "discussion", "conclusion", "summary", "book review"}
SIMILAR_TITLE = 0.8


def author_keys(authors: Iterable[str]) -> set[frozenset[str]]:
    """Names without word order, so "Wang, Zixin" equals "Zixin Wang"."""
    return {frozenset(words) for author in authors if (words := normalized_text(author).split())}


class KnownPapers:
    """Finds the paper that a work belongs to: by any of its IDs, or by the same title and a shared author."""

    def __init__(self):
        self._ids: dict[str, str] = {}
        self._titles: dict[str, list[tuple[str, set]]] = defaultdict(list)

    def add(self, work: Work) -> None:
        self._ids[work.canonical_id] = work.canonical_id
        for version in work.versions:
            self._ids[version["canonical_id"]] = work.canonical_id
        title = normalized_text(work.title)
        if title not in GENERIC_TITLES:
            self._titles[title].append((work.canonical_id, author_keys(work.authors)))

    def find(self, work: Work) -> str | None:
        if work.canonical_id in self._ids:
            return self._ids[work.canonical_id]
        authors = author_keys(work.authors)
        return next((identifier for identifier, known in self._titles.get(normalized_text(work.title), ())
                     if authors & known), None)


def same_paper(first: Work, second: Work) -> bool:
    known = KnownPapers()
    known.add(first)
    return known.find(second) is not None


def merge_version(work: Work, other: Work) -> bool:
    """Add another version to a work, which keeps its own ID. False if this version was already there."""
    if other.canonical_id in {work.canonical_id, *(version["canonical_id"] for version in work.versions)}:
        return False
    work.raw = {**work.raw, "merged_versions": [*work.versions, {
        "canonical_id": other.canonical_id, "openalex_id": other.openalex_id, "doi": other.doi,
        "arxiv_id": other.arxiv_id, "url": other.url, "year": other.year, "venue": other.venue,
        "citation_count": other.citation_count,
    }]}
    published = other.raw.get("publication")
    if published and published["kind"] == "published" and (work.raw.get("publication") or {}).get("kind") != "published":
        work.raw["publication"] = published
    for name in ("openalex_id", "doi", "arxiv_id", "url", "venue"):
        if getattr(work, name) is None:
            setattr(work, name, getattr(other, name))
    work.referenced_works = list(dict.fromkeys([*work.referenced_works, *other.referenced_works]))
    # The highest count, not the sum: one paper may cite both versions.
    counts = [count for count in (work.citation_count, other.citation_count) if count is not None]
    work.citation_count = max(counts, default=None)
    return True


def possible_duplicates(papers: list[dict]) -> list[list[str]]:
    """Pairs with a shared author and nearly the same title. They are reported, never merged."""
    by_author = defaultdict(set)
    titles = [normalized_text(paper["title"]) for paper in papers]
    for index, paper in enumerate(papers):
        for author in author_keys(paper["authors"]):
            by_author[author].add(index)
    pairs = {(first, second) for group in by_author.values() for first in group for second in group if first < second}
    result = []
    for first, second in sorted(pairs):
        if titles[first] in GENERIC_TITLES or titles[second] in GENERIC_TITLES:
            continue
        matcher = SequenceMatcher(None, titles[first], titles[second], autojunk=False)
        if matcher.real_quick_ratio() >= SIMILAR_TITLE and matcher.quick_ratio() >= SIMILAR_TITLE \
                and matcher.ratio() >= SIMILAR_TITLE:
            result.append([papers[first]["id"], papers[second]["id"]])
    return result
