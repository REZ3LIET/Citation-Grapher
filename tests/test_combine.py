"""OpenAlex and Semantic Scholar together: who cites a starting paper."""

import copy

import pytest

from citation_grapher.cli import main
from citation_grapher.providers import Work

from test_coverage import FILLER, World, edges, found, names, rows, search, work  # noqa: F401


def second(title, *, doi=None, arxiv=None, authors=("Ada Lovelace",), year=2024, cited=0, abstract=f"Unlearning. {FILLER}"):
    """A record as Semantic Scholar gives it: no OpenAlex ID and no reference list."""
    if arxiv and not doi:
        doi = f"10.48550/arxiv.{arxiv}"
    return Work(canonical_id=f"doi:{doi}" if doi else f"semantic_scholar:{title}", openalex_id=None, doi=doi, arxiv_id=arxiv,
                title=title, authors=list(authors), year=year, venue=None, abstract=abstract, url=None,
                citation_count=cited, raw={"provider": "semantic_scholar"})


class Both(World):
    """`beyond`: OpenAlex citations after the last page that is read. `listed`: what Semantic Scholar has."""

    beyond: list = []
    listed: dict = {}
    capped = False
    broken = None
    first_failed = False

    def forward(self, paper, *args):
        hidden = [pair for pair in self.links if pair in self.beyond]
        everything, report = super().forward(paper, *args)
        works = [item for item in everything if (item.openalex_id, paper.openalex_id) not in hidden]
        if not works and self.listed.get(paper.openalex_id):  # as the real client does
            works, second = self.semantic_scholar_citing(paper, 3, args[-1])
            return works, {**second, "fallback_from": "openalex", "provider_attempts": [
                {"provider": "openalex", "retrieved": 0, "known_total": 0, "failed": self.first_failed}, second]}
        if len(works) == len(everything):
            return works, report
        return works, {**report, "retrieved": len(works), "capped": True, "reason": "page_or_candidate_budget"}

    def semantic_scholar_citing(self, paper, _pages, consume):
        consume()
        self.calls.append(("second", paper.openalex_id))
        if len(self.calls) == type(self).__dict__.get("stop_at"):
            type(self).stop_at = None
            raise KeyboardInterrupt
        if self.broken:
            return [], {"provider": "semantic_scholar", "retrieved": 0, "failed": True, "reason": self.broken}
        works = copy.deepcopy(self.listed.get(paper.openalex_id, []))
        return works, {"provider": "semantic_scholar", "retrieved": len(works), "capped": self.capped, "reason": None}

    def lookup_many(self, values, consume):
        if values:
            consume()
        by_id = {}
        for item in self.papers.values():
            by_id[f"https://doi.org/{item.doi}"] = by_id[f"arxiv:{item.arxiv_id}"] = item
        return {value: copy.deepcopy(by_id[value]) for value in values if value in by_id}, False


def having(**options):
    return type("ThisDatabase", (Both,), options)


def with_doi(paper, doi, arxiv=None):
    paper.doi, paper.arxiv_id, paper.canonical_id = doi, arxiv, f"doi:{doi}"
    return paper


def reported(graph, seed="openalex:W1"):
    return {item["source"].split(":", 1)[1]: item["reported_by"] for item in graph["citations"] if item["target"] == seed}


BOTH, OPENALEX, SECOND = ["openalex", "semantic_scholar"], ["openalex"], ["semantic_scholar"]


