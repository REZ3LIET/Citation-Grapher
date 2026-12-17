"""What a run counts, merges, leaves out and reports, on small hand-made citation worlds."""

import copy
import json

import pytest

import citation_grapher.core.runner as runner_module
from citation_grapher.cli import main
from citation_grapher.providers import Work
from fakes import FILLER


def work(identifier, title, *, abstract=f"Unlearning. {FILLER}", authors=("Ada Lovelace",), year=2024, cited=1, refs=()):
    return Work(
        canonical_id=f"openalex:{identifier}", openalex_id=identifier, doi=None, arxiv_id=None, title=title,
        authors=list(authors), year=year, venue=None, abstract=abstract, url=None, citation_count=cited,
        referenced_works=list(refs), raw={},
    )


OFF_TOPIC = f"Proteins. {FILLER}"


class World:
    """`papers` by ID and `links` as (citing, cited). Subclasses may break lookups."""

    papers: dict = {}
    links: list = []
    calls: list = []
    seeds_asked: list = []
    resolved: dict = {}

    def __init__(self, *_args, **_kwargs):
        pass

    def close(self):
        pass

    def resolve(self, value, consume):
        consume()
        self.seeds_asked.append(value)
        return copy.deepcopy(self.papers.get(value))

    def resolve_many(self, values, consume):
        consume()
        self.seeds_asked.append(tuple(values))
        return {value: copy.deepcopy(self.papers[value]) for value in values if value in self.papers}

    def answer(self, identifiers):
        found = [copy.deepcopy(self.papers[item]) for item in dict.fromkeys(identifiers)]
        return found, {"retrieved": len(found), "known_total": len(found), "capped": False, "reason": None}

    @staticmethod
    def ids(paper):
        return paper.openalex_ids

    def backward(self, paper, _limit, consume):
        consume()
        self.calls.append(("backward", tuple(self.ids(paper))))
        return self.answer(cited for citing, cited in self.links if citing in self.ids(paper))

    def forward(self, paper, _first, _last, _pages, _limit, consume):
        consume()
        self.calls.append(("forward", tuple(self.ids(paper))))
        return self.answer(citing for citing, cited in self.links if cited in self.ids(paper))

    def semantic_scholar_citing(self, _paper, _pages, _consume):
        return [], {"provider": "semantic_scholar", "retrieved": 0, "unsupported": True}


@pytest.fixture
def search(monkeypatch, tmp_path, capsys):
    """Run a search on a made-up world. Returns the exit code, the status and the graph."""
    monkeypatch.chdir(tmp_path)

    def run(papers, links, *options, seeds=("W1",), base=World, command=None):
        world = type("ThisWorld", (base,), {
            "papers": {item.openalex_id: item for item in papers}, "links": links, "calls": [], "seeds_asked": []})
        monkeypatch.setattr(runner_module, "OpenAlexClient", world)
        argv = command or ["run", "--seeds", *seeds, "--keywords", "unlearning", "--from", "2020", "--to", "2026"]
        code = main([*argv, *options, "--json"])
        status = json.loads(capsys.readouterr().out)
        path = status.get("files", {}).get("graph.json")
        run.world = world
        return code, status, json.loads(open(path, encoding="utf-8").read()) if path else None
    return run


def edges(graph):
    return {(item["source"].removeprefix("openalex:"), item["target"].removeprefix("openalex:")) for item in graph["citations"]}


def level_counts(status):
    return [{key: item[key] for key in ("checked", "matched", "unchecked", "rejected", "found_again")}
            for item in status["keyword_counts"]]


def found(status):
    """Papers that belong in the graph."""
    kept = sum(item["matched"] for item in status["keyword_counts"])
    return kept + (status["papers_unchecked"] if status["unchecked_are_in_the_graph"] else 0)


# --- counts ------------------------------------------------------------------------------


# Two seeds that cite each other; the second does not match the filter. Level 2 leads back to level 1.
LOOP = [work("W1", "Unlearning one"), work("W2", "Proteins", abstract=OFF_TOPIC), work("W3", "Unlearning three"),
        work("W4", "No abstract", abstract=None), work("W5", "Unlearning five"), work("W6", "Cells", abstract=OFF_TOPIC)]
LOOP_LINKS = [("W1", "W2"), ("W1", "W3"), ("W2", "W3"), ("W2", "W4"), ("W1", "W6"), ("W3", "W5"), ("W5", "W4"), ("W5", "W1")]


def test_counts_add_up_and_papers_found_again_are_counted_apart(search):
    code, status, graph = search(LOOP, LOOP_LINKS, "--level", "2", "--include-unchecked", seeds=("W1", "W2"))
    assert code == 0
    # Level 1 finds W3, W4, W5 and W6, and meets both seeds again. Level 2 only meets known papers.
    assert level_counts(status) == [
        {"checked": 4, "matched": 2, "unchecked": 1, "rejected": 1, "found_again": 2},
        {"checked": 0, "matched": 0, "unchecked": 0, "rejected": 0, "found_again": 5},
    ]
    assert status["papers_kept"] == 5 == status["seeds"] + found(status)
    # A citation between seeds is kept although the cited seed does not match the filter.
    assert edges(graph) == {(a, b) for a, b in LOOP_LINKS if "W6" not in (a, b)}


