"""Papers without an abstract: looked up elsewhere, judged by the title, or put on a list of their own."""

import csv

import pytest

from citation_grapher.providers import ProviderRateLimited
from fakes import FILLER
from test_coverage import OFF_TOPIC, World, edges, level_counts, search, work  # noqa: F401 (search is a fixture)

RELEVANT = f"Unlearning. {FILLER}"


def bare(identifier, title="A study", *, arxiv=None, doi=None, **options):
    """A paper without an abstract, under an ID that other databases know."""
    paper = work(identifier, title, abstract=options.pop("abstract", None), authors=[identifier], **options)
    paper.arxiv_id, paper.doi = arxiv, doi
    return paper


class Abstracts(World):
    """`arxiv` and `scholar` hold the abstracts, by the ID that is asked for. An exception is raised."""

    arxiv: dict = {}
    scholar: dict = {}
    asked: list = []

    def _answer(self, name, source, identifiers, consume):
        consume()
        self.asked.append((name, tuple(identifiers)))
        if isinstance(source, Exception):
            raise source
        return {key: {"title": value[0], "abstract": value[1]} for key, value in source.items() if key in identifiers}

    def arxiv_papers(self, identifiers, consume):
        return self._answer("arxiv", self.arxiv, identifiers, consume)

    def semantic_scholar_papers(self, identifiers, consume):
        return self._answer("scholar", self.scholar, identifiers, consume)


def world(arxiv=(), scholar=(), base=Abstracts):
    as_source = lambda value: value if isinstance(value, Exception) else dict(value)
    return type("Sources", (base,), {"arxiv": as_source(arxiv), "scholar": as_source(scholar), "asked": []})


SEED = work("W1", "Unlearning one")


def in_graph(graph):
    return {item["id"].removeprefix("openalex:"): item["status"] for item in graph["papers"] if not item["seed"]}


def apart(graph):
    return [item["id"].removeprefix("openalex:") for item in graph["unchecked"]]


def test_abstracts_come_from_arxiv_first_and_then_from_semantic_scholar(search):
    papers = [SEED, bare("W2", arxiv="2401.00001"), bare("W3", doi="10.1/three"), bare("W4", arxiv="2401.00004"),
              bare("W5", doi="10.1/five"), bare("W6")]
    links = [(item, "W1") for item in ("W2", "W3", "W4", "W5", "W6")]
    sources = world({"2401.00001": ("A study", RELEVANT)},
                    {"DOI:10.1/three": ("A study", OFF_TOPIC), "ARXIV:2401.00004": ("A Study!", RELEVANT)})
    code, status, graph = search(papers, links, base=sources)
    assert code == 0
    assert search.world.asked == [("arxiv", ("2401.00001", "2401.00004")),
                                  ("scholar", ("DOI:10.1/three", "ARXIV:2401.00004", "DOI:10.1/five"))]
    assert in_graph(graph) == {"W2": "matched", "W4": "matched"}
    assert [item["id"] for item in graph["rejected"]] == ["openalex:W3"]
    assert sorted(apart(graph)) == ["W5", "W6"]
    assert level_counts(status) == [{"checked": 5, "matched": 2, "unchecked": 2, "rejected": 1, "found_again": 0}]
    assert (status["papers_kept"], status["papers_matched"], status["papers_unchecked"]) == (3, 2, 2)
    assert next(item for item in graph["papers"] if item["id"] == "openalex:W2")["abstract"] == RELEVANT


@pytest.mark.parametrize("answer", [("Protein folding in yeast", RELEVANT), ("A study", "Too short"), ("A study", None)])
def test_a_wrong_or_short_abstract_does_not_decide(search, answer):
    _, status, graph = search([SEED, bare("W2", doi="10.1/two")], [("W2", "W1")], base=world((), {"DOI:10.1/two": answer}))
    assert in_graph(graph) == {} and apart(graph) == ["W2"] and status["state"] == "completed"


def test_a_matching_title_is_enough_when_no_abstract_is_found(search):
    papers = [SEED, bare("W2", "Unlearning in practice"), bare("W3", "Unlearning too", arxiv="2401.00003")]
    _, status, graph = search(papers, [("W2", "W1"), ("W3", "W1")], base=world({"2401.00003": ("Unlearning too", OFF_TOPIC)}))
    by_id = {item["id"]: item for item in graph["papers"]}
    # An abstract says more than the title, as for every other paper, and here both are compared: the title matches.
    assert in_graph(graph) == {"W2": "matched", "W3": "matched"}
    assert by_id["openalex:W2"]["checked_by"] == "title" and by_id["openalex:W3"]["checked_by"] == "title and abstract"


