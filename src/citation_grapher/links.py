"""Compare how often the papers of two categories cite each other with how often that is to be expected.

Only what the saved data can answer is compared: a paper counts as citing if its reference list is known,
and as cited if reference lists can name it (it has an OpenAlex ID). Starting papers are left out, because
the search itself created their links. The few citations of papers from a later year are left out, too.
"""

from __future__ import annotations

from collections import defaultdict


WEAK = 0.5  # of the expected citations
MIN_EXPECTED = 10  # with fewer expected citations, chance decides
MIN_COMPARABLE = 0.5  # of a category's papers


class Links:
    def __init__(self, graph: dict):
        self.papers = {paper["id"]: paper for paper in graph["papers"] if not paper["seed"]}
        self.citing = {key for key, paper in self.papers.items() if paper["references_known"]}
        self.cited = {key for key, paper in self.papers.items() if paper["openalex_id"]}
        self.citations = [
            (edge["source"], edge["target"]) for edge in graph["citations"]
            if edge["source"] in self.citing and edge["target"] in self.cited
            and self._year(edge["target"]) <= self._year(edge["source"])]
        self.made, self.received = defaultdict(int), defaultdict(int)
        for source, target in self.citations:
            self.made[source] += 1
            self.received[target] += 1
        self._all = self._received_until(self.papers)

    def _year(self, key: str) -> int:
        return self.papers[key]["year"] or 0

    def _received_until(self, keys) -> dict[int, int]:
        """For each year, the citations received by those of the papers that are not newer."""
        by_year = defaultdict(int)
        for key in keys:
            by_year[self._year(key)] += self.received[key]
        total, result = 0, {}
        for year in sorted({self._year(key) for key in self.papers}):
            total += by_year[year]
            result[year] = total
        return result

    def _expected(self, sources: set, targets: set) -> float:
        """Citations from one group to the other if every paper chose from all papers that were there by then,
        and chose those more often that are cited more often here."""
        there = self._received_until(targets)
        total = 0.0
        for key in sources:
            choices = self._all[self._year(key)] - self.received[key]  # a paper does not cite itself
            if self.made[key] and choices:
                total += self.made[key] * there[self._year(key)] / choices
        return total

    def compare(self, first: set[str], second: set[str]) -> dict:
        """Two categories, as sets of paper IDs. Papers in both connect them already and are counted apart."""
        both = {key for key in first & second if key in self.papers}
        one, other = ({key for key in group - both if key in self.papers} for group in (first, second))
        across = [(source, target) for source, target in self.citations
                  if (source in one and target in other) or (source in other and target in one)]
        expected = self._expected(one, other) + self._expected(other, one)
        comparable = all(len(group & self.citing & self.cited) >= len(group) * MIN_COMPARABLE for group in (one, other))
        return {
            "in_both": both, "citations": across, "expected": expected,
            "result": "not judged, reference lists are missing" if not comparable
            else "too few to judge" if expected < MIN_EXPECTED
            else "weak" if len(across) < expected * WEAK else "as expected or more" if len(across) >= expected * 0.8
            else "somewhat fewer than expected",
        }