def test_a_seed_is_never_listed_as_rejected(search, tmp_path):
    _, status, _ = search(LOOP, LOOP_LINKS, seeds=("W1", "W2"))
    excluded = json.loads(open(status["files"]["run_metadata.json"]).read())["exclusions"]
    assert [(item["reason"], item["value"]) for item in excluded] == [
        ("keyword_mismatch", "openalex:W6"), ("no_abstract", "openalex:W4")]


def test_found_again_papers_do_not_use_the_maximum(search):
    code, status, graph = search(LOOP, [*LOOP_LINKS, ("W1", "W4")], "--max-papers", "3", "--include-unchecked", seeds=("W1", "W2"))
    assert code == 4 and status["papers_kept"] == 3
    # One of two relevant papers was added; nothing disappears from the account.
    assert status["papers_not_added"] == 1
    counts = status["keyword_counts"][0]
    assert status["papers_kept"] == status["seeds"] + counts["matched"] + counts["unchecked"] - status["papers_not_added"]
    assert ("W1", "W2") in edges(graph)
    report = open(status["files"]["REPORT.md"]).read()
    assert "found but not added" in report


def test_papers_waiting_at_a_pause_are_new_ones(search):
    code, status, _ = search(LOOP, LOOP_LINKS, "--pause-at", "3", "--include-unchecked", seeds=("W1", "W2"))
    assert (code, status["state"], status["papers_kept"], status["papers_waiting"]) == (3, "paused", 3, 2)
    code, status, _ = search(LOOP, LOOP_LINKS, command=["continue"])
    assert code == 0 and status["papers_kept"] == 5 == status["seeds"] + found(status)


def test_report_shows_what_each_level_added(search):
    _, status, _ = search(LOOP, LOOP_LINKS, "--level", "2", "--include-unchecked", seeds=("W1", "W2"))
    report = open(status["files"]["REPORT.md"]).read()
    table = report.split("## What each level added")[1]
    assert "| 1 | 4 | 3 | 2 | 3 |" in table and "| 2 | 0 | 0 | 5 | 0 |" in table
    assert "**Level 1: no statement**, because the citations of fewer than 5 papers were followed." in table


def test_report_says_whether_the_search_levels_off(search):
    seeds = [work(f"W1{number}", f"Unlearning seed {number}", authors=[f"Author {number}"]) for number in range(5)]
    papers = [*seeds, work("W1", "Unlearning shared"), work("W2", "Unlearning lone")]
    links = [*((f"W1{number}", "W1") for number in range(5)), ("W10", "W2")]
    names = [item.openalex_id for item in seeds]
    _, status, graph = search(papers, links, seeds=names)
    report = open(status["files"]["REPORT.md"]).read()
    assert "**Level 1: levelling off.** On average, a starting paper is linked to 1.2 of the papers found here, " \
           "and 0.2 of them (17%) are linked to no other starting paper." in report
    assert graph["levelling"][0]["result"] == "levelling off"
    _, status, graph = search(papers, links, "--max-papers", "6", seeds=names)
    assert "no statement**, because the search ended before" in open(status["files"]["REPORT.md"]).read()


def test_older_runs_warn_about_citations_that_may_be_reversed(search, tmp_path, capsys):
    import sqlite3
    _, status, graph = search(LOOP, LOOP_LINKS, "--level", "2", seeds=("W1", "W2"))
    assert "older version" not in open(status["files"]["REPORT.md"]).read()
    with sqlite3.connect(f"{status['folder']}/state.db") as db:
        for identifier, text in db.execute("select id, provenance_json from papers").fetchall():
            provenance = json.loads(text)
            provenance.pop("links", None)
            provenance.update(parents=["a", "b"], directions=["backward", "forward"])
            db.execute("update papers set provenance_json=? where id=?", (json.dumps(provenance), identifier))
    main(["render", "--json"])
    assert "older version that could reverse some citations" in open(status["files"]["REPORT.md"]).read()


# --- duplicates --------------------------------------------------------------------------


TITLE = "Safety Alignment via Constrained Knowledge Unlearning"
COMMON = "Machine Unlearning in Large Language Models"
VERSIONS = [
    work("W1", "Unlearning one"), work("W2", TITLE, authors=["Zesheng Shi", "Yucheng Zhou"], cited=27, refs=["W8"]),
    work("W3", TITLE.upper(), authors=["Zhou, Yucheng", "Someone Else"], cited=9, refs=["W9"]),
    # The same title by other people is another paper.
    work("W4", COMMON, authors=["Kongyang Chen"]), work("W5", COMMON, authors=["Shreya Agarwal"]),
    work("W6", "Unlearning six"), work("W7", "Unlearning seven"), work("W8", "Unlearning eight"), work("W9", "Unlearning nine"),
]
VERSION_LINKS = [("W2", "W1"), ("W3", "W1"), ("W4", "W1"), ("W5", "W1"), ("W6", "W2"), ("W7", "W3"), ("W1", "W8"), ("W1", "W9")]


def names(graph):
    return {item["id"].removeprefix("openalex:") for item in graph["papers"]}


def test_versions_are_merged_and_other_papers_with_the_same_title_are_not(search):
    _, status, graph = search(VERSIONS, VERSION_LINKS)
    assert names(graph) == {"W1", "W2", "W4", "W5", "W8", "W9"}
    merged = next(item for item in graph["papers"] if item["id"] == "openalex:W2")
    assert [item["canonical_id"] for item in merged["versions"]] == ["openalex:W3"]
    assert merged["cited_total"] == 27  # the highest, because one paper may cite both versions
    # The reference lists of both versions count.
    assert {("W2", "W8"), ("W2", "W9")} <= edges(graph)
    assert status["keyword_counts"][0]["versions_merged"] == 1
    assert status["papers_kept"] == status["seeds"] + found(status)
    assert "1 extra version of a paper merged" in open(status["files"]["REPORT.md"]).read()