@pytest.mark.parametrize("problem", [ProviderRateLimited(None), ValueError("no list"), RuntimeError("odd")])
def test_a_database_that_does_not_answer_is_reported(search, problem):
    papers = [SEED, bare("W2", doi="10.1/two"), bare("W3", doi="10.1/three"), bare("W4")]
    code, status, graph = search(papers, [("W2", "W1"), ("W3", "W1"), ("W4", "W1")], base=world((), problem))
    assert code == 4 and sorted(apart(graph)) == ["W2", "W3", "W4"]
    entry = next(item for item in status["incomplete_because"] if item["reason"] == "abstracts_not_looked_up")
    assert "2 papers stayed unchecked" in entry["meaning"]  # W4 has no ID to ask with


def test_semantic_scholar_makes_up_for_arxiv(search):
    _, status, graph = search([SEED, bare("W2", arxiv="2401.00001")], [("W2", "W1")],
                              base=world(ValueError(), {"ARXIV:2401.00001": ("A study", RELEVANT)}))
    assert in_graph(graph) == {"W2": "matched"} and status["state"] == "completed"


def test_unchecked_papers_are_not_followed_and_use_no_limit(search):
    papers = [SEED, *(bare(f"W{number}", cited=99) for number in range(2, 6)), work("W6", "Unlearning six"),
              work("W7", "Unlearning seven"), work("W8", "Unlearning eight")]
    links = [*((f"W{number}", "W1") for number in range(2, 7)), ("W7", "W2"), ("W8", "W6"), ("W6", "W3")]
    code, status, graph = search(papers, links, "--level", "2", "--max-papers", "4", "--pause-at", "0", base=world())
    assert in_graph(graph) == {"W6": "matched", "W8": "matched"}
    assert not {call for call in search.world.calls if call[1][0] in {"W2", "W3", "W4", "W5"}}
    # W3 is met again on level 2: it is not checked twice, but its new link is saved.
    assert status["papers_unchecked"] == 4 and sum(item["unchecked"] for item in status["keyword_counts"]) == 4
    assert apart(graph)[0] in {"W2", "W3", "W4", "W5"} and next(
        item for item in graph["unchecked"] if item["id"] == "openalex:W3")["links"] == 2
    code, status, _ = search(papers, links, "--pause-at", "2", base=world())
    assert (code, status["state"], status["papers_kept"]) == (0, "completed", 2)


def test_the_user_can_keep_unchecked_papers_in_the_graph(search):
    papers = [SEED, bare("W2"), work("W3", "Unlearning three")]
    code, status, graph = search(papers, [("W2", "W1"), ("W3", "W2")], "--level", "2", "--include-unchecked", base=world())
    assert in_graph(graph) == {"W2": "unchecked", "W3": "matched"} and edges(graph) == {("W2", "W1"), ("W3", "W2")}
    assert (status["papers_matched"], status["papers_unchecked"], status["unchecked_are_in_the_graph"]) == (1, 1, True)
    report = open(status["files"]["REPORT.md"]).read()
    assert "**1 paper** matches your keywords, besides 1 seed" in report
    assert "**1 more paper in this graph could not be checked**" in report


def test_the_separate_list_is_in_the_report_and_in_a_file(search):
    _, status, _ = search([SEED, bare("W2", "A | study", cited=7)], [("W2", "W1")], base=world())
    report = open(status["files"]["REPORT.md"]).read()
    assert "1 more paper could not be checked" in report.split("## Search")[0]
    assert "| A \\| study | **2024** | **7** | 1 of 1 |" in report.split("## Papers that could not be checked")[1]
    rows = list(csv.DictReader(open(status["files"]["unchecked.csv"])))
    assert [(row["title"], row["reason"], row["seed_links"]) for row in rows] == [("A | study", "no abstract", "1")]


