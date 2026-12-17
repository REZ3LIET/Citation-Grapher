"""Suggestions of starting papers for a topic."""

import json

import httpx
import pytest

from citation_grapher.cli import main
from citation_grapher.inputs import resolver as resolver_module
from citation_grapher.providers.openalex import OpenAlexClient

TEXT = {"models": [0], **{f"word{number}": [number + 1] for number in range(30)}}


def record(number, title, cited, year=2025, doi=None, author="Ada Lovelace", text=TEXT):
    return {"id": f"https://openalex.org/W{number}", "title": title, "cited_by_count": cited, "publication_year": year, "doi": doi,
            "authorships": [{"author": {"display_name": author}}], "abstract_inverted_index": text}


@pytest.fixture
def ask(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("CITATION_GRAPHER_PROVIDER_MAX_RETRIES", "0")

    def run(answer, *options, topic="(self-correct*) AND (llm)"):
        asked = []

        def handler(request):
            asked.append(request.url.params["filter"])
            result = answer(asked[-1])
            return result if isinstance(result, httpx.Response) else httpx.Response(200, json={"results": result})

        class Real(OpenAlexClient):
            def __init__(self, url, timeout, **settings):
                super().__init__(url, timeout, transport=httpx.MockTransport(handler), sleeper=lambda _: None, **settings)
        monkeypatch.setattr(resolver_module, "OpenAlexClient", Real)
        code = main(["suggest", topic, "--from", "2025", "--to", "2026", *options, "--json"])
        return code, json.loads(capsys.readouterr().out), asked
    return run


TITLE = "LLM self-correction {}"


def usual(question):
    if '"survey"' in question:
        return [record(50, "A survey of medicine", 900, text={**TEXT, "self-correcting": [40], "llm": [41]}),
                record(51, "Self-correction of LLMs: a survey", 80), record(1, TITLE.format(1), 70)]
    if "publication_year" in question:
        return [record(n, TITLE.format(n), 50 - n) for n in range(1, 9)]
    return [record(n, TITLE.format(n), 500 - n, 2023) for n in (20, 21, 22, 23, 24, 25, 26)] + [
        record(99, "Protein folding", 1), record(30, TITLE.format(20).upper(), 3, doi="https://doi.org/10.48550/arxiv.1")]


def test_well_cited_recent_and_review_papers_are_suggested_once(ask, tmp_path):
    code, result, asked = ask(usual)
    titles = [paper["title"] for paper in result["papers"]]
    assert code == 0 and len(asked) == result["searches"] == 3 and len(titles) == len(set(titles)) == 6 + 5 + 2
    assert "Protein folding" not in titles
    by_title = {paper["title"]: paper for paper in result["papers"]}
    assert by_title[TITLE.format(1)]["why"] == ["recent", "review"]
    assert titles.index("Self-correction of LLMs: a survey") < titles.index("A survey of medicine")
    assert by_title[TITLE.format(2)]["seed"] and by_title[TITLE.format(2)]["publication"] in {"published", "preprint", "unknown"}
    assert asked[1].endswith("publication_year:2025-2026") and not (tmp_path / "citation-grapher-out").exists()


def test_abstracts_are_searched_when_few_titles_fit(ask):
    code, result, asked = ask(lambda question: usual(question) if question.startswith("title_and_abstract") else [])
    assert code == 0 and result["papers"] and [question.split(".")[0] for question in asked] == [
        "title", "title_and_abstract", "title", "title_and_abstract", "title_and_abstract"]


def test_nothing_found_is_an_answer(ask):
    code, result, _ = ask(lambda _: [])
    assert (code, result["papers"], result["not_answered"]) == (3, [], [])


@pytest.mark.parametrize("answer,topic,text", [
    (lambda _: httpx.Response(429), "llm", "allowance"), (lambda _: httpx.Response(400), "llm", "refuses"),
    (usual, "ai*", "three letters"), (usual, "(llm", "closing"),
])
def test_problems_are_explained(ask, answer, topic, text):
    code, result, _ = ask(answer, topic=topic)
    assert code == 2 and text in result["error"]


def test_a_search_that_is_not_answered_is_named(ask):
    code, result, _ = ask(lambda question: httpx.Response(503) if "survey" in question else usual(question))
    assert code == 0 and result["not_answered"] == ["review"] and len(result["papers"]) == 11