def test_citing_both_versions_is_one_citation(search):
    papers = [*VERSIONS, work("W11", "Unlearning eleven", refs=["W2", "W3", "W2"])]
    code, status, graph = search(papers, [*VERSION_LINKS, ("W11", "W1")])
    assert code == 0 and status["error"] is None
    assert [pair for pair in edges(graph) if pair[0] == "W11"].count(("W11", "W2")) == 1
    assert len(graph["citations"]) == len(edges(graph))


def test_next_level_looks_up_every_version_in_one_request(search):
    _, _, graph = search(VERSIONS, VERSION_LINKS, "--level", "2")
    assert ("forward", ("W2", "W3")) in search.world.calls
    assert not any(ids in (("W2",), ("W3",)) for _, ids in search.world.calls)
    assert {("W6", "W2"), ("W7", "W2")} <= edges(graph)


def test_a_version_of_a_seed_joins_the_seed(search):
    papers = [*VERSIONS, work("W10", "Unlearning one", cited=50)]
    _, status, graph = search(papers, [*VERSION_LINKS, ("W2", "W10"), ("W10", "W9"), ("W6", "W10"), ("W10", "W2")], "--level", "2")
    assert "W10" not in names(graph)
    seed = next(item for item in graph["papers"] if item["seed"])
    assert (seed["id"], seed["cited_total"], seed["versions"][0]["openalex_id"]) == ("openalex:W1", 50, "W10")
    assert ("W1", "W2") in edges(graph) and status["seeds"] == 1
    assert status["papers_kept"] == status["seeds"] + found(status)


def test_two_versions_given_as_seeds_become_one(search):
    _, status, graph = search(VERSIONS, VERSION_LINKS, seeds=("W2", "W3"))
    assert status["seeds"] == 1 and {"W1", "W6", "W7"} <= names(graph) and "W3" not in names(graph)


def test_a_version_found_at_a_later_level_is_merged(search):
    links = [("W2", "W1"), ("W6", "W2"), ("W3", "W6"), ("W7", "W6")]
    _, status, graph = search(VERSIONS, links, "--level", "3")
    assert names(graph) == {"W1", "W2", "W6", "W7"} and ("W2", "W6") in edges(graph)
    assert status["papers_kept"] == status["seeds"] + found(status)


def test_the_year_range_still_applies_to_each_version(search):
    papers = [*VERSIONS[:2], work("W3", TITLE, authors=["Yucheng Zhou"], year=2019, refs=["W9"]), *VERSIONS[3:]]
    _, status, graph = search(papers, VERSION_LINKS)
    assert next(item for item in graph["papers"] if item["id"] == "openalex:W2")["versions"] == []
    assert ("W2", "W9") not in edges(graph)


# An old seed with references and citing papers from before, in and after the years that are searched.
OLD_SEED = [work("W1", "Unlearning seed", year=2024), work("W2", "Unlearning old reference", year=2021),
            work("W3", "Unlearning same year", year=2024), work("W4", "Unlearning new", year=2025),
            work("W5", "Unlearning newer", year=2026)]
OLD_SEED_LINKS = [("W1", "W2"), ("W3", "W1"), ("W4", "W1"), ("W5", "W1"), ("W5", "W4")]


@pytest.mark.parametrize("direction", ["forward", "both"])
def test_a_seed_from_before_the_years_finds_the_papers_that_cite_it(search, direction):
    code, status, graph = search(OLD_SEED, OLD_SEED_LINKS, "--from", "2025", "--direction", direction)
    assert (code, status["state"], status["seed_problems"]) == (0, "completed", [])
    assert names(graph) == {"W1", "W4", "W5"}  # the years still apply to every paper found
    assert {("W4", "W1"), ("W5", "W1")} <= edges(graph)


def test_a_seed_from_after_the_years_finds_the_papers_it_cites(search):
    code, _, graph = search(OLD_SEED, OLD_SEED_LINKS, "--to", "2022")
    assert code == 0 and names(graph) == {"W1", "W2"} and ("W1", "W2") in edges(graph)


def test_another_version_of_an_old_seed_is_merged_whatever_its_year(search):
    papers = [*OLD_SEED, work("W6", "Unlearning seed", year=2023), work("W7", "Unlearning next", year=2026)]
    links = [*OLD_SEED_LINKS, ("W7", "W6"), ("W7", "W4")]
    _, _, graph = search(papers, links, "--from", "2025", "--level", "3")
    assert names(graph) == {"W1", "W4", "W5", "W7"}
    assert ("W7", "W1") in edges(graph)


def test_a_seed_without_a_year_is_reported(search):
    code, status, _ = search([work("W1", "Unlearning seed", year=None)], [])
    assert code == 1 and status["seed_problems"][0]["status"] == "missing_publication_year"
    assert "publication year" in status["error"]


def test_an_abstract_is_taken_from_a_version_that_matches(search):
    for other, expected in ((f"Unlearning. {FILLER}", "matched"), (OFF_TOPIC, "unchecked")):
        papers = [work("W1", "Unlearning one"), work("W2", "A study", abstract=None), work("W3", "A study", abstract=other)]
        _, status, graph = search(papers, [("W2", "W1"), ("W3", "W1")])
        assert names(graph) == ({"W1", "W2"} if expected == "matched" else {"W1"})
        assert [item["id"] for item in graph["unchecked"]] == ([] if expected == "matched" else ["openalex:W2"])
        counts = status["keyword_counts"][0]
        assert (counts["matched"], counts["unchecked"]) == ((1, 0) if expected == "matched" else (0, 1))


