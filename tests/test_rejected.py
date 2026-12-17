"""Why papers were left out: the missing keyword groups, the abstracts, and words the filter may lack."""

import json
import sqlite3

import pytest

from citation_grapher.suggest import suggest_words
from citation_grapher.topics import parse_expression
from fakes import FILLER
from test_coverage import search, work  # noqa: F401 (search is a fixture)

KEYWORDS = ("--keywords", "(check, verify) AND (repair)")
PAPERS = [work("W1", "Check and repair"), work("W2", "Near", abstract=f"We verify. {FILLER}", cited=1),
          work("W3", "Far", abstract=f"Proteins. {FILLER}", cited=99), work("W4", "Other near", abstract=f"We repair. {FILLER}", cited=5),
          work("W5", "Fits", abstract=f"We check and repair. {FILLER}"), work("W6", "Nothing known", abstract=None)]
LINKS = [(f"W{number}", "W1") for number in range(2, 7)]


def ask(search, *command):
    code, answer, _ = search(PAPERS, LINKS, command=list(command))
    return code, answer


def test_rejected_papers_name_the_groups_they_lack(search, capsys):
    _, status, graph = search(PAPERS, LINKS, *KEYWORDS)
    assert graph["filter_groups"] == ["any of [check, verify]", "repair"]
    # One missing group comes before two, and then the better cited.
    assert [(item["id"], item["missing"]) for item in graph["rejected"]] == [
        ("openalex:W4", [0]), ("openalex:W2", [1]), ("openalex:W3", [0, 1])]
    report = open(status["files"]["REPORT.md"]).read().split("## Papers your keywords left out")[1]
    assert "- repair: 1" in report and "| Far | **2024** | **99** | 1 of 1 | any of \\[check, verify\\] and repair |" in report
    assert "repair" in open(status["files"]["rejected.csv"]).read().splitlines()[2]
    _, answer = ask(search, "papers", "--rejected")
    assert answer["papers"][1]["missing_groups"] == ["repair"] and "abstract" not in answer["papers"][1]
    _, answer = ask(search, "papers", "--rejected", "--abstracts")
    assert answer["papers"][1]["abstract"].startswith("We verify.")
    assert ask(search, "papers", "--abstracts")[0] == 2


def test_show_explains_a_paper_that_was_left_out(search):
    search(PAPERS, LINKS, *KEYWORDS)
    _, answer = ask(search, "show", "Near")
    assert (answer["in_graph"], answer["reason"], answer["missing_groups"]) == (False, "keywords", ["repair"])
    assert answer["abstract"].startswith("We verify.")
    assert ask(search, "show", "openalex:W6")[1]["reason"] == "no abstract"
    assert ask(search, "show", "W5")[1]["title"] == "Fits"
    assert ask(search, "show", "never found")[0] == 2


def test_a_run_made_before_this_existed_still_works(search, tmp_path):
    _, status, _ = search(PAPERS, LINKS, *KEYWORDS)
    with sqlite3.connect(f"{status['folder']}/state.db") as db:
        db.execute("DROP TABLE rejected_abstracts")
        exclusions = json.loads(db.execute("SELECT exclusions_json FROM runs").fetchone()[0])
        for item in exclusions:
            item.pop("missing", None)
        db.execute("UPDATE runs SET exclusions_json = ?", (json.dumps(exclusions),))
    assert ask(search, "render")[0] == 0
    _, answer = ask(search, "papers", "--rejected", "--abstracts")
    assert answer["papers"][0]["missing_groups"] is None and answer["papers"][0]["abstract"] is None
    assert "Lacks" not in open(status["files"]["REPORT.md"]).read()


def rejected(number, missing, words, links=1):
    return ({"id": f"P{number}", "title": f"Paper {number}", "missing": missing, "seed_links": links}, words)


def test_words_of_near_misses_are_suggested_for_the_group_they_lack():
    expression = parse_expression("(check) AND (repair)")
    rows = [*(rejected(n, [1], "Models check and then quickly amend steps. <b>Amend</b> errors!") for n in range(12)),
            *(rejected(n, [0, 1], "Proteins fold quickly.") for n in range(20, 50)),
            rejected(60, [1], "Unlinked zebra text", links=0)]
    papers, abstracts = [item for item, _ in rows], {item["id"]: text for item, text in rows}
    [found] = suggest_words(expression, papers, abstracts)
    words = [item["word"] for item in found["words"]]
    assert found["group"] == "repair" and any("amend" in word for word in words)
    assert found["words_of_other_groups"] == [{"word": "check", "papers": 12}]
    assert not any("quickly" == word or "check" in word.split() or "zebra" in word for word in words)
    assert found["near_misses"] == 12
    assert suggest_words(expression, papers[:9], abstracts) == []  # too few to say anything
    assert suggest_words(expression, papers, {}) == []


@pytest.mark.parametrize("missing", [None, []])
def test_papers_without_a_known_reason_are_not_used_for_suggestions(missing):
    items = [rejected(n, missing, "amend") for n in range(20)]
    assert suggest_words(parse_expression("a AND b"), [item for item, _ in items], {item["id"]: text for item, text in items}) == []