def test_an_abstract_that_turns_up_on_the_next_level_decides(search):
    class Later(Abstracts):
        def forward(self, paper, *arguments):
            found, report = super().forward(paper, *arguments)
            for item in found:
                if item.openalex_id == "W2" and paper.openalex_id == "W3":
                    item.abstract = RELEVANT
            return found, report
    papers = [SEED, bare("W2"), work("W3", "Unlearning three")]
    _, status, graph = search(papers, [("W2", "W1"), ("W3", "W1"), ("W2", "W3")], "--level", "2", base=world(base=Later))
    assert in_graph(graph) == {"W2": "matched", "W3": "matched"} and apart(graph) == []


@pytest.mark.parametrize("options", [(), ("--pause-at", "2"), ("--max-papers", "2", "--pause-at", "0")])
def test_an_interrupted_lookup_ends_the_same(search, options):
    papers = [SEED, *(bare(f"W{number}", arxiv=f"2401.0000{number}") for number in range(2, 6)), work("W6", "Unlearning six")]
    links = [(f"W{number}", "W1") for number in range(2, 7)]
    arxiv = {"2401.00002": ("A study", RELEVANT)}
    scholar = {"ARXIV:2401.00003": ("A study", RELEVANT), "ARXIV:2401.00004": ("A study", OFF_TOPIC)}
    _, _, expected = search(papers, links, *options[:2], "--name", "whole", base=world(arxiv, scholar))
    if expected is None:
        _, _, expected = search(papers, links, command=["continue"], base=world(arxiv, scholar))
    for stop_at in (0, 1):
        class Interrupted(Abstracts):
            def _answer(self, *arguments):
                if len(self.asked) == stop_at and not type(self).__dict__.get("done"):
                    type(self).done = True
                    raise KeyboardInterrupt
                return super()._answer(*arguments)
        sources = world(arxiv, scholar, Interrupted)
        code, status, graph = search(papers, links, *options, "--name", f"part-{stop_at}", base=sources)
        assert status["state"] == "interrupted"
        while status["state"] in ("interrupted", "paused"):
            command = "resume" if status["state"] == "interrupted" else "continue"
            code, status, graph = search(papers, links, command=[command], base=world(arxiv, scholar))
        assert in_graph(graph) == in_graph(expected) and sorted(apart(graph)) == sorted(apart(expected))


def test_a_used_up_request_limit_leaves_the_rest_unchecked(search, monkeypatch):
    monkeypatch.setenv("CITATION_GRAPHER_MAX_PROVIDER_REQUESTS_PER_RUN", "3")  # the seed and its two lookups
    code, status, graph = search([SEED, bare("W2", arxiv="2401.00002")], [("W2", "W1")],
                                 base=world({"2401.00002": ("A study", RELEVANT)}))
    assert code == 4 and apart(graph) == ["W2"]
    assert "abstracts_not_looked_up" in {item["reason"] for item in status["incomplete_because"]}


def test_a_filter_of_exclusions_never_passes_on_the_title_alone():
    from citation_grapher.topics import parse_expression

    assert not parse_expression("NOT vlm").matches_title("A study")
    assert parse_expression("llm NOT vlm").matches_title("LLMs") and not parse_expression("llm NOT vlm").matches_title("LLM and VLM")


def test_semantic_scholar_is_asked_for_many_papers_at_once():
    import httpx
    import json
    from citation_grapher.providers import OpenAlexClient

    def handler(request):
        assert request.method == "POST" and "authorization" not in request.headers
        assert json.loads(request.content) == {"ids": ["DOI:10.1/a", "ARXIV:1"]}
        return httpx.Response(200, json=[{"title": "A"}, None])
    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    assert client.semantic_scholar_papers(["DOI:10.1/a", "ARXIV:1"], lambda: None) == {"DOI:10.1/a": {"title": "A"}}


def test_a_maximum_that_abstracts_found_later_reach_is_reported(search):
    # The lookup finds one paper that matches and two that wait for their abstracts. Only then are there too many.
    papers = [SEED, work("W2", "Unlearning two"), bare("W3", arxiv="2401.00003"), bare("W4", arxiv="2401.00004")]
    links = [(item, "W1") for item in ("W2", "W3", "W4")]
    sources = world({"2401.00003": ("A study", RELEVANT), "2401.00004": ("A study", RELEVANT)})
    code, status, _ = search(papers, links, "--max-papers", "3", "--pause-at", "0", base=sources)
    assert (code, status["papers_kept"], status["papers_not_added"]) == (4, 3, 1)
    [reason] = status["incomplete_because"]
    assert reason["reason"] == "level_paper_capacity" and "1 papers that fit were not added" in reason["meaning"]
