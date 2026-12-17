from __future__ import annotations

from dataclasses import dataclass, field

from ..providers import Work


@dataclass
class Candidate:
    work: Work
    parents: set[str] = field(default_factory=set)
    directions: set[str] = field(default_factory=set)
    frontiers: set[str] = field(default_factory=set)
    providers: set[str] = field(default_factory=lambda: {"openalex"})
    # (parent, direction) for each lookup that found this paper. The direction belongs to its parent:
    # a paper that cites one parent and is cited by another has two links, not four.
    links: set[tuple[str, str]] = field(default_factory=set)
    # For each link, the databases that report it.
    sources: dict[tuple[str, str], set[str]] = field(default_factory=dict)

    @property
    def sort_key(self) -> tuple:
        missing_count = self.work.citation_count is None
        count = self.work.citation_count if self.work.citation_count is not None else 0
        year = self.work.year if self.work.year is not None else -1
        return missing_count, -count, -year, self.work.canonical_id

    def merge(self, other: "Candidate") -> None:
        self.parents.update(other.parents)
        self.directions.update(other.directions)
        self.frontiers.update(other.frontiers)
        self.providers.update(other.providers)
        self.links.update(other.links)
        for link, databases in other.sources.items():
            self.sources[link] = self.sources.get(link, set()) | databases

    def to_checkpoint(self) -> dict:
        evidence = {
            key: self.work.raw[key]
            for key in (
                "bibliography_evidence", "seed_source", "provider", "anthology_id",
                "resolution_status", "merged_versions", "publication",
            )
            if key in self.work.raw
        }
        return {
            "work": {
                "canonical_id": self.work.canonical_id,
                "openalex_id": self.work.openalex_id,
                "doi": self.work.doi,
                "arxiv_id": self.work.arxiv_id,
                "title": self.work.title,
                "authors": self.work.authors,
                "year": self.work.year,
                "venue": self.work.venue,
                "abstract": self.work.abstract,
                "url": self.work.url,
                "citation_count": self.work.citation_count,
                "referenced_works": self.work.referenced_works,
                # Provider payloads can be very large. Checkpoints need only
                # relationship evidence; normalized fields are stored above.
                "raw": evidence,
            },
            "parents": sorted(self.parents),
            "directions": sorted(self.directions),
            "frontiers": sorted(self.frontiers),
            "providers": sorted(self.providers),
            "links": sorted(self.links),
            "sources": [[*link, sorted(self.sources[link])] for link in sorted(self.sources)],
        }

    @classmethod
    def from_checkpoint(cls, value: dict) -> "Candidate":
        if "links" in value:
            links = {tuple(link) for link in value["links"]}
        elif len(value["parents"]) == 1 or len(value["directions"]) == 1:
            links = {(parent, direction) for parent in value["parents"] for direction in value["directions"]}
        else:
            links = set()  # an older run did not save which is which; a missing link beats an invented one
        return cls(
            links=links,
            sources={(parent, direction): set(databases) for parent, direction, databases in value.get("sources", [])},
            work=Work(**value["work"]),
            parents=set(value["parents"]),
            directions=set(value["directions"]),
            frontiers=set(value["frontiers"]),
            providers=set(value["providers"]),
        )


def merge_candidates(candidates: list[Candidate]) -> dict[str, Candidate]:
    merged: dict[str, Candidate] = {}
    for candidate in candidates:
        existing = merged.get(candidate.work.canonical_id)
        if existing:
            existing.merge(candidate)
        else:
            merged[candidate.work.canonical_id] = candidate
    return merged


def in_order(candidates: list[Candidate], graph: list[Work]) -> list[Candidate]:
    """The order in which papers are added: cited papers first, then citing ones.

    Within each group, papers linked to the most papers of `graph` come first, then the most cited, then
    the newest. Saved reference lists count too, so a link is known before both of its papers were looked up.
    """
    owners = {identifier: work.canonical_id for work in graph for identifier in work.openalex_ids}
    cited_by: dict[str, set[str]] = {}
    for work in graph:
        for reference in work.referenced_works:
            cited_by.setdefault(reference, set()).add(work.canonical_id)

    def key(candidate: Candidate) -> tuple:
        citing = set().union(*(cited_by.get(identifier, ()) for identifier in candidate.work.openalex_ids))
        cited = {owners[reference] for reference in candidate.work.referenced_works if reference in owners}
        is_cited = bool(citing) or "backward" in candidate.directions
        return not is_cited, -len(candidate.parents | citing | cited), *candidate.sort_key

    return sorted(merge_candidates(candidates).values(), key=key)