def test_papers_of_both_databases_are_matched_and_combined(search):
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning in both", abstract=None),
              with_doi(work("W3", "Unlearning published"), "10.1000/venue", "2401.00003"), work("W4", "Unlearning only here"),
              with_doi(work("W5", "Unlearning far down", refs=["W1"], cited=0), "10.1000/five", "2401.00005"),
              with_doi(work("W6", "Unlearning without the reference", refs=["W2"], cited=3), "10.1000/six")]
    base = having(beyond=[("W5", "W1")], listed={"W1": [
        second("Unlearning in Both", doi="10.48550/arxiv.2401.00002"),  # another ID: same title and author
        second("Unlearning (preprint title)", arxiv="2401.00003"),  # another title: same arXiv ID
        second("Unlearning far down", arxiv="2401.00005"), second("Unlearning without the reference", doi="10.1000/six"),
        second("Unlearning nobody else has", arxiv="2401.00007", cited=9), second("Unlearning old", year=1999),
        second("Unlearning undated", year=None), second("Proteins", abstract=f"Proteins. {FILLER}"),
    ]})
    code, status, graph = search(papers, [(f"W{number}", "W1") for number in (2, 3, 4, 5)], "--direction", "forward", base=base)
    assert code == 4  # OpenAlex had more pages
    assert reported(graph) == {
        "W2": BOTH, "10.1000/venue": BOTH, "W4": OPENALEX, "10.1000/five": BOTH,  # its reference list names the seed
        "10.1000/six": SECOND, "10.48550/arxiv.2401.00007": SECOND}
    by_id = {item["id"]: item for item in graph["papers"]}
    assert by_id["openalex:W2"]["status"] == "matched"  # the abstract came from Semantic Scholar
    assert by_id["doi:10.1000/six"]["openalex_id"] == "W6"
    assert [(item["title"], item["reason"]) for item in graph["rejected"]] == [
        ("Proteins", "keywords"), ("Unlearning undated", "no year")]
    assert status["papers_kept"] == status["seeds"] + found(status)
    assert edges(graph) >= {("doi:10.1000/six", "W2")}  # known only through the OpenAlex record
    [row] = rows(status, "coverage.csv")
    assert [row[key] for key in ("citing_papers_collected", "citing_papers_known", "citing_openalex", "citing_semantic_scholar",
                                 "citing_in_both", "citing_only_openalex", "citing_only_semantic_scholar")] == [
        "7", "7", "3", "8", "3", "1", "3"]
    report = open(status["files"]["REPORT.md"]).read()
    assert "of at least 7" in report and "| Unlearning seed | 3 | 1 | 3 |" in report
    differ = report.split("## Where the two databases differ")[1].split("\n## ")[0]
    assert "3 citations of this kind are in the graph:" in differ and "Neither is complete" in differ
    assert "| Unlearning nobody else has | **2024** | **9** | Semantic Scholar |" in differ
    assert "- Data: OpenAlex, Semantic Scholar" in report


def test_more_papers_than_openalex_counts_are_not_more_than_all(search):
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two"),
              with_doi(work("W3", "Unlearning three", refs=["W1"]), "10.1000/three")]  # not in OpenAlex's list of citing papers
    base = having(listed={"W1": [second("Unlearning three", doi="10.1000/three")]})
    code, _, graph = search(papers, [("W2", "W1")], "--direction", "forward", base=base)
    assert code == 0 and graph["coverage"][0]["citing"] == {"collected": 2, "known": 2, "note": None, "matching": None}


def test_a_list_that_was_cut_off_does_not_show_what_is_missing(search):
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two")]
    base = having(listed={"W1": [second("Unlearning new", arxiv="2401.00009")]}, capped=True)
    code, status, graph = search(papers, [("W2", "W1")], base=base)
    assert code == 4 and reported(graph)["W2"] == OPENALEX
    assert graph["coverage"][0]["databases"]["only_openalex"] is None
    differ = open(status["files"]["REPORT.md"]).read().split("## Where the two databases differ")[1].split("\n## ")[0]
    assert "not compared, list cut off" in differ and "Unlearning two" not in differ


@pytest.mark.parametrize("reason", ["provider_rate_limited", "ReadTimeout"])
def test_without_an_answer_the_openalex_papers_stay(search, reason):
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two")]
    code, status, graph = search(papers, [("W2", "W1")], base=having(broken=reason))
    assert code == 4 and names(graph) == {"W1", "W2"}
    assert [item["reason"] for item in status["incomplete_because"]] == ["second_source_incomplete"]
    assert "Semantic Scholar" in status["incomplete_because"][0]["meaning"]
    assert "Where the two databases differ" not in open(status["files"]["REPORT.md"]).read()


def test_a_request_limit_reached_at_the_second_database_keeps_the_first(search, monkeypatch):
    monkeypatch.setenv("CITATION_GRAPHER_MAX_PROVIDER_REQUESTS_PER_RUN", "2")  # the seed and OpenAlex
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two")]
    code, status, graph = search(papers, [("W2", "W1")], "--direction", "forward", base=having(listed={"W1": []}))
    assert code == 4 and names(graph) == {"W1", "W2"}


def test_only_starting_papers_are_asked_for_twice(search):
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two"), work("W3", "Unlearning three")]
    _, status, graph = search(papers, [("W2", "W1"), ("W3", "W2")], "--level", "2", base=having(listed={}))
    assert [call for call in search.world.calls if call[0] == "second"] == [("second", "W1")]
    assert names(graph) == {"W1", "W2", "W3"}


