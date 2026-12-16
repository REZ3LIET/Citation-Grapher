from citation_grapher.discovery.scheduler import Candidate, in_order
from citation_grapher.providers.openalex import Work


def work(identifier: str, citations: int | None, year: int) -> Work:
    return Work(
        canonical_id=identifier, openalex_id=identifier.upper(), doi=None, arxiv_id=None,
        title=identifier, authors=[], year=year, venue=None, abstract=None, url=None,
        citation_count=citations,
    )


def found(identifier, citations=1, year=2024, parents=("s1",), direction="forward", references=()):
    item = work(identifier, citations, year)
    item.referenced_works = list(references)
    return Candidate(item, parents=set(parents), directions={direction}, links={(parent, direction) for parent in parents})


def order(candidates, graph=()):
    return [item.work.canonical_id for item in in_order(candidates, list(graph))]


def test_cited_papers_come_first_then_links_citations_and_year():
    candidates = [
        found("a", 2, 2020), found("b", 900, 2024), found("c", 2, 2025), found("d", 1, 2022, ("s1", "s2")),
        found("e", 0, 2010, direction="backward"), found("f", 5, 2012, direction="backward"),
        found("g", 0, 2011, ("s1", "s2"), "backward"),
    ]
    assert order(candidates) == order(candidates[::-1]) == ["g", "f", "e", "d", "b", "c", "a"]


def test_equal_papers_are_ordered_by_id():
    assert order([found("y"), found("x")]) == ["x", "y"]


def test_links_known_only_from_reference_lists_count_in_both_directions():
    first, second, third = work("s1", 1, 2020), work("s2", 1, 2020), work("s3", 1, 2020)
    cites_three = found("cites", 0, references=("S1", "S2", "S3", "ELSEWHERE"))
    popular = found("popular", 500)
    assert order([popular, cites_three], [first, second, third]) == ["cites", "popular"]
    second.referenced_works = ["LISTED"]  # s2 was not looked up yet, but its list names this paper
    assert order([popular, cites_three, found("listed", 0)], [first, second, third]) == ["listed", "cites", "popular"]


def test_a_link_reported_by_a_lookup_and_by_a_list_counts_once():
    graph = [work("s1", 1, 2020), work("s2", 1, 2020)]
    assert order([found("twice", 1, references=("S1",)), found("cited-more", 2)], graph) == ["cited-more", "twice"]


def test_a_link_to_a_merged_version_counts():
    seed = work("s1", 1, 2020)
    seed.raw = {"merged_versions": [{"canonical_id": "old", "openalex_id": "OLD"}]}
    graph = [seed, work("s2", 1, 2020)]
    assert order([found("a", 9, parents=("s2",)), found("b", 0, parents=("s2",), references=("OLD",))], graph) == ["b", "a"]


def test_forward_backward_duplicates_merge_with_all_provenance():
    backward = Candidate(work("shared", 1, 2025), parents={"p1"}, directions={"backward"}, frontiers={"s1"})
    forward = Candidate(work("shared", 1, 2025), parents={"p2"}, directions={"forward"}, frontiers={"s2"})
    [merged] = in_order([backward, forward], [])
    assert merged.parents == {"p1", "p2"}
    assert merged.directions == {"backward", "forward"}
    assert merged.frontiers == {"s1", "s2"}


def test_missing_citation_count_sorts_after_known_counts():
    candidates = [
        Candidate(work("unknown", None, 2025), frontiers={"seed"}),
        Candidate(work("known", 0, 2020), frontiers={"seed"}),
        Candidate(work("newer", 5, 2025), frontiers={"seed"}),
        Candidate(work("older", 5, 2020), frontiers={"seed"}),
    ]
    assert [item.work.canonical_id for item in in_order(candidates, [])] == [
        "newer", "older", "known", "unknown"]


def test_checkpoint_discards_large_provider_payload_but_keeps_edge_evidence():
    item = work("compact", 1, 2025)
    item.raw = {
        "abstract_inverted_index": {"large": list(range(1000))},
        "authorships": [{"large": "provider payload"}],
        "bibliography_evidence": {"source_arxiv_id": "2504.12996", "raw_reference": "Evidence"},
    }
    checkpoint = Candidate(item).to_checkpoint()
    assert checkpoint["work"]["raw"] == {
        "bibliography_evidence": {
            "source_arxiv_id": "2504.12996", "raw_reference": "Evidence",
        }
    }



def test_each_parent_keeps_its_own_direction():
    cites, cited = (Candidate(work("X", 1, 2024), {parent}, {direction}, links={(parent, direction)})
                    for parent, direction in (("P1", "forward"), ("P2", "backward")))
    cites.merge(cited)
    saved = cites.to_checkpoint()
    assert Candidate.from_checkpoint(saved).links == {("P1", "forward"), ("P2", "backward")}
    del saved["links"]  # written before links were saved: the pairing is unknown, so no citation is claimed
    assert Candidate.from_checkpoint(saved).links == set()
    saved["parents"] = ["P1"]
    assert Candidate.from_checkpoint(saved).links == {("P1", "forward"), ("P1", "backward")}
