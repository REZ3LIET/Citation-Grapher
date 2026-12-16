"""Citations between categories, compared with how many are to be expected."""

import pytest

from citation_grapher.links import Links


def paper(key, year=2024, **fields):
    return {"id": key, "year": year, "seed": False, "references_known": True, "openalex_id": key, **fields}


def graph(papers, citations):
    return {"papers": papers, "citations": [{"source": source, "target": target} for source, target in citations]}


def test_a_hand_calculated_expectation():
    # A cites P, Q and R. P is cited twice, Q and R once each, so A's 3 citations are spread 2:1:1.
    papers = [paper("A"), paper("B"), paper("P", 2020), paper("Q", 2020), paper("R", 2020)]
    links = Links(graph(papers, [("A", "P"), ("A", "Q"), ("A", "R"), ("B", "P")]))
    pair = links.compare({"A"}, {"P"})
    assert pair["expected"] == pytest.approx(3 * 2 / 4) and pair["citations"] == [("A", "P")]
    assert links.compare({"A"}, {"Q", "R"})["expected"] == pytest.approx(3 * 2 / 4)
    assert links.compare({"P"}, {"A"})["expected"] == pair["expected"]  # the order of the two does not matter


def test_later_papers_are_never_expected_to_be_cited():
    papers = [paper("A", 2021), paper("OLD", 2020), paper("NEW", 2023), paper("X", 2024)]
    links = Links(graph(papers, [("A", "OLD"), ("X", "NEW"), ("X", "OLD")]))
    assert links.compare({"A"}, {"NEW"})["expected"] == 0
    assert links.compare({"A"}, {"OLD"})["expected"] == 1
    assert Links(graph(papers, [("OLD", "NEW")])).citations == []


def crowd(across, size=12, **fields):
    """Two groups that cite 12 papers of their own each, and `across` papers of the other group."""
    papers, citations = [], []
    for group in "AB":
        papers += [paper(f"{group}{n}", **fields) for n in range(size)] + [paper(f"{group}old{n}", 2020, **fields) for n in range(size)]
        other = "B" if group == "A" else "A"
        citations += [(f"{group}{n}", f"{group}old{m}") for n in range(size) for m in range(size)]
        citations += [(f"{group}{n}", f"{other}old{n}") for n in range(across)]
    return papers, citations


def groups(papers):
    return ({item["id"] for item in papers if item["id"].startswith(letter)} for letter in "AB")


@pytest.mark.parametrize("across,result", [(0, "weak"), (12, "weak")])
def test_groups_that_mostly_cite_themselves_are_weakly_linked(across, result):
    papers, citations = crowd(across)
    pair = Links(graph(papers, citations)).compare(*groups(papers))
    assert pair["result"] == result and len(pair["citations"]) == 2 * across


def test_groups_that_cite_everybody_are_linked_as_expected():
    papers = [paper(f"{group}{n}", year) for group in "AB" for n in range(12) for year in (2020 + n % 2 * 4,)]
    new, old = ([item["id"] for item in papers if item["year"] == year] for year in (2024, 2020))
    pair = Links(graph(papers, [(a, b) for a in new for b in old])).compare(*groups(papers))
    assert pair["result"] == "as expected or more" and len(pair["citations"]) == round(pair["expected"]) == 72


def test_few_expected_citations_are_not_judged():
    papers, citations = crowd(0, size=2)
    assert Links(graph(papers, citations)).compare(*groups(papers))["result"] == "too few to judge"


@pytest.mark.parametrize("missing", [{"references_known": False}, {"openalex_id": None}])
def test_missing_lists_or_ids_are_not_a_weak_link(missing):
    papers, citations = crowd(0)
    for item in papers[:13]:  # 13 of the first group's 24 papers
        item.update(missing)
    assert Links(graph(papers, citations)).compare(*groups(papers))["result"].startswith("not judged")


def test_papers_in_both_and_starting_papers_are_counted_apart():
    papers, citations = crowd(0)
    papers += [paper("both"), paper("seed", 2020, seed=True)]
    citations += [("both", "Aold1"), ("both", "Bold1"), ("A1", "seed"), ("seed", "Bold1")]
    first, second = groups(papers)
    pair = Links(graph(papers, citations)).compare(first | {"both", "seed"}, second | {"both", "seed"})
    assert pair["in_both"] == {"both"} and pair["citations"] == []


def test_the_same_or_an_empty_category_is_no_weak_link():
    papers, citations = crowd(0)
    first, _ = groups(papers)
    links = Links(graph(papers, citations))
    assert links.compare(first, first)["result"] == links.compare(first, set())["result"] == "too few to judge"