@pytest.mark.parametrize("options", [(), ("--pause-at", "4")])
def test_an_interrupted_run_ends_the_same(search, options):
    links = [*VERSION_LINKS, ("W3", "W6")]
    _, _, expected = search(VERSIONS, links, "--level", "2", "--name", "whole")
    for stop_at in range(1, 12):
        class Interrupted(World):
            def answer(self, identifiers):
                if len(self.calls) == stop_at and not type(self).__dict__.get("done"):
                    type(self).done = True
                    raise KeyboardInterrupt
                return super().answer(identifiers)
        code, status, graph = search(VERSIONS, links, "--level", "2", *options, "--name", f"part-{stop_at}", base=Interrupted)
        assert status["state"] in ("interrupted", "paused") or stop_at > 10
        while status["state"] in ("interrupted", "paused"):
            command = "resume" if status["state"] == "interrupted" else "continue"
            code, status, graph = search(VERSIONS, links, command=[command])
        assert names(graph) == names(expected) and edges(graph) == edges(expected)
        assert status["papers_kept"] == status["seeds"] + found(status)


def test_similar_titles_are_reported_and_not_merged(search):
    papers = [work("W1", "Unlearning one"),
              work("W2", "Efficiently Serving LLM Reasoning Programs with Certaindex", authors=["Yichao Fu"]),
              work("W3", "Efficiently Scaling LLM Reasoning with Certaindex", authors=["Yichao Fu"]),
              work("W4", "Efficiently Scaling LLM Reasoning with Certaindexes", authors=["Someone Else"])]
    _, status, graph = search(papers, [("W2", "W1"), ("W3", "W1"), ("W4", "W1")])
    assert names(graph) == {"W1", "W2", "W3", "W4"}
    assert [item["papers"] for item in graph["possible_duplicates"]] == [["openalex:W2", "openalex:W3"]]
    assert "They were not merged" in open(status["files"]["REPORT.md"]).read()


def test_generic_titles_and_missing_authors_are_never_merged():
    from citation_grapher.discovery.versions import same_paper
    assert not same_paper(work("W1", "Untitled"), work("W2", "Untitled"))
    assert not same_paper(work("W1", "Editorial"), work("W2", "Editorial"))
    assert not same_paper(work("W1", TITLE, authors=[]), work("W2", TITLE, authors=[]))
    assert same_paper(work("W1", TITLE, authors=["Wang, Zixin"]), work("W2", TITLE, authors=["Zixin Wang"]))


def test_a_merged_paper_is_found_by_the_id_of_either_version(search, capsys):
    search(VERSIONS, VERSION_LINKS)
    main(["show", "W3", "--json"])
    assert json.loads(capsys.readouterr().out)["id"] == "openalex:W2"


# --- how well the area was searched ----------------------------------------------------------


