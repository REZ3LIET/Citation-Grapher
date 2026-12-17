"""Trying a filter on known papers, before a search."""

import json

import pytest

import citation_grapher.inputs.resolver as resolver_module
from citation_grapher.cli import main
from citation_grapher.filter_test import try_filter
from citation_grapher.topics import parse_expression
from fakes import FILLER
from test_inputs import Database, offline, work  # noqa: F401 (offline is a fixture)


def paper(title, words=""):
    return {"title": title, "abstract": f"{words} {FILLER}" if words is not None else None}


def test_each_group_is_counted_alone_and_together():
    test = try_filter(parse_expression("(check, verify) AND (revise, repair) AND (llm) NOT vision"), [
        paper("All", "check revise llm"), paper("One missing", "check llm"), paper("Two missing", "llm"),
        paper("Excluded", "check revise llm vision"), paper("No abstract", None), paper("Check and repair an LLM", None),
    ], 20)
    assert (test["tested"], test["pass"], test["fail"], test["no_abstract"]) == (5, 2, 3, 1)
    assert [(item["group"], item["stops"], item["stops_alone"]) for item in test["groups"]] == [
        ("any of [check, verify]", 1, 0), ("any of [revise, repair]", 2, 1), ("llm", 0, 0), ("none of [vision]", 1, 1)]
    assert test["failed"][-1] == {"title": "Two missing", "missing": ["any of [check, verify]", "any of [revise, repair]"]}
    assert test["not_tested"] == ["No abstract"]


@pytest.mark.parametrize("text,labels", [
    ("unlearning", ["unlearning"]), ("a, b", ["any of [a, b]"]), ("(a AND b) OR c", ["a AND b OR c"]),
    ("(a AND (b AND c))", ["a", "b", "c"]),
])
def test_groups_of_other_filters(text, labels):
    expression = parse_expression(text)
    assert expression.group_labels == labels
    assert expression.missing_groups("nothing", None) == list(range(len(labels)))


def call(capsys, *argv):
    code = main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def seeds_file(path, papers):
    path.write_text(json.dumps({"kind": "citation-grapher-seeds", "papers": [
        {"seed": f"W{number}", "canonical_id": f"openalex:W{number}", "year": 2024, **item} for number, item in enumerate(papers)]}))
    return str(path)


def test_a_seeds_file_is_tested_without_requests(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(Database, "resolve", lambda *_: pytest.fail("no request is needed"))
    path = seeds_file(tmp_path / "seeds.json", [paper("A", "unlearning"), paper("B", "other")])
    code, result = call(capsys, "validate", "unlearning", "--papers", path)
    assert code == 0 and (result["test"]["pass"], result["test"]["tested"]) == (1, 2)
    assert main(["validate", "unlearning", "--papers", path]) == 0
    out = capsys.readouterr().out
    assert "1 of 2 tested papers pass." in out and "Fails: B (lacks unlearning)" in out


def test_titles_are_looked_up_only_up_to_a_limit(capsys, tmp_path):
    (tmp_path / "mine.csv").write_text("Title\nLarge Language Model Unlearning\nUnknown paper\nThird paper\n")
    _, result = call(capsys, "validate", "unlearning", "--papers", "mine.csv", "--look-up", "2")
    assert result["test"]["by_input"] == [{"input": "mine.csv", "not_found": 1, "not_looked_up": 1, "tested": 1, "pass": 1, "no_abstract": 0}]
    _, result = call(capsys, "validate", "llm", "--papers", "mine.csv", "10.1/unlearning", "--look-up", "0")
    assert result["test"]["by_input"][0]["not_looked_up"] == 3


def test_missing_abstracts_are_looked_up(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(Database, "arxiv_papers", lambda _self, ids, consume: {"2401.00001": {"abstract": f"Unlearning {FILLER}"}}, raising=False)
    def refuse(*_):
        raise ValueError("no answer")
    monkeypatch.setattr(Database, "semantic_scholar_papers", refuse, raising=False)
    path = seeds_file(tmp_path / "seeds.json", [
        {**paper("A", None), "canonical_id": "doi:10.48550/arxiv.2401.00001"}, {**paper("B", None), "canonical_id": "doi:10.1234/b"}])
    _, result = call(capsys, "validate", "unlearning", "--papers", path)
    assert (result["test"]["pass"], result["test"]["tested"], result["test"]["no_abstract"]) == (1, 1, 1)


def test_resolve_saves_abstracts_for_the_test(capsys, tmp_path):
    call(capsys, "resolve", "10.5555/cited", "--out", "seeds.json")
    assert json.loads((tmp_path / "seeds.json").read_text())["papers"][0]["abstract"] == "Abstract"


def test_a_filter_that_is_not_valid_is_not_tested(capsys):
    code, result = call(capsys, "validate", "(a", "--papers", "missing.csv")
    assert code == 2 and "test" not in result
