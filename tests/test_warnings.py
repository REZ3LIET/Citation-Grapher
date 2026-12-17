"""What a run tells without being asked: seeds nobody cites, where runs are, and what became of the user's list."""

import json

from citation_grapher.cli import main
from citation_grapher.ranking import ranked
from fakes import FILLER
from test_coverage import OFF_TOPIC, World, search, work  # noqa: F401 (search is a fixture)

NOBODY = {"provider": "semantic_scholar", "retrieved": 0, "known_total": None, "capped": False, "reason": None, "failed": False,
          "provider_attempts": [{"provider": "openalex", "known_total": 0}, {"provider": "semantic_scholar", "known_total": None}]}


class Uncited(World):
    def forward(self, paper, *arguments):
        found, report = super().forward(paper, *arguments)
        return (found, report) if found else (found, dict(NOBODY))


PAPERS = [work("W1", "Unlearning | one"), work("W2", "Unlearning two"), work("W3", "Unlearning three")]


def test_a_seed_that_nobody_cites_is_named_at_the_top(search):
    _, status, graph = search(PAPERS, [("W3", "W2"), ("W1", "W3")], seeds=("W1", "W2"), base=Uncited)
    assert status["seeds_without_citing_papers"] == ["Unlearning | one"] and status["state"] == "completed"
    report = open(status["files"]["REPORT.md"]).read()
    assert "cites *Unlearning \\| one*" in report.split("## Search")[0]
    assert "| Unlearning \\| one | none known | 1 of 1 (100%) |" in report and "of unknown" not in report


def test_a_failed_or_skipped_lookup_is_not_called_uncited(search):
    class Failing(World):
        def forward(self, *_):
            raise RuntimeError("down")
    for options, base in (((), Failing), (("--direction", "backward"), Uncited)):
        _, status, _ = search(PAPERS, [("W1", "W3")], *options, base=base)
        assert status["seeds_without_citing_papers"] == []


def test_status_says_where_it_looked(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["status", "--all", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["looked_in"] == str(tmp_path / "citation-grapher-out") and "--out-dir" in answer["hint"]
    assert main(["status", "--all"]) == 0 and str(tmp_path) in capsys.readouterr().out
    assert main(["status"]) == 2
    error = capsys.readouterr().err
    assert str(tmp_path) in error and "--out-dir" in error


def test_papers_of_the_users_list_that_the_filter_left_out_are_counted(search, tmp_path, capsys):
    (tmp_path / "mine.txt").write_text("Cell biology\nhttps://openalex.org/W5\nNever found\nNo abstract\n")
    papers = [*PAPERS, work("W4", "Cell Biology", abstract=OFF_TOPIC), work("W5", "Proteins", abstract=OFF_TOPIC), work("W6", "No abstract", abstract=None)]
    _, status, _ = search(papers, [(f"W{number}", "W1") for number in range(2, 7)], "--known", "mine.txt")
    assert (status["your_list"]["not_in_graph"], status["your_list"]["found_but_left_out"]) == (4, 3)
    assert open(status["your_list"]["not_in_graph_file"]).read().splitlines()[1:] == [
        "Cell biology,keywords", "https://openalex.org/W5,keywords", "Never found,", "No abstract,no abstract"]
    assert "3 of these were found, but left out by your filter" in open(status["files"]["REPORT.md"]).read()
    assert main(["known", "--clear", "--json"]) == 0
    assert "not_in_graph.csv" not in json.dumps(json.loads(capsys.readouterr().out))
    assert not (tmp_path / "citation-grapher-out" / status["run"] / "not_in_graph.csv").exists()


def test_unchecked_papers_come_last_in_the_default_order():
    def paper(name, **values):
        return {"id": name, "title": name, "status": "matched", "seed_links": 1, "title_keywords": [], "cited_in_graph": 0,
                "cited_total": 0, "title_matches": False, "keywords": [], **values}
    papers = [paper("survey", status="unchecked", seed_links=4, cited_total=9000), paper("plain", cited_in_graph=5),
              paper("titled", title_keywords=["a"]), paper("linked", seed_links=2)]
    assert [item["id"] for item in ranked(papers)] == ["linked", "titled", "plain", "survey"]
    assert ranked(papers, "keyword-match")[-1]["id"] == "survey" and ranked(papers, "cited-total")[0]["id"] == "survey"
