"""What a search will cost: asked with the search's own questions, and compared with what the search then uses."""

import json

import httpx
import pytest

from citation_grapher import cli, estimate
from citation_grapher.core import key as key_module
from citation_grapher.core import runner as runner_module
from citation_grapher.core.config import Settings
from citation_grapher.inputs import resolver as resolver_module
from citation_grapher.providers.openalex import OpenAlexClient
from citation_grapher.topics import parse_expression
from test_coverage import work

TEXT = {"unlearning": [0], "llm": [1], "study": [2], **{f"word{number}": [number + 3] for number in range(30)}}


class Net:
    """One seed with 60 references, cited by `total` papers, `matching` of which have the keywords."""

    def __init__(self, total, matching):
        self.total, self.matching, self.lists, self.searches, self.free = total, matching, 0, 0, 0

    def answer(self, request):
        query = request.url.params
        if request.url.host != "api.test":
            self.free += 1
            return httpx.Response(200, json={"data": []}) if request.method == "GET" else httpx.Response(200, json=[])
        if request.url.path != "/works":
            return httpx.Response(200, json=self.seed())
        asked, page = query["filter"], int(query.get("page", 1))
        if "cites:" not in asked:
            self.lists += 1
            return httpx.Response(200, json={"meta": {"count": 1}, "results": [self.seed()] if "doi:" in asked else []})
        search = "search.exact" in asked
        self.lists, self.searches = self.lists + (not search), self.searches + search
        numbers = range(self.matching) if search else range(self.total)
        return httpx.Response(200, json={"meta": {"count": len(numbers)}, "results": [
            {"id": f"https://openalex.org/W{number + 10}", "title": f"Paper {number}", "publication_year": 2025,
             "abstract_inverted_index": TEXT if number < self.matching else {**TEXT, "unlearning": [], "protein": [0]}}
            for number in numbers[(page - 1) * 100:page * 100]]})

    @staticmethod
    def seed():
        return {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1000/seed", "title": "Seed", "publication_year": 2024,
                "referenced_works": [f"https://openalex.org/W9{number:03}" for number in range(60)]}


@pytest.fixture
def online(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("CITATION_GRAPHER_OPENALEX_BASE_URL", "https://api.test")
    monkeypatch.setenv("CITATION_GRAPHER_PROVIDER_MAX_RETRIES", "0")
    monkeypatch.setattr(key_module, "check", lambda _settings: {"left_today_usd": 0.004})

    def start(net):
        class Real(OpenAlexClient):
            def __init__(self, url, timeout, **options):
                super().__init__(url, timeout, transport=httpx.MockTransport(net.answer), sleeper=lambda _: None, **options)
        monkeypatch.setattr(runner_module, "OpenAlexClient", Real)
        monkeypatch.setattr(resolver_module, "OpenAlexClient", Real)

        def command(*arguments):
            code = cli.main([*arguments, "--json"])
            return code, json.loads(capsys.readouterr().out)
        return command
    return start


RUN = ("run", "--seeds", "10.1000/seed", "--keywords", "(unlearning) AND (llm)", "--from", "2024", "--to", "2026", "--pause-at", "0")


@pytest.mark.parametrize("total,matching", [(0, 0), (80, 10), (250, 20), (900, 60), (6000, 430), (6000, 2500)])
def test_the_estimate_is_close_to_what_the_search_uses(online, total, matching, tmp_path):
    net = Net(total, matching)
    command = online(net)
    code, result = command(*RUN, "--estimate")
    assert code == 0 and not (tmp_path / "citation-grapher-out").exists()
    cost = result["estimate"]
    assert result["level"] == 1 and len(result["long_lists"]) == (total > 1300)
    paid = net.lists * estimate.LIST_USD + net.searches * estimate.SEARCH_USD
    command(*RUN)
    used = net.lists * estimate.LIST_USD + net.searches * estimate.SEARCH_USD
    assert net.searches == cost["searches"]
    assert cost["usd"] == pytest.approx(used, abs=0.2 * used + 0.0002)
    assert cost["still_to_pay_usd"] == pytest.approx(used - paid, abs=0.2 * used + 0.0002)
    assert cost["fits_today"] is (cost["still_to_pay_usd"] <= 0.004)


def test_only_the_first_level_can_be_estimated_before_the_search(online):
    _, result = online(Net(80, 10))(*RUN, "--level", "2", "--estimate")
    assert result["level"] == 1 and "expand --level 2 --estimate" in result["note"]


def test_the_next_level_has_an_upper_limit_and_nothing_changes(online):
    net = Net(80, 10)
    command = online(net)
    _, before = command(*RUN)
    asked = net.lists
    code, result = command("expand", "--level", "3", "--estimate")
    assert code == 0 and result["upper_limit"] and result["level"] == 2 and result["papers_to_follow"] == 10
    assert "Level 3 can be estimated after level 2" in result["note"] and net.lists == asked
    _, after = command("status")
    assert (after["state"], after["settings"]["level"]) == (before["state"], 1)


def test_no_answer_gives_no_estimate(online):
    class Broken(Net):
        def answer(self, request):
            return super().answer(request) if "cites:" not in request.url.params.get("filter", "") else httpx.Response(429)
    code, result = online(Broken(80, 10))(*RUN, "--estimate")
    assert code == 2 and "no estimate is possible" in result["error"]


def test_the_upper_limit_for_deeper_papers():
    papers = [work(f"W{number}", "A") for number in range(4)]
    for paper, cited in zip(papers, (0, 250, 1200, 9000)):
        paper.citation_count, paper.referenced_works = cited, [f"W9{number}" for number in range(130)]
    cost = estimate.next_level(papers, parse_expression("llm"), "both", Settings())
    assert (cost.lists, cost.searches) == (4 * 2 + 1 + 3 + 12 + 3, 3)
    assert estimate.next_level(papers, parse_expression("llm"), "backward", Settings()).searches == 0