def rows(status, name):
    import csv
    with open(status["files"][name], newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


REJECTS = [work("W1", "Unlearning one"), work("W2", "Unlearning two"), work("W3", "Unlearning three"),
           work("W4", "Forgetting in networks", abstract=OFF_TOPIC, cited=5), work("W5", "Proteins", abstract=OFF_TOPIC, cited=900),
           work("W6", "Old unlearning", year=1999), work("W7", "=cmd|evil", abstract=OFF_TOPIC, cited=None)]
REJECT_LINKS = [("W1", "W4"), ("W4", "W2"), ("W3", "W4"), ("W1", "W5"), ("W2", "W6"), ("W1", "W3"), ("W3", "W7")]


def test_rejected_papers_can_be_reviewed(search, capsys):
    _, status, _ = search(REJECTS, REJECT_LINKS, "--level", "2", seeds=("W1", "W2"))
    main(["papers", "--rejected", "--json"])
    result = json.loads(capsys.readouterr().out)
    # W4 was met by two seeds and again at level 2, and is listed once, before a more cited paper.
    assert [(item["title"], item["seed_links"], item["links"], item["cited_total"]) for item in result["papers"]] == [
        ("Forgetting in networks", 2, 3, 5), ("Proteins", 1, 1, 900), ("=cmd|evil", 0, 1, None)]
    assert (result["total"], result["left_out_by_year"]) == (3, 1)
    assert sum(item["rejected"] for item in status["keyword_counts"]) == 3
    listed = rows(status, "rejected.csv")
    assert [(item["title"], item["year"], item["citations_total"], item["reason"]) for item in listed] == [
        ("Forgetting in networks", "2024", "5", "keywords"), ("Proteins", "2024", "900", "keywords"),
        ("'=cmd|evil", "2024", "", "keywords"), ("Old unlearning", "1999", "1", "years")]
    report = open(status["files"]["REPORT.md"]).read().split("## Papers your keywords left out")[1]
    assert "| Forgetting in networks | **2024** | **5** | 2 of 2 |" in report and "| **unknown** |" in report
    assert "Forgetting" not in open(status["files"]["graph.html"]).read()
    main(["papers", "--rejected", "--text", "forgetting", "--limit", "0"])
    assert "linked to 2 seeds, cited 5x overall" in capsys.readouterr().out
    assert main(["papers", "--rejected", "--keyword", "unlearning"]) == 2


def test_coverage_of_each_starting_paper(search):
    class Uneven(World):
        def forward(self, paper, *args):
            found, report = super().forward(paper, *args)
            if paper.openalex_id == "W1":
                return found, {**report, "retrieved": 300, "known_total": 8554, "capped": True, "reason": "page_or_candidate_budget"}
            if paper.openalex_id == "W2":
                return [], {"retrieved": 0, "failed": True, "reason": "ReadTimeout"}
            return found, report
    code, status, graph = search(REJECTS, REJECT_LINKS, "--level", "2", seeds=("W1", "W2"), base=Uneven)
    assert code == 4
    assert [(item["title"], item["citing"]["note"]) for item in graph["coverage"]] == [
        ("Unlearning two", "lookup failed"), ("Unlearning one", "cut off"), ("Unlearning three", None)]
    report = open(status["files"]["REPORT.md"]).read().split("## How well this was searched")[1]
    assert "| Unlearning one | 300 of 8,554 (3%), cut off | 3 of 3 (100%) |" in report
    assert "| Unlearning two | 0 of unknown, lookup failed | 1 of 1 (100%) |" in report
    assert "All 3 papers that were followed are in `coverage.csv`" in report
    table = rows(status, "coverage.csv")
    assert [(item["citing_papers_collected"], item["citing_papers_known"], item["citing_papers_note"]) for item in table] == [
        ("0", "", "lookup failed"), ("300", "8554", "cut off"), ("1", "1", "")]


def test_a_direction_that_was_not_asked_for_is_not_called_empty(search):
    _, status, _ = search(REJECTS, REJECT_LINKS, "--direction", "backward")
    assert "| Unlearning one | not searched | 3 of 3 (100%) |" in open(status["files"]["REPORT.md"]).read()


def test_an_older_run_without_saved_titles_says_so(search):
    import sqlite3
    _, status, _ = search(REJECTS, REJECT_LINKS)
    with sqlite3.connect(f"{status['folder']}/state.db") as db:
        db.execute("update runs set exclusions_json=?", (json.dumps(
            [{"reason": "keyword_mismatch", "value": "doi:10.1/x", "level": 1}]),))
    assert main(["render"]) == 0
    assert "saved only their IDs" in open(status["files"]["REPORT.md"]).read()
    assert main(["papers", "--rejected"]) == 0


def test_thousands_of_rejected_papers_stay_fast(search):
    import time
    papers = [work(f"W{number}", f"Unlearning seed {number}") for number in range(1, 21)]
    papers += [work(f"W{number}", f"Cells {number}", abstract=OFF_TOPIC) for number in range(100, 6100)]
    links = [(f"W{number}", f"W{100 + (number - 1) * 300 + item}") for number in range(1, 21) for item in range(300)]
    started = time.monotonic()
    _, status, _ = search(papers, links, seeds=[f"W{number}" for number in range(1, 21)])
    assert status["keyword_counts"][0]["rejected"] == 6000
    print("seconds", time.monotonic() - started)
    assert time.monotonic() - started < 20


# --- rankings and spreadsheets ---------------------------------------------------------------


RANKED = [work("W1", "Unlearning one"), work("W2", "Unlearning two"),
          work("W3", "A study", cited=900, year=2021), work("W4", "Unlearning in graphs", cited=3, year=2026, refs=["W3"]),
          work("W5", "Famous unlearning", cited=None, year=2025, refs=["W3"]), work("W6", "=Another study", cited=0, year=2022, refs=["W3"])]
RANKED_LINKS = [("W1", "W3"), ("W4", "W1"), ("W4", "W2"), ("W5", "W2"), ("W6", "W1"), ("W5", "W3"), ("W6", "W3"), ("W4", "W3")]


def test_signals_and_orders(search, capsys):
    _, status, graph = search(RANKED, RANKED_LINKS, seeds=("W1", "W2"))
    signals = {item["openalex_id"]: (item["seed_links"], item["title_keywords"], item["title_matches"], item["cited_in_graph"])
               for item in graph["papers"]}
    assert signals == {"W1": (0, ["unlearning"], True, 2), "W2": (0, ["unlearning"], True, 2), "W3": (1, [], False, 4),
                       "W4": (2, ["unlearning"], True, 0), "W5": (1, ["unlearning"], True, 0), "W6": (1, [], False, 0)}

    def order(*argv):
        capsys.readouterr()
        main(["papers", "--json", *argv])
        return [item["id"].removeprefix("openalex:") for item in json.loads(capsys.readouterr().out)["papers"]]
    assert order() == order("--sort", "seed-links") == ["W4", "W5", "W3", "W6", "W1", "W2"]
    assert order("--sort", "keyword-match")[:2] == ["W4", "W5"]
    assert order("--sort", "cited-here")[0] == order("--sort", "cited-total")[0] == "W3"
    assert order("--sort", "newest")[:2] == ["W4", "W5"]

    listed = rows(status, "papers.csv")
    assert list(listed[0])[:6] == ["title", "authors", "year", "citations_total", "citations_in_graph", "seed_links"]
    assert [item["paper_id"].removeprefix("openalex:") for item in listed] == order()
    by_title = {item["title"]: item for item in listed}
    assert by_title["Famous unlearning"]["citations_total"] == "" and by_title["'=Another study"]["citations_total"] == "0"
    assert by_title["Unlearning in graphs"]["title_matches_filter"] == "yes"
    report = open(status["files"]["REPORT.md"]).read()
    closest = report.split("## Closest to your starting papers")[1].split("## Most cited")[0]
    assert "| 1 | Unlearning in graphs (Ada Lovelace) | **2026** | **0** | **3** | 2 of 2 |" in closest


def test_one_starting_paper_needs_no_closeness_list(search):
    _, status, _ = search(RANKED, RANKED_LINKS)
    report = open(status["files"]["REPORT.md"]).read()
    assert "Closest to your starting papers" not in report and "| **2021** | **" in report


def test_a_graph_from_an_older_version_explains_how_to_rebuild_it(search, capsys):
    _, status, _ = search(RANKED, RANKED_LINKS)
    path = status["files"]["graph.json"]
    graph = json.loads(open(path).read())
    open(path, "w").write(json.dumps({**graph, "format": 1}))
    assert main(["papers"]) == 2
    assert f"citation-grapher render --run {status['run']}" in capsys.readouterr().err
    assert main(["render"]) == 0 and main(["papers"]) == 0


# --- papers the user already has -------------------------------------------------------------


def owned(graph):
    return {item["openalex_id"] for item in graph["papers"] if item["known"]}


def test_known_list_marks_what_is_new(search, tmp_path, capsys):
    (tmp_path / "library.bib").write_text(
        "@article{a, title={UNLEARNING in {Graphs}}}\n@article{b, title={Unlearning one}}\n@article{c, title={Never found}}\n")
    (tmp_path / "more.csv").write_text("Paper Link\nhttps://openalex.org/W3\n")
    code, status, graph = search(RANKED, RANKED_LINKS, "--known", "library.bib", "more.csv", seeds=("W1", "W2"))
    assert code == 0 and owned(graph) == {"W1", "W3", "W4"}
    missing = status["your_list"].pop("not_in_graph_file")
    assert status["your_list"] == {"entries": 4, "new": 2, "already_yours": 2, "seeds_in_list": 1,
                                   "not_in_graph": 1, "found_but_left_out": 0, "unclear": [], "unclear_total": 0}
    assert open(missing).read() == "your_paper,found_but_left_out_because\nNever found,\n"
    assert main(["papers", "--new", "--json"]) == 0
    assert {item["title"] for item in json.loads(capsys.readouterr().out)["papers"]} == {"Famous unlearning", "=Another study"}
    table = {item["paper_id"]: item["you_have_it"] for item in rows(status, "papers.csv")}
    assert (table["openalex:W3"], table["openalex:W5"]) == ("yes", "no")
    report = open(status["files"]["REPORT.md"]).read().split("## Compared with your own list")[1]
    assert "**2 papers** in this graph are new to you; **2** are in your list" in report and "Never found" in report


def test_known_list_is_kept_by_later_levels_and_can_be_cleared(search, tmp_path, capsys):
    (tmp_path / "mine.txt").write_text("W5\n")
    search(LOOP, [("W1", "W3"), ("W3", "W5")])
    assert main(["papers", "--new"]) == 2 and "citation-grapher known" in capsys.readouterr().err
    assert main(["known", "mine.txt", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["your_list"]["not_in_graph"] == 1
    _, status, graph = search(LOOP, [("W1", "W3"), ("W3", "W5")], command=["expand", "--level", "2"])
    assert owned(graph) == {"W5"} and status["your_list"]["new"] == 1
    assert main(["known", "--clear"]) == 0
    assert all(item["known"] is None for item in json.loads(open(status["files"]["graph.json"]).read())["papers"])
    assert main(["known"]) == 2 and main(["known", "absent.bib"]) == 2 and main(["known", "mine.pdf"]) == 2


def test_an_unreadable_list_stops_the_run_before_it_searches(search, tmp_path, capsys):
    (tmp_path / "bad.csv").write_text("Colour,Size\nred,1\n")
    code, status, _ = search(RANKED, RANKED_LINKS, "--known", "bad.csv")
    assert code == 2 and "No known column" in status["error"] and search.world.calls == []
    assert not (tmp_path / "citation-grapher-out").exists()


@pytest.mark.parametrize("value,other", [
    ("https://arxiv.org/abs/2310.10683v2", "10.48550/arXiv.2310.10683"), ("arxiv:2310.10683", "https://arxiv.org/pdf/2310.10683.pdf"),
    ("https://aclanthology.org/2025.acl-long.1240/", "https://doi.org/10.18653/v1/2025.acl-long.1240"),
    ("acl:2025.acl-long.1240", "https://aclanthology.org/2025.acl-long.1240.pdf"),
    ("openalex:W12", "https://openalex.org/W12"), ("doi:10.1/ABC", "https://doi.org/10.1/abc".replace("10.1/", "10.1000/")),
])
def test_ids_are_compared_in_every_form(value, other):
    from citation_grapher.core.known import paper_keys
    value = value.replace("10.1/", "10.1000/")
    assert paper_keys(value) & paper_keys(other)


def test_the_end_of_a_doi_is_not_an_arxiv_id_and_titles_are_not_ids():
    from citation_grapher.core.known import paper_keys
    assert paper_keys("10.1145/2310.10683") == {"doi:10.1145/2310.10683"}
    assert paper_keys("A title about W12 and 2310.10683") == set() == paper_keys(None)


def test_a_title_shared_by_two_papers_is_not_marked(search, tmp_path):
    (tmp_path / "mine.txt").write_text(f"{COMMON}\n")
    _, status, graph = search(VERSIONS, VERSION_LINKS, "--known", "mine.txt")
    assert owned(graph) == set()
    assert status["your_list"]["unclear"] == [{"entry": COMMON, "reason": "2 papers in the graph have this title"}]


def test_a_known_paper_is_recognized_by_its_merged_version(search, tmp_path):
    (tmp_path / "mine.txt").write_text("https://openalex.org/W3\n")
    _, _, graph = search(VERSIONS, VERSION_LINKS, "--known", "mine.txt")
    assert owned(graph) == {"W2"}


# --- category grid ---------------------------------------------------------------------------


GRID = [work("W1", "Unlearning one", abstract=f"Unlearning to monitor an llm agent. {FILLER}"),
        work("W2", "Monitoring unlearning in vision language models", abstract=f"We control it too. {FILLER}"),
        work("W3", "Unlearning control", abstract=None), work("W4", "Unlearning cells"),
        work("W5", "Reflection of agents", abstract=OFF_TOPIC), work("W6", "Reflection in a VLM", abstract=OFF_TOPIC)]
GRID_LINKS = [("W1", f"W{number}") for number in range(2, 7)]
GRID_OPTIONS = ["--row", "Monitoring=monitor*", "--row", "Control=control", "--row", "Reflection=reflect*",
                "--column", "Agent=agent", "--column", "VLM=vlm, vision language model"]


def test_grid_counts_papers_per_pair_of_categories(search, capsys):
    search(GRID, GRID_LINKS)
    assert main(["grid", *GRID_OPTIONS, "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert {(cell["row"], cell["column"]): (cell["papers"], cell["rejected_by_title"]) for cell in result["cells"]} == {
        ("Monitoring", "Agent"): (1, 0), ("Monitoring", "VLM"): (1, 0), ("Control", "Agent"): (0, 0),
        ("Control", "VLM"): (1, 0), ("Reflection", "Agent"): (0, 1), ("Reflection", "VLM"): (0, 1)}
    assert (result["papers"], result["in_no_cell"], result["judged_by_title_only"]) == (4, 2, 1)
    assert {item["title"] for item in result["in_no_cell_top"]} == {"Unlearning control", "Unlearning cells"}
    main(["grid", *GRID_OPTIONS])
    text = capsys.readouterr().out
    assert "| **Reflection** | none found (+1 rejected) | none found (+1 rejected) |" in text
    assert "1 paper without an abstract" in text and "gap" not in text


def test_grid_names_weak_links_and_what_connects_them(search, capsys):
    """Twelve papers on agents and twelve on vision each cite the older papers of their own topic."""
    papers, links = [work("W1", "Unlearning seed", year=2020)], []
    for digit, topic in ((2, "agent"), (3, "vlm")):
        old = [f"W{digit}0{number}" for number in range(5)]
        papers += [work(name, f"Unlearning {topic} {name}", year=2021, refs=["W1"]) for name in old]
        papers += [work(f"W{digit}1{number}", f"New unlearning {topic} {number}", refs=["W1", *old]) for number in range(9)]
    papers.append(work("W400", "Unlearning agent and vlm", refs=["W1", "W200", "W300"]))
    papers[-2].referenced_works.append("W201")
    links = [(item.openalex_id, "W1") for item in papers[1:]]
    search(papers, links)
    options = ["--row", "Agent=agent", "--row", "VLM=vlm", "--row", "Cells=cells"]
    main(["grid", *options, "--json"])
    result = json.loads(capsys.readouterr().out)["links"]
    weak = result["rows"][0]
    assert (weak["first"], weak["second"], weak["result"], weak["papers_in_both"], weak["citations"]) == ("Agent", "VLM", "weak", 1, 1)
    assert [item["title"] for item in weak["connected_by"]["papers_in_both"]] == ["Unlearning agent and vlm"]
    assert weak["connected_by"]["citations"][0]["cited_id"] == "openalex:W201"
    assert [item["result"] for item in result["rows"][1:]] == ["too few to judge"] * 2 and result["columns"] == []
    main(["grid", *options])
    text = capsys.readouterr().out
    assert "| Agent and VLM | 1 | 1 |" in text and "- Unlearning agent and vlm (2024), in both" in text and "gap" not in text


def test_grid_without_columns_and_with_bad_filters(search, capsys):
    search(GRID, GRID_LINKS)
    assert main(["grid", "--row", "Control=control"]) == 0
    assert "| **Control** | 2 |" in capsys.readouterr().out
    for option, problem in (("Control=(a", "row 'Control' is not valid"), ("control", "NAME=FILTER"), ("=a", "NAME=FILTER"), ("A=", "row 'A'")):
        assert main(["grid", "--row", option]) == 2
        assert problem in capsys.readouterr().err
    assert main(["grid", "--row", "A=a", "--row", "A=b"]) == 2


def test_grid_says_when_the_search_was_cut_short_or_old(search, capsys):
    import sqlite3

    class Cut(World):
        def forward(self, paper, *args):
            found, report = super().forward(paper, *args)
            return found, {**report, "capped": True, "known_total": 99}
    _, status, _ = search(GRID, GRID_LINKS, base=Cut)
    main(["grid", "--row", "A=agent"])
    assert "citing papers of 1 of 1 seed were not fully collected" in capsys.readouterr().out
    with sqlite3.connect(f"{status['folder']}/state.db") as db:
        db.execute("update runs set exclusions_json=?", (json.dumps([{"reason": "keyword_mismatch", "value": "x", "level": 1}]),))
    main(["render"])
    main(["grid", "--row", "A=agent"])
    assert "1 rejected paper could not be compared" in capsys.readouterr().out


def test_many_seeds_are_looked_up_together_and_missing_ones_again(search):
    papers = [work(f"W{number}", f"Unlearning {number}", authors=(f"Author {number}",)) for number in range(1, 7)]
    seeds = tuple(item.openalex_id for item in papers)
    code, status, graph = search(papers, [("W1", "W2")], "--direction", "backward", seeds=(*seeds, "W9"))
    assert search.world.seeds_asked == [(*seeds, "W9"), "W9"]
    assert status["seeds"] == 6 and [item["input"] for item in status["seed_problems"]] == ["W9"]


# --- the order in which papers are added --------------------------------------------------


# W1 and W2 are starting papers. W3 is cited, the others cite. W5 is linked to both, W2 only by its own list.
QUEUE = [work("W1", "Unlearning one"), work("W2", "Unlearning two", authors=["Alan Turing"]), work("W3", "Unlearning old", cited=0),
         work("W4", "Unlearning popular", cited=90, refs=["W1"]), work("W5", "Unlearning both", cited=3, refs=["W1", "W2"]),
         work("W6", "Unlearning other", cited=50, refs=["W2"])]
QUEUE_LINKS = [("W1", "W3"), ("W4", "W1"), ("W5", "W1"), ("W5", "W2"), ("W6", "W2")]


def added(graph):
    return {item["id"].removeprefix("openalex:") for item in graph["papers"] if not item["seed"]}


def test_cited_papers_then_links_then_citations_decide_what_a_pause_leaves(search):
    for limit, expected in ((3, {"W3"}), (4, {"W3", "W5"}), (5, {"W3", "W5", "W4"})):
        code, status, _ = search(QUEUE, QUEUE_LINKS, "--pause-at", str(limit), seeds=("W1", "W2"))
        assert code == 3 and status["papers_waiting"] == 6 - limit
        _, status, graph = search(QUEUE, QUEUE_LINKS, command=["stop"])
        assert added(graph) == expected


def test_a_pause_changes_nothing_in_the_result(search):
    _, _, whole = search(QUEUE, QUEUE_LINKS, "--level", "2", seeds=("W1", "W2"))
    search(QUEUE, QUEUE_LINKS, "--level", "2", "--pause-at", "4", seeds=("W1", "W2"))
    _, _, graph = search(QUEUE, QUEUE_LINKS, command=["continue"])
    assert graph["papers"] == whole["papers"] and graph["citations"] == whole["citations"]
    assert edges(graph) == set(QUEUE_LINKS)


def test_the_maximum_stops_lookups_and_keeps_the_best_of_what_was_found(search):
    code, status, graph = search(QUEUE, QUEUE_LINKS, "--max-papers", "4", seeds=("W1", "W2"))
    # The third lookup, the papers that cite W1, finds more than enough. W2's citing papers are not looked up,
    # but W5 is known to cite W2 from its own list, so it is preferred to the far more cited W4.
    assert search.world.calls == [("backward", ("W1",)), ("backward", ("W2",)), ("forward", ("W1",))]
    assert code == 4 and added(graph) == {"W3", "W5"} and status["papers_not_added"] == 1
    [reason] = status["incomplete_because"]
    assert reason["reason"] == "level_paper_capacity" and "1 of 2 starting papers" in reason["meaning"]


def test_a_maximum_that_the_last_lookup_reaches_leaves_nothing_unsearched(search):
    code, status, graph = search(QUEUE, QUEUE_LINKS, "--max-papers", "5", seeds=("W1", "W2"), )
    assert code == 4 and added(graph) == {"W3", "W5", "W4"}
    code, status, graph = search(QUEUE[:1] + QUEUE[3:5], [("W4", "W1"), ("W5", "W1")], "--max-papers", "2")
    [reason] = status["incomplete_because"]
    assert code == 4 and status["papers_not_added"] == 1 and "not completely" not in reason["meaning"]


def test_deeper_levels_prefer_links_to_the_graph_and_look_up_citing_papers_first(search):
    papers = [work("W1", "Unlearning seed"), work("W2", "Unlearning two", refs=["W1"]), work("W3", "Unlearning three", refs=["W1"]),
              work("W4", "Unlearning popular", cited=90, refs=["W2"]), work("W5", "Unlearning linked", refs=["W2", "W3"]),
              work("W6", "Unlearning base", cited=0)]
    links = [("W2", "W1"), ("W3", "W1"), ("W4", "W2"), ("W5", "W2"), ("W5", "W3"), ("W3", "W6")]
    search(papers, links, "--level", "2", "--pause-at", "5")
    assert [name for name, _ in search.world.calls] == ["backward", "forward", "forward", "forward", "backward", "backward"]
    _, _, graph = search(papers, links, command=["stop"])
    assert added(graph) == {"W2", "W3", "W6", "W5"}


def test_a_run_of_an_older_version_keeps_its_lookup_order(search, monkeypatch):
    original = runner_module.DiscoveryRunner._collect_frontier

    def older(self, session, run, provider, checkpoint):
        return original(self, session, run, provider, {**checkpoint, "retrieval_order": "direction_first"})
    monkeypatch.setattr(runner_module.DiscoveryRunner, "_collect_frontier", older)
    code, _, graph = search(QUEUE, QUEUE_LINKS, seeds=("W1", "W2"))
    assert [name for name, _ in search.world.calls] == ["forward", "forward", "backward", "backward"]
    assert code == 0 and edges(graph) == set(QUEUE_LINKS)
