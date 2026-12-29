import json
import re
from pathlib import Path

import pytest

import citation_grapher.core.runner as runner_module
from citation_grapher.cli import main
from citation_grapher.render.html import build_html
from citation_grapher.render.layout import ROWS_PER_COLUMN, assign_layers, place
from citation_grapher.render.report import build_report
from fakes import World


BASE = ["run", "--json", "--seeds", "W1", "--keywords", "unlearning", "--from", "2020", "--to", "2026", "--level", "2"]


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(runner_module, "OpenAlexClient", World)
    monkeypatch.chdir(tmp_path)


def call(capsys, *argv):
    code = main([*argv])
    return code, json.loads(capsys.readouterr().out)


def paper(identifier, *, seed=False, level=1, directions=(), cited=0, **fields):
    return {"id": identifier, "title": f"Paper {identifier}", "authors": ["Ada"], "year": 2024, "venue": None,
            "abstract": "Text", "doi": None, "arxiv_id": None, "openalex_id": None, "url": None, "seed": seed,
            "level": 0 if seed else level, "status": "seed" if seed else "matched", "keywords": [],
            "directions": list(directions), "from_seeds": [], "versions": [], "seed_links": 1, "title_keywords": [], "title_matches": False, "known": None, "publication": "unknown", "published_in": None, "cited_total": 1, "cited_in_graph": cited,
            "cites_in_graph": 0, "layer": 0, "x": 0, "y": 0, **fields}


def edge(source, target):
    return {"source": source, "target": target, "reported_by": ["openalex"]}


def test_layers_put_cited_work_left_and_citing_work_right():
    papers = [paper("S", seed=True), paper("OLD", directions=["backward"]), paper("NEW", directions=["forward"]),
              paper("OLDER", level=2, directions=["backward"]), paper("BOTH", directions=["backward", "forward"]),
              paper("LOOSE")]
    layers = assign_layers(papers, [edge("S", "OLD"), edge("NEW", "S"), edge("OLD", "OLDER"), edge("S", "BOTH")])
    assert layers == {"S": 0, "OLD": -1, "NEW": 1, "OLDER": -2, "BOTH": -1, "LOOSE": 1}
    positions, headings = place(papers, layers)
    assert positions["OLDER"][0] < positions["OLD"][0] < positions["S"][0] < positions["NEW"][0]
    assert [(item["layer"], item["papers"]) for item in headings] == [(-2, 1), (-1, 2), (0, 1), (1, 2)]


def test_long_layers_wrap_without_overlap():
    papers = [paper("S", seed=True)] + [paper(f"P{index}", level=1 + index % 2, directions=["forward"]) for index in range(999)]
    positions, _ = place(papers, assign_layers(papers, []))
    assert len(set(positions.values())) == 1000
    assert max(y for _, y in positions.values()) - min(y for _, y in positions.values()) <= ROWS_PER_COLUMN * 46


def test_run_writes_graph_page_and_report(capsys):
    code, status = call(capsys, *BASE)
    assert code == 0
    assert set(status["files"]) >= {"graph.html", "graph.json", "REPORT.md", "papers.csv", "graph.graphml"}
    graph = json.loads(Path(status["files"]["graph.json"]).read_text())
    by_id = {item["openalex_id"]: item for item in graph["papers"]}
    assert (by_id["W1"]["status"], by_id["W2"]["status"], "W6" in by_id) == ("seed", "matched", False)
    assert [item["title"] for item in graph["unchecked"]] == ["Untitled draft"]
    assert "Untitled draft" in Path(status["files"]["unchecked.csv"]).read_text()
    assert (by_id["W7"]["level"], by_id["W7"]["layer"], by_id["W2"]["cited_in_graph"]) == (2, -2, 1)
    page = Path(status["files"]["graph.html"]).read_text()
    assert not re.search("@@[A-Z]+@@", page)
    assert not re.search(r"""(?:src|href)\s*=\s*["']https?:""", page)


HOSTILE = '</script><script>alert(1)</script> @@SCRIPT@@ <img src=x onerror=alert(1)> [x](http://evil) | **b** `c`\n# H'


def hostile_graph():
    run = {"run": "r", "state": "partial", "outcome": "user_stopped", "levels_done": 1, "keyword_counts": [],
           "incomplete_because": [{"reason": "x", "count": 2, "meaning": "Some lookups failed."}],
           "seed_problems": [{"input": HOSTILE, "status": "excluded_by_year"}],
           "settings": {"keywords": "a", "keywords_explained": "any of [a]", "from": 2020, "to": 2026, "level": 1, "direction": "both"}}
    papers = [paper("S", seed=True, title=HOSTILE, authors=[HOSTILE], abstract=HOSTILE),
              paper("U", status="unchecked", cited=1, title=HOSTILE)]
    return {"run": run, "layers": [], "papers": papers, "citations": [edge("S", "U")], "possible_duplicates": [], "levelling": [], "your_list": {"new": 1, "already_yours": 0, "not_in_graph": [HOSTILE], "missing_why": [{"entry": HOSTILE, "left_out_because": None}],
                                                       "unclear": [{"entry": HOSTILE, "reason": "x"}]},
            "coverage": [{"id": "S", "title": HOSTILE, "seed": True, "level": 0, "citing": {"collected": 1, "known": 2, "note": "cut off"}, "references": None,
                          "databases": {"openalex": {"collected": 1, "known": 1}, "semantic_scholar": {"collected": 1, "complete": True},
                                        "both": 0, "only_openalex": 1, "only_semantic_scholar": 0}}],
            "databases": ["OpenAlex"], "filter_groups": [HOSTILE, "b"],
            "suggested_words": [{"group": HOSTILE, "near_misses": 5, "words": [{"word": HOSTILE, "papers": 3}],
                                 "words_of_other_groups": [{"word": HOSTILE, "papers": 3}],
                                 "other_names": [{"word": HOSTILE, "papers": 3}]}],
            "unchecked": [{"id": "N", "title": HOSTILE, "authors": [], "year": 2024, "url": None, "cited_total": None,
                           "reason": "no abstract", "missing": None, "level": 1, "seed_links": 1, "links": 1}],
            "rejected": [{"id": "R", "title": HOSTILE, "authors": [HOSTILE], "year": 2024, "url": None, "cited_total": None,
                          "reason": "keywords", "missing": [0], "level": 1, "seed_links": 1, "links": 1}]}


