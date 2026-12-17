"""Whether two records are one paper: names written differently, versions of a preprint, and studies with two titles."""

import pytest

from citation_grapher.discovery.versions import KnownPapers, possible_duplicates, share_author
from citation_grapher.providers.publication import publication, without_version
from test_coverage import work


@pytest.mark.parametrize("first,second,same", [
    ("A. M. Brilliant", "Andrew Michael Brilliant", True), ("Rui-Qi Shi", "Ruiqi Shi", True), ("S. J. Pan", "Sinno Jialin Pan", True),
    ("Wang, Zixin", "Zixin Wang", True), ("Wang Zixin", "Zixin Wang", True), ("Hyun‐Seok Lee", "Hyunseok Lee", True),
    ("José García", "Jose Garcia", True), ("Wei Wang", "Wen Wang", False), ("John Smith", "Jane Smith", False),
    ("B. Brilliant", "Andrew Brilliant", False), ("OpenAI", "OpenAI", True), ("Smith", "John Smith", False), ("", "", False),
])
def test_names_are_compared_with_initials_and_word_order(first, second, same):
    assert share_author([first], ["Somebody Else", second]) is same
    assert share_author([second], [first]) is same


def test_versions_of_one_preprint_are_one_paper_even_under_a_new_title():
    assert without_version("10.20944/preprints202601.0892.v6") == without_version("10.20944/PREPRINTS202601.0892.v3")
    assert without_version("10.21203/rs.3.rs-1/v2") == "10.21203/rs.3.rs-1"
    assert without_version("10.1000/journal.v12") is None  # not a preprint server
    first, second = work("W1", "Old title"), work("W2", "New title")
    first.doi, second.doi = "10.20944/preprints1.v1", "10.20944/preprints1.v2"
    known = KnownPapers()
    known.add(first)
    assert known.find(second) == first.canonical_id
    second.doi = "10.20944/preprints2.v1"
    assert known.find(second) is None


def test_initials_are_enough_with_the_same_title_but_not_for_generic_titles():
    known = KnownPapers()
    for identifier, title in (("W1", "Limits of correction"), ("W2", "Editorial")):
        item = work(identifier, title)
        item.authors = ["A. M. Brilliant"]
        known.add(item)
    same, generic = work("W3", "Limits of Correction"), work("W4", "Editorial")
    same.authors = generic.authors = ["Andrew Brilliant"]
    assert known.find(same) == "openalex:W1"
    assert known.find(generic) is None


def record(number, title, authors, abstract=""):
    return {"id": str(number), "title": title, "authors": authors, "abstract": abstract}


STUDY = ("We model self correction as a closed loop feedback system and describe its error dynamics with a Markov chain of "
         "introduction and correction rates on seven models with {} prompts")
OTHERS = [f"Word{number} study number{number} about topic{number} and method{number} with result{number}" for number in range(40)]


def test_one_study_under_two_titles_is_listed():
    papers = [record(1, "Feedback control", ["Ann Lee", "Bo Xu"], STUDY.format("careful")),
              record(2, "Why does it help?", ["A. Lee"], STUDY.format("verify first")),
              record(3, "Something else", ["Cy Doe"], STUDY.format("many")),  # no shared author
              record(4, "Another paper", ["Ann Lee"], " ".join(OTHERS[:5])),
              record(5, "Same words", ["Di Fu"]), record(6, "Same Words!", ["Ed Gu"]), record(7, "Editorial", ["Di Fu"]),
              record(8, "Editorial", ["Di Fu"])]
    assert possible_duplicates(papers, OTHERS) == [
        {"papers": ["1", "2"], "why": "similar abstract"}, {"papers": ["5", "6"], "why": "same title"}]
    assert [item["why"] for item in possible_duplicates(papers)] == ["same title"]  # too few abstracts to compare


@pytest.mark.parametrize("record,expected", [
    (("10.48550/arxiv.2510.1", "International Conference on Machine Learning", "preprint", "conference"), "published"),
    (("10.48550/arxiv.2510.1", None, "preprint", None, "https://proceedings.mlr.press/v306/li26gq.html"), "published"),
    (("10.52202/087202-0131", None), "published"), (("10.18653/2026.findings-aacl.85", None), "published"),
    (("10.36227/techrxiv.1/v1", "TechRxiv"), "preprint"), (("10.48550/arxiv.1", "Oxford University Research Archive"), "preprint"),
    ((None, "UPCommons institutional repository"), "unknown"), ((None, "AIS Electronic Library (AISeL)"), "unknown"),
])
def test_a_named_venue_counts_more_than_an_arxiv_doi(record, expected):
    assert publication(*record)["kind"] == expected
