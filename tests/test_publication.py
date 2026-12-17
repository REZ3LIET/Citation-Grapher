"""Preprint or published, and what Semantic Scholar knows about a later venue."""

import csv
import json

import pytest

from citation_grapher.cli import main
from citation_grapher.discovery.versions import merge_version
from citation_grapher.providers import ProviderRateLimited
from citation_grapher.providers.openalex import parse_semantic_scholar_work, parse_work
from citation_grapher.providers.publication import publication
from test_coverage import World, search, work  # noqa: F401 (search is a fixture)

PREPRINT = {"kind": "preprint", "venue": None}


@pytest.mark.parametrize("record,expected", [
    (("10.48550/arxiv.2401.1", "arXiv", "preprint", "repository"), "preprint"), (("10.2139/ssrn.123", None), "preprint"),
    (("10.1101/2024.01.02.123", "bioRxiv"), "preprint"), (("10.1101/gr.1234.5", "Genome Research", "article", "journal"), "published"),
    (("10.1234/x", "Journal of Tests", "article", "journal"), "published"), (("10.18653/v1/2024.acl-long.1", None, "article"), "published"),
    (("10.5281/zenodo.1", "Zenodo", "article", "repository"), "unknown"), ((None, None), "unknown"), (("10.1234/x", None), "unknown"),
    ((None, "arXiv.org"), "preprint"), ((None, "Social Science Research Network"), "preprint"), ((None, "ICBINB"), "published"),
])
def test_preprints_are_told_from_published_papers(record, expected):
    assert publication(*record)["kind"] == expected


def test_both_databases_say_what_kind_of_record_it_is():
    found = parse_work({"id": "https://openalex.org/W1", "title": "A", "type": "article",
                        "primary_location": {"source": {"display_name": "Journal", "type": "journal"}}})
    assert found.raw["publication"] == {"kind": "published", "venue": "Journal"}
    found = parse_semantic_scholar_work({"paperId": "1", "title": "A", "externalIds": {"ArXiv": "2401.1"}, "venue": "arXiv.org"})
    assert found.raw["publication"] == PREPRINT


def test_a_published_version_makes_the_paper_published():
    first, second = work("W1", "A"), work("W2", "A")
    first.raw, second.raw = {"publication": PREPRINT}, {"publication": {"kind": "published", "venue": "ACL"}}
    merge_version(first, second)
    assert first.raw["publication"]["venue"] == "ACL"
    merge_version(second, work("W3", "A"))
    assert second.raw["publication"]["venue"] == "ACL"


def preprint(identifier, arxiv, title):
    paper = work(identifier, title)
    paper.arxiv_id, paper.raw = arxiv, {"publication": PREPRINT}
    return paper


class Venues(World):
    venues = {"ARXIV:2401.2": {"title": "Unlearning two", "venue": "ICLR"}, "ARXIV:2401.3": {"title": "Unlearning three", "venue": "arXiv.org"},
              "ARXIV:2401.4": {"title": "Protein folding tonight", "venue": "Nature"}}
    asked: list = []

    def semantic_scholar_papers(self, identifiers, consume):
        consume()
        Venues.asked.append(sorted(identifiers))
        if isinstance(self.venues, Exception):
            raise self.venues
        return {key: value for key, value in self.venues.items() if key in identifiers}


PAPERS = [work("W1", "Unlearning one"), preprint("W2", "2401.2", "Unlearning two"), preprint("W3", "2401.3", "Unlearning three"),
          preprint("W4", "2401.4", "Unlearning four")]
LINKS = [("W2", "W1"), ("W3", "W1"), ("W4", "W1")]


def test_later_venues_are_looked_up_once_and_preprints_can_be_hidden(search, capsys):
    Venues.asked = []
    code, status, graph = search(PAPERS, LINKS, base=Venues)
    kinds = {item["openalex_id"]: (item["publication"], item["published_in"]) for item in graph["papers"]}
    assert code == 0
    assert kinds == {"W1": ("unknown", None), "W2": ("published", "ICLR"), "W3": ("preprint", None), "W4": ("preprint", None)}
    assert Venues.asked == [["ARXIV:2401.2", "ARXIV:2401.3", "ARXIV:2401.4"]]
    assert "- Publication: 1 published, 2 preprints, 0 unknown." in open(status["files"]["REPORT.md"]).read()
    rows = {row["title"]: (row["publication"], row["published_in"]) for row in csv.DictReader(open(status["files"]["papers.csv"]))}
    assert rows["Unlearning two"] == ("published", "ICLR")
    assert main(["papers", "--no-preprints", "--json"]) == 0
    assert {item["title"] for item in json.loads(capsys.readouterr().out)["papers"]} == {"Unlearning one", "Unlearning two"}
    search(PAPERS, LINKS, base=Venues, command=["expand", "--level", "2"])
    assert len(Venues.asked) == 1


def test_no_answer_about_venues_is_said_but_does_not_make_the_run_incomplete(search):
    base = type("Silent", (Venues,), {"venues": ProviderRateLimited(None)})
    code, status, graph = search(PAPERS, LINKS, base=base)
    assert (code, status["preprints_not_looked_up"]) == (0, 3)
    assert "3 preprints could not be looked up" in open(status["files"]["REPORT.md"]).read()
    assert {item["publication"] for item in graph["papers"] if not item["seed"]} == {"preprint"}