def test_hostile_paper_text_stays_data_in_the_page():
    page = build_html(hostile_graph())
    assert page.count("<script") == 3 and page.count("</script>") == 3
    assert "<img" not in page
    embedded = page.split('id="data">')[1].split("</script>")[0]
    assert json.loads(embedded)["papers"][0]["title"] == HOSTILE


def test_page_has_the_common_papers_button():
    page = build_html(hostile_graph())
    assert page.count('id="common"') == 1 and "$('common').addEventListener('click'" in page


def test_report_escapes_paper_text_and_lists_every_gap():
    report = build_report(hostile_graph())
    assert "\n# H" not in report and not re.search(r"(?<!\\)\]\(http", report) and not re.search(r"(?<!\\)<", report)
    gaps = report.split("## What is missing")[1]
    for expected in ("Some lookups failed. (2x)", "stopped before it finished", "1 paper without a usable abstract", "Seed not used"):
        assert expected in gaps


def test_papers_filters_and_sorts(capsys):
    call(capsys, *BASE)
    _, result = call(capsys, "papers", "--json", "--limit", "2")
    assert (result["total"], result["shown"]) == (5, 2)
    titles = lambda *argv: [item["title"] for item in call(capsys, "papers", "--json", *argv)[1]["papers"]]
    assert titles("--keyword", "unlearning", "--sort", "title") == [
        "Unlearning alpha", "Unlearning beta", "Unlearning delta", "Unlearning gamma"]
    assert titles("--unchecked") == ["Untitled draft"]
    assert "Untitled draft" not in titles()
    assert call(capsys, "papers", "--json", "--unchecked", "--sort", "title")[0] == 2
    assert titles("--level", "2") == ["Unlearning delta"]
    assert titles("--level", "0") == ["Seed paper W1"]
    assert titles("--text", "beta") == ["Unlearning beta"]
    assert titles("--seed", "W1", "--from", "2025") == []
    code, error = call(capsys, "papers", "--json", "--keyword", "nope")
    assert code == 2 and error["known_keywords"] == ["unlearning"]


def test_show_and_path(capsys):
    call(capsys, *BASE)
    _, result = call(capsys, "show", "--json", "alpha")
    assert result["cites"]["papers"][0]["title"] == "Unlearning delta"
    assert result["cited_by"]["papers"][0]["title"] == "Seed paper W1"
    assert "Machine unlearning" in result["abstract"]
    _, result = call(capsys, "path", "--json", "delta", "https://openalex.org/W3")
    assert [(step["title"], step.get("then")) for step in result["steps"]] == [
        ("Unlearning delta", "is cited by"), ("Unlearning alpha", "is cited by"),
        ("Seed paper W1", "cites"), ("Unlearning beta", None)]
    code, error = call(capsys, "show", "--json", "unlearning")
    assert code == 2 and len(error["candidates"]) == 4
    assert call(capsys, "show", "--json", "no such paper")[0] == 2


def test_questions_and_render_need_a_finished_run(capsys):
    call(capsys, *BASE, "--pause-at", "2")
    assert "must finish" in call(capsys, "papers", "--json")[1]["error"]
    assert "paused" in call(capsys, "render", "--json")[1]["error"]


def test_render_rebuilds_deleted_files(capsys):
    _, status = call(capsys, *BASE)
    page = Path(status["files"]["graph.html"])
    page.unlink()
    assert call(capsys, "render", "--json")[0] == 0
    assert page.is_file()


def test_incomplete_coverage_names_the_largest_gap():
    from citation_grapher.core.status import _incomplete

    result = _incomplete([
        {"reason": "application_collection_budget", "retrieved": 300, "known_total": 653, "parent": "a"},
        {"reason": "application_collection_budget", "retrieved": 300, "known_total": 310, "parent": "b"},
        {"reason": "application_collection_budget", "retrieved": 100, "known_total": None, "parent": "c"},
        {"reason": "something_new"},
    ])
    assert result[0]["largest_gap"] == {"paper": "a", "collected": 300, "known": 653}
    assert result[0]["count"] == 3 and "300 of 653" in result[0]["meaning"]
    assert result[1]["meaning"] == "something_new"
