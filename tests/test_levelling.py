"""Whether a search levels off, calculated from links, coverage and completed levels."""

import pytest

from citation_grapher.levelling import levelling


def world(found_by, *, seeds=5, level=1, side=None):
    """`found_by` lists, for every found paper, the numbers of the searched papers that are linked to it."""
    searched = [{"id": f"P{number}", "seed": level == 1, "level": level - 1} for number in range(seeds)]
    papers = [*searched, *({"id": f"N{index}", "seed": False, "level": level} for index in range(len(found_by)))]
    # Both directions occur, and a link in both directions is still one link.
    citations = [edge for index, parents in enumerate(found_by) for parent in parents
                 for edge in ({"source": f"N{index}", "target": f"P{parent}"}, {"source": f"P{parent}", "target": f"N{index}"})]
    side = side or {"collected": 10, "known": 10, "note": None}
    return papers, citations, [{**row, "citing": side, "references": None} for row in searched]


def last(*args, done=3, **options):
    return levelling(*world(*args, **options), done)[-1]


@pytest.mark.parametrize("found_by,share,result", [
    ([[0], [1], [2], [0, 1]], 0.6, "still finding many new papers"),
    ([[0], [1], [2, 3]], 0.5, "still finding many new papers"),
    ([[0], [1, 2, 3, 4]], 0.2, "slowing down"),
    ([[0], [1, 2, 3, 4], [0, 1, 2, 3, 4]], 0.1, "levelling off"),
    ([[0, 1], [2, 3]], 0, "levelling off"),
])
def test_the_share_of_links_to_papers_found_no_other_way_decides(found_by, share, result):
    entry = last(found_by)
    assert (entry["share_found_no_other_way"], entry["result"], entry["no_result_because"]) == (share, result, None)


def test_averages_are_per_searched_paper():
    entry = last([[0], [1], [2], [0, 1], [3, 4, 0]])
    assert (entry["searched"], entry["new_papers"], entry["found_per_paper"], entry["found_no_other_way_per_paper"]) == (5, 5, 1.6, 0.6)


def test_deeper_levels_compare_the_papers_that_were_searched_there():
    entry = last([[0], [1], [2], [3]], level=2)
    assert entry["level"] == 2 and entry["result"] == "still finding many new papers"


@pytest.mark.parametrize("options,reason", [
    ({"done": 0}, "before this level was complete"),
    ({"seeds": 4}, "fewer than 5"),
    ({"side": {"collected": 4, "known": 10, "note": "cut off"}}, "only 40% of the known citations"),
    ({"side": {"collected": 0, "known": None, "note": "lookup failed"}}, "5 of 5 lookups gave no answer"),
])
def test_missing_data_gives_no_statement_but_keeps_the_numbers(options, reason):
    entry = last([[0], [1, 2]], **options)
    assert entry["result"] is None and reason in entry["no_result_because"]
    assert entry["share_found_no_other_way"] == 0.33


def test_nothing_found_and_nothing_searched():
    assert last([])["no_result_because"] == "no new paper was found"
    assert levelling([], [], [], 0) == []
