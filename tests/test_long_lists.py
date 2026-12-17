"""Papers with more citing papers than are read by default: the rest of the list, or those that match the keywords."""

import httpx
import pytest

from citation_grapher.discovery.combine import citing, citing_from_both
from citation_grapher.levelling import levelling
from citation_grapher.providers import ProviderBudgetExceeded
from citation_grapher.providers.cache import AnswerCache
from citation_grapher.providers.openalex import OpenAlexClient, parse_work
from citation_grapher.render.report import _searched
from citation_grapher.topics.keywords import parse_expression, search_text

FILTER = parse_expression("(self-correct*) AND (llm)")


@pytest.mark.parametrize("text,expected", [
    ("(self-correct*, refinement) AND (llm, language model)",
     '("self correct*" OR "refinement" OR "refinements") AND ("llm" OR "llms" OR "language model" OR "language models")'),
    ("llm NOT vlm", '("llm" OR "llms")'),  # NOT could only leave out too much
    ("ai* AND reasoning", '("reasoning" OR "reasonings")'),  # two letters are too few for OpenAlex
    ("self-a*", '"self"'), ("ai*", None), ("ai*, llm", None), ("NOT vlm", None),
    ("bias", '"bias" OR "biases"'), ("(a, b) AND (c OR (d AND e))", None),
])
def test_a_filter_becomes_a_question_that_is_never_too_narrow(text, expected):
    if expected is None and "AND (c" in text:
        assert search_text(parse_expression(text)) == '("a" OR "as" OR "b" OR "bs") AND ("c" OR "cs" OR ("d" OR "ds") AND ("e" OR "es"))'
    else:
        assert search_text(parse_expression(text)) == expected


class Server:
    """OpenAlex and Semantic Scholar, for one paper with `total` citing papers of which `matching` have the keywords."""

    def __init__(self, total, matching=0, *, refuse=None, fail_search_page=None, second=(), cache=None):
        self.total, self.matching, self.refuse, self.fail, self.second = total, matching, refuse, fail_search_page, list(second)
        self.asked, self.waited = [], []
        self.client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(self.answer), max_retries=0,
                                     sleeper=self.waited.append, cache=cache)

    def answer(self, request):
        query = request.url.params
        if "semanticscholar" in request.url.host:
            self.asked.append("second")
            return httpx.Response(200, json={"data": self.second})
        if "cites:" not in query["filter"]:
            return httpx.Response(200, json={"meta": {"count": 0}, "results": []})
        search = "search.exact:" in query["filter"]
        page = int(query["page"])
        self.asked.append(("search" if search else "page", page))
        if search and self.refuse:
            return httpx.Response(self.refuse, json={"error": "no"})
        if search and page == self.fail:
            return httpx.Response(500)
        # The matching papers are the least cited, so ordinary pages reach them last.
        numbers = range(self.total - self.matching, self.total) if search else range(self.total)
        return httpx.Response(200, json={"meta": {"count": len(numbers)}, "results": [
            {"id": f"https://openalex.org/W{number + 10}", "title": f"Paper {number}", "publication_year": 2025}
            for number in numbers[(page - 1) * 100:page * 100]]})

    def ask(self, function=citing, expression=FILTER, pages=10, consume=lambda: None):
        seed = parse_work({"id": "https://openalex.org/W1", "title": "Seed", "doi": "https://doi.org/10.1/seed"})
        found, report = function(self.client, seed, 2025, 2026, 3, 600, consume, expression, pages)
        assert len({paper.canonical_id for paper in found}) == len(found)
        return found, report


def test_short_lists_need_no_extra_question():
    server = Server(300)
    found, report = server.ask()
    assert len(found) == 300 and not report["capped"] and server.asked == [("page", number) for number in (1, 2, 3)]


def test_a_medium_list_is_read_to_its_end_because_that_is_cheaper():
    server = Server(699, 50)
    found, report = server.ask()
    assert len(found) == 699 and not report["capped"] and "matching" not in report
    assert server.asked == [("page", number) for number in range(1, 8)]


def test_a_long_list_is_asked_for_the_papers_that_match():
    server = Server(6389, 829)
    found, report = server.ask()
    assert len(found) == 300 + 829 and not report["capped"] and report["known_total"] == 6389
    assert report["matching"] == {"known": 829, "collected": 829, "complete": True, "reason": None}
    assert server.asked[3:] == [("search", number) for number in range(1, 10)]
    assert len(server.waited) == 8 and all(0 < wait <= 1.1 for wait in server.waited)  # one search per second