def test_the_best_cited_of_the_second_database_fill_the_limit(search, monkeypatch):
    monkeypatch.setenv("CITATION_GRAPHER_MAX_CANDIDATES_PER_PARENT_DIRECTION", "3")
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two")]
    listed = {"W1": [second(f"Unlearning {number}", arxiv=f"2401.0000{number}", cited=number) for number in range(4)]
              + [second(f"Protein {number}", cited=100 + number, abstract=FILLER) for number in range(4)]}
    code, _, graph = search(papers, [("W2", "W1")], base=having(listed=listed))
    # Papers that match come first, however little they are cited, and all of them are taken.
    assert code == 0 and {item["title"] for item in graph["papers"]} == {
        "Unlearning seed", "Unlearning two", "Unlearning 3", "Unlearning 2", "Unlearning 1", "Unlearning 0"}
    assert graph["rejected"] == []
    monkeypatch.setenv("CITATION_GRAPHER_MATCHING_PAGES_PER_SEED", "0")
    code, _, graph = search(papers, [("W2", "W1")], base=having(listed=listed))
    assert code == 4 and {item["title"] for item in graph["rejected"]} == {"Protein 3", "Protein 2"}


def test_a_paper_shared_by_two_seeds_keeps_its_sources_apart(search):
    shared = with_doi(work("W3", "Unlearning shared", refs=["W1"]), "10.1000/shared")
    papers = [work("W1", "Unlearning one"), work("W2", "Unlearning two", authors=["Alan Turing"]), shared]
    base = having(listed={"W1": [], "W2": [second("Unlearning shared", doi="10.1000/shared"), second("Unlearning one")]})
    _, status, graph = search(papers, [("W3", "W1")], seeds=("W1", "W2"), base=base)
    assert reported(graph, "openalex:W1") == {"10.1000/shared": OPENALEX}
    assert reported(graph, "openalex:W2") == {"10.1000/shared": SECOND, "W1": SECOND}
    assert status["seeds"] == 2 and status["papers_kept"] == 3


def test_a_seed_that_openalex_has_no_citations_for(search):
    papers = [work("W1", "Unlearning seed"), with_doi(work("W2", "Unlearning two", refs=["W9"]), "10.1000/two")]
    listed = {"W1": [second("Unlearning two", doi="10.1000/two")]}
    code, _, graph = search(papers, [], base=having(listed=listed))
    assert code == 0 and reported(graph) == {"10.1000/two": SECOND}
    assert next(item for item in graph["papers"] if not item["seed"])["openalex_id"] == "W2"
    assert graph["coverage"][0]["citing"] == {"collected": 1, "known": 1, "note": None, "matching": None}
    code, status, graph = search(papers, [], base=having(listed=listed, first_failed=True))
    assert code == 4 and [item["reason"] for item in status["incomplete_because"]] == ["provider_fallback"]
    assert graph["coverage"][0]["databases"] is None  # a database that failed cannot disagree


def test_an_interrupted_combination_ends_the_same(search):
    papers = [work("W1", "Unlearning one"), work("W2", "Unlearning two", authors=["Alan Turing"]), work("W3", "Unlearning three"),
              with_doi(work("W4", "Unlearning four", refs=["W2"]), "10.1000/four")]
    links = [("W3", "W1"), ("W3", "W2")]
    listed = {"W1": [second("Unlearning four", doi="10.1000/four")], "W2": [second("Unlearning five", arxiv="2401.00005")]}
    _, _, whole = search(papers, links, seeds=("W1", "W2"), base=having(listed=listed))
    for stop_at in (4, 6):  # both reference lists come first
        base = having(listed=listed)
        original = base.semantic_scholar_citing

        def stopping(self, paper, pages, consume, stop_at=stop_at, original=original):
            if len(self.calls) + 1 == stop_at and not getattr(Both, "stopped", False):
                Both.stopped = True
                raise KeyboardInterrupt
            return original(self, paper, pages, consume)
        Both.stopped = False
        base.semantic_scholar_citing = stopping
        _, status, graph = search(papers, links, seeds=("W1", "W2"), base=base)
        assert status["state"] == "interrupted"
        _, status, graph = search(papers, links, command=["resume"], base=having(listed=listed))
        assert graph["citations"] == whole["citations"] and names(graph) == names(whole)
    del Both.stopped


def test_older_graphs_have_to_be_rendered_again(search, capsys):
    import json
    _, status, graph = search([work("W1", "Unlearning seed"), work("W2", "Unlearning two")], [("W2", "W1")])
    path = status["files"]["graph.json"]
    json.dump({**graph, "format": 2}, open(path, "w"))
    assert main(["papers"]) == 2 and "citation-grapher render" in capsys.readouterr().err
    assert main(["render"]) == 0 and main(["papers"]) == 0
