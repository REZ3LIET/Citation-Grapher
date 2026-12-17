"""A second filter on a finished search, other names for a term, and the order of papers without an abstract."""

import csv

import pytest

from citation_grapher.suggest import other_names, suggest_words, typical_words
from citation_grapher.topics import parse_expression
from fakes import FILLER
from test_coverage import search, work  # noqa: F401 (search is a fixture)

PAPERS = [work("W1", "Unlearning seed"), work("W2", "Unlearning for reasoning"), work("W3", "Unlearning =cmd", abstract=f"Unlearning of maths. {FILLER}"),
          work("W4", "Unlearning in medicine"), work("W5", "Unlearning draft", abstract=None), work("W6", "Reasoning draft", abstract=None)]
LINKS = [(f"W{number}", "W1") for number in range(2, 7)]


def ask(search, *command):
    code, answer, _ = search(PAPERS, LINKS, command=["papers", *command])
    return code, answer


def test_a_second_filter_needs_no_search_and_can_be_saved(search, tmp_path):
    search(PAPERS, LINKS)
    code, answer = ask(search, "--filter", "reasoning, math*", "--save", "lists/narrow.csv", "--limit", "1")
    assert code == 0 and (answer["total"], answer["shown"], answer["seeds"]) == (2, 1, 0)
    assert answer["filter"] == "Keep papers that mention any of [reasoning, math*]"
    rows = list(csv.DictReader(open(tmp_path / "lists" / "narrow.csv")))
    assert answer["saved"] == str(tmp_path / "lists" / "narrow.csv") and len(rows) == 2  # all of them, not only those shown
    whole = list(csv.DictReader(open(next(tmp_path.glob("citation-grapher-out/*/papers.csv")))))
    assert list(rows[0]) == list(whole[0]) and all(row in whole for row in rows)
    _, answer = ask(search, "--filter", "reasoning, math*", "--title-only")
    assert [paper["title"] for paper in answer["papers"]] == ["Unlearning for reasoning"]


@pytest.mark.parametrize("options,problem", [
    (("--filter", "(a"), "not valid"), (("--save", "papers.txt"), ".csv"), (("--save", "there.csv"), "exists already"),
    (("--title-only",), "belongs to --filter"), (("--rejected", "--filter", "a"), "rejected.csv"), (("--unchecked", "--save", "a.csv"), "unchecked.csv"),
])
def test_what_does_not_work_is_explained_and_nothing_is_overwritten(search, tmp_path, options, problem):
    search(PAPERS, LINKS)
    (tmp_path / "there.csv").write_text("mine")
    code, answer = ask(search, *options)
    assert code == 2 and problem in answer["error"] and (tmp_path / "there.csv").read_text() == "mine"


def test_formulas_in_titles_are_escaped(search, tmp_path):
    papers = [work("W1", "Unlearning seed"), work("W2", "=HYPERLINK(1) unlearning")]
    search(papers, [("W2", "W1")])
    search(papers, [], command=["papers", "--save", "a.csv"])
    assert "'=HYPERLINK(1) unlearning" in (tmp_path / "a.csv").read_text()


def test_other_names_are_offered_for_language_models_only():
    [offer] = other_names(parse_expression("(unlearning) AND ((llm, reasoning model) NOT vlm)"))
    assert offer["number"] == 1 and "lrm" in offer["names"] and not {"reasoning model", "vlm"} & set(offer["names"])
    assert other_names(parse_expression("unlearning AND privacy")) == []
    assert other_names(parse_expression("unlearning NOT llm")) == []  # it is what the user does not want


def test_near_misses_show_how_much_another_name_would_bring_back():
    expression = parse_expression("(critique) AND (llm)")
    texts = {**{f"P{n}": "Large reasoning models critique their steps." for n in range(12)},
             **{f"Q{n}": "Proteins fold." for n in range(30)}}
    papers = [{"id": key, "title": "T", "missing": [1] if key[0] == "P" else [0, 1], "seed_links": 1} for key in texts]
    [found] = suggest_words(expression, papers, texts)
    assert found["other_names"] == [{"word": "reasoning model", "papers": 12}]
    assert "reasoning model" in {item["word"] for item in found["words"]}
    [few] = suggest_words(expression, papers[:3], texts)  # too few for words, but the names still help
    assert few["words"] == [] and few["other_names"][0]["papers"] == 3


def test_unchecked_papers_close_to_the_topic_come_first(search):
    assert typical_words(["Error repair"] * 5 + ["Proof"] * 5, ["Energy"] * 30) == {"error", "repair", "proof"}
    papers = [work("W1", "Check seed"), *(work(f"W1{n}", f"Check and repair errors {n}", abstract=f"Check repair. {FILLER}") for n in range(4)),
              *(work(f"W2{n}", f"Energy of buildings {n}", abstract=f"Energy. {FILLER}") for n in range(9)),
              work("W3", "Energy draft", abstract=None, cited=99), work("W4", "Draft on errors", abstract=None), work("W5", "Repair draft", abstract=None)]
    _, status, graph = search(papers, [(paper.openalex_id, "W1") for paper in papers[1:]], "--keywords", "(check) AND (repair)")
    assert [item["title"] for item in graph["unchecked"]] == ["Repair draft", "Draft on errors", "Energy draft"]
    assert graph["unchecked"][1]["words_like_matches"] == ["errors"]
    assert "| errors |" in open(status["files"]["REPORT.md"]).read()
