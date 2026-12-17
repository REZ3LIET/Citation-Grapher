"""Recognize the same paper under another ID, such as a preprint and its published version."""

from __future__ import annotations

import math
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from difflib import SequenceMatcher

from ..providers import Work
from ..providers.openalex import normalized_text
from ..providers.publication import without_version
from ..topics.keywords import normalize_text


# Titles that one author can use for several different texts.
GENERIC_TITLES = {"", "untitled", "editorial", "introduction", "preface", "foreword", "correction",
                  "corrigendum", "erratum", "abstract", "discussion", "conclusion", "summary", "book review"}
SIMILAR_TITLE = 0.8
SIMILAR_ABSTRACT = 0.35  # cosine; in real searches, one study under two titles had 0.39 and 0.57, all other pairs under 0.3
MIN_ABSTRACTS = 30  # with fewer, it is not known which words are ordinary


def _name(author: str) -> tuple[str, list[str]] | None:
    """Surname and given names. "Wang, Zixin" equals "Zixin Wang", and "José" equals "Jose"."""
    author = "".join(letter for letter in unicodedata.normalize("NFKD", author) if not unicodedata.combining(letter))
    before, comma, after = author.partition(",")
    words = normalized_text(f"{after} {before}" if comma else author).split()
    return (words[-1], words[:-1]) if words else None


def _same_person(first, second) -> bool:
    if first[0] != second[0]:
        return sorted([first[0], *first[1]]) == sorted([second[0], *second[1]])  # surname first, without a comma
    one, two = first[1], second[1]
    if not one or not two:
        return one == two
    if len(one[0]) == 1 or len(two[0]) == 1:
        return one[0][0] == two[0][0]
    joined, other = "".join(one), "".join(two)  # "Rui-Qi" and "Ruiqi"
    return one[0] == two[0] or joined.startswith(other) or other.startswith(joined)


def share_author(first: Iterable[str], second: Iterable[str]) -> bool:
    """Whether two author lists have a person in common, who may be written with initials in one of them."""
    others = [name for author in second if (name := _name(author))]
    return any(_same_person(name, other) for author in first if (name := _name(author)) for other in others)


class KnownPapers:
    """Finds the paper that a work belongs to: by any of its IDs, or by the same title and a shared author."""

    def __init__(self):
        self._ids: dict[str, str] = {}
        self._titles: dict[str, list[tuple[str, list[str]]]] = defaultdict(list)

    def add(self, work: Work) -> None:
        for identifier, doi in ((work.canonical_id, work.doi),
                                *((version["canonical_id"], version.get("doi")) for version in work.versions)):
            self._ids[identifier] = work.canonical_id
            if base := without_version(doi):
                self._ids.setdefault(base, work.canonical_id)
        title = normalized_text(work.title)
        if title not in GENERIC_TITLES:
            self._titles[title].append((work.canonical_id, list(work.authors)))

    def find(self, work: Work) -> str | None:
        for identifier in (work.canonical_id, without_version(work.doi)):
            if identifier in self._ids:
                return self._ids[identifier]
        return next((identifier for identifier, authors in self._titles.get(normalized_text(work.title), ())
                     if share_author(authors, work.authors)), None)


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
    if published and published["kind"] == "published" and (
            (own := work.raw.get("publication") or {}).get("kind") != "published" or not own["venue"]):
        work.raw["publication"] = published
    for name in ("openalex_id", "doi", "arxiv_id", "url", "venue"):
        if getattr(work, name) is None:
            setattr(work, name, getattr(other, name))
    work.referenced_works = list(dict.fromkeys([*work.referenced_works, *other.referenced_works]))
    # The highest count, not the sum: one paper may cite both versions.
    counts = [count for count in (work.citation_count, other.citation_count) if count is not None]
    work.citation_count = max(counts, default=None)
    return True


def _title_pairs(papers: list[dict], titles: list[str], pairs: list[tuple[int, int]]) -> dict[tuple[int, int], str]:
    result = {}
    for first, second in pairs:
        if titles[first] in GENERIC_TITLES or titles[second] in GENERIC_TITLES:
            continue
        matcher = SequenceMatcher(None, titles[first], titles[second], autojunk=False)
        if matcher.real_quick_ratio() >= SIMILAR_TITLE and matcher.quick_ratio() >= SIMILAR_TITLE \
                and matcher.ratio() >= SIMILAR_TITLE:
            result[first, second] = "similar title"
    return result


def _abstract_pairs(papers: list[dict], pairs: list[tuple[int, int]], other_abstracts: Iterable[str]) -> dict[tuple[int, int], str]:
    """Pairs whose abstracts share many words that are rare in this search."""
    own = [Counter(normalize_text(paper.get("abstract")).split()) for paper in papers]
    seen = Counter()
    total = 0
    for words in [*own, *(set(normalize_text(text).split()) for text in other_abstracts)]:
        if words:
            total += 1
            seen.update(set(words))
    if total < MIN_ABSTRACTS:
        return {}
    vectors = {}
    for index in {index for pair in pairs for index in pair}:
        if sum(own[index].values()) < 20:
            continue  # not a usable abstract
        weights = {word: (1 + math.log(uses)) * math.log(total / seen[word]) for word, uses in own[index].items()}
        length = math.sqrt(sum(value * value for value in weights.values()))
        if length:
            vectors[index] = {word: value / length for word, value in weights.items()}
    return {(first, second): "similar abstract" for first, second in pairs if first in vectors and second in vectors
            and sum(value * vectors[second].get(word, 0) for word, value in vectors[first].items()) >= SIMILAR_ABSTRACT}


def possible_duplicates(papers: list[dict], other_abstracts: Iterable[str] = ()) -> list[dict]:
    """Pairs that may be one paper, or one study under two titles. They are reported, never merged."""
    titles = [normalized_text(paper["title"]) for paper in papers]
    same_title, same_surname = defaultdict(set), defaultdict(set)
    for index, paper in enumerate(papers):
        if titles[index] not in GENERIC_TITLES:
            same_title[titles[index]].add(index)
        for author in paper["authors"]:
            for word in (name := _name(author)) and [name[0], *name[1]] or ():
                if len(word) > 1:
                    same_surname[word].add(index)

    def pairs_of(groups):
        return {(first, second) for group in groups.values() for first in group for second in group if first < second}

    shared = sorted(pair for pair in pairs_of(same_surname) if share_author(*(papers[index]["authors"] for index in pair)))
    why = {**_abstract_pairs(papers, shared, other_abstracts), **_title_pairs(papers, titles, shared),
           **dict.fromkeys(pairs_of(same_title), "same title")}
    return [{"papers": [papers[first]["id"], papers[second]["id"]], "why": reason} for (first, second), reason in sorted(why.items())]