def test_more_matches_than_pages_are_cut_off_and_said():
    found, report = Server(6389, 829).ask(pages=3)
    assert len(found) == 600 and report["capped"] and report["reason"] == "page_or_candidate_budget"
    assert report["matching"] == {"known": 829, "collected": 300, "complete": False, "reason": None}


@pytest.mark.parametrize("status", [400, 414])
def test_a_filter_that_openalex_refuses_keeps_what_was_found(status):
    found, report = Server(6389, 829, refuse=status).ask()
    assert len(found) == 300 and report["capped"] and report["matching"]["reason"] == "filter_refused"
    found, report = Server(6389, 829).ask(expression=parse_expression("ai*"))
    assert len(found) == 300 and report["capped"] and report["matching"]["reason"] == "filter_refused"


def test_a_failure_on_a_later_page_keeps_the_pages_before():
    found, report = Server(6389, 829, fail_search_page=3).ask()
    assert len(found) == 500 and report["capped"] and report["reason"] == "later_page_failed"


def test_the_request_limit_between_pages_keeps_what_was_found():
    used = []

    def consume():
        used.append(1)
        if len(used) > 5:
            raise ProviderBudgetExceeded("enough")
    found, report = Server(6389, 829).ask(consume=consume)
    assert len(found) == 300 and report["capped"] and report["reason"] == "run_request_budget"


def test_saved_answers_are_not_asked_for_again_and_need_no_waiting(tmp_path):
    cache = AnswerCache(24, 100, path=tmp_path / "answers.db")
    server = Server(6389, 829, cache=cache)
    server.ask()
    asked = len(server.asked)
    server.waited.clear()
    found, _ = server.ask()
    assert len(found) == 1129 and len(server.asked) == asked and not server.waited


def test_older_runs_without_keywords_work_as_before():
    server = Server(6389, 829)
    found, report = server.ask(expression=None)
    assert len(found) == 300 and report["capped"] and "matching" not in report


def test_the_second_database_adds_only_matching_papers_to_the_count():
    listed = [{"citingPaper": {"paperId": name, "title": name, "year": 2025, "abstract": text * 10, "citationCount": 1}}
              for name, text in (("A", "llm that can self-correct its own errors "), ("B", "a study of protein folding "))]
    found, report = Server(6389, 829, second=listed).ask(citing_from_both)
    assert report["matching"]["known"] == report["matching"]["collected"] == 830
    assert len(found) == 300 + 829 + 2 and not report["capped"]


def side(collected, known, matching=None, note=None):
    return {"collected": collected, "known": known, "note": note, "matching": matching and dict(zip(("collected", "known"), matching))}


def test_the_report_names_both_numbers():
    row = {"title": "Seed", "seed": True, "databases": {"x": 1}, "references": None}
    text = "\n".join(_searched([{**row, "citing": side(1129, 6389, (829, 829), "all that match the keywords")},
                                {**row, "citing": side(600, 6389, (300, 829), "cut off")}], 2))
    assert "all 829 that match the keywords; 1,129 of at least 6,389 in all |" in text
    assert "300 of 829 that match the keywords; 600 of at least 6,389 in all, cut off |" in text


def test_levelling_off_looks_at_the_papers_that_match():
    papers = [{"id": str(n), "seed": n < 5, "level": 0 if n < 5 else 1} for n in range(7)]
    links = [{"source": str(5 + n % 2), "target": str(n)} for n in range(5)]
    for matching, judged in (((90, 100), True), ((10, 100), False)):
        rows = [{"id": str(n), "level": 0, "citing": side(400, 9000, matching), "references": None} for n in range(5)]
        assert (levelling(papers, links, rows, 1)[0]["result"] is not None) is judged


def test_a_grid_counts_such_a_list_as_searched():
    from citation_grapher.query import grid
    from citation_grapher.render.graph_json import ALL_MATCHES
    row = {"id": "S", "seed": True, "level": 0, "references": None, "databases": None}
    for note, number in ((ALL_MATCHES, 0), ("cut off", 1)):
        graph = {"papers": [], "citations": [], "rejected": [], "coverage": [{**row, "citing": side(400, 9000, (90, 90), note)}]}
        assert grid(graph, ["A=a"], [])["seeds_not_fully_searched"] == number
