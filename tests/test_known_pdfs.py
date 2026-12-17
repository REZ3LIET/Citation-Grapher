"""PDFs as the user's own papers: recognized from their first page, without any request."""

import json
import shutil

import pytest

from citation_grapher.cli import main
from citation_grapher.core.known import KnownListError, mark, read_known
from fakes import make_pdf


def paper(key, title, author="Yuanshun Yao", **fields):
    return {"id": key, "title": title, "authors": [author, "Second Author"], "versions": [], "doi": None, "openalex_id": None,
            "url": None, "arxiv_id": None, "seed": False, **fields}


LLMU = "Large Language Model Unlearning"
STAMP = "arXiv:2310.10683v2 [cs.CL] 14 Feb 2024"


def check(folder, papers=None, **others):
    papers = papers or [paper("llmu", LLMU, arxiv_id="2310.10683", doi="10.1000/llmu"), paper("other", "Another Interesting Study", "Ada Lovelace")]
    account = mark(papers, read_known([str(folder)])[0])
    return {item["id"] for item in papers if item["known"]}, account


@pytest.mark.parametrize("name,lines,title", [
    ("download.pdf", [LLMU, "Somebody Unexpected", STAMP], None),  # stamp and title
    ("2310.10683v2.pdf", ["Large Language", "Model Un-", "learning"], None),  # file name and title
    ("a.pdf", [LLMU, "Abstract"], LLMU),  # the PDF's own title
    ("b.pdf", ["Published at a conference", LLMU.upper(), "Yuanshun Yao*, Xiaojun Xu"], None),  # title, then first author
    ("twice.pdf", [LLMU, LLMU, "Yuanshun Yao"], None),
    ("c.pdf", [LLMU, "Yao, Yuanshun; Xu, Xiaojun"], None),
])
def test_ways_to_recognize_a_pdf(tmp_path, name, lines, title):
    make_pdf(tmp_path / name, lines, title)
    known, account = check(tmp_path)
    assert known == {"llmu"} and account["not_in_graph"] == account["unclear"] == []


@pytest.mark.parametrize("lines", [
    [LLMU + " via Embedding-Corrupted Prompts", "Chris Yuhao Liu", "Yao et al. 2023 introduced this."],  # a longer title
    ["My Own Manuscript", "Ada Lovelace", "We build on arXiv:2310.10683."],
    ["My Own Manuscript", "Ada Lovelace", "See doi 10.1000/llmu."],
])
def test_a_pdf_that_cites_a_paper_is_not_that_paper(tmp_path, lines):
    make_pdf(tmp_path / "mine.pdf", lines)
    known, account = check(tmp_path)
    assert known == set() and account["not_in_graph"] == ["mine.pdf"] and account["new"] == 2


def test_the_longest_title_decides(tmp_path):
    papers = [paper("short", LLMU), paper("long", f"{LLMU} Revisited")]
    make_pdf(tmp_path / "a.pdf", [f"{LLMU} Revisited", "Yuanshun Yao"])
    assert check(tmp_path, papers)[0] == {"long"}


def test_doubts_are_reported_not_decided(tmp_path):
    make_pdf(tmp_path / "renamed.pdf", ["An Earlier Title", "Yuanshun Yao", STAMP])
    make_pdf(tmp_path / "unsure.pdf", [f"{LLMU} via Prompts", "Chris Liu", "We extend 10.1000/llmu"])
    known, account = check(tmp_path)
    assert known == set() and account["not_in_graph"] == []
    assert [(item["entry"], item["reason"].split(' "')[0]) for item in account["unclear"]] == [
        ("renamed.pdf", "it has the ID of"), ("unsure.pdf", "it is or cites")]


def test_folders_with_subfolders_copies_scans_and_other_files(tmp_path):
    (tmp_path / "sub").mkdir()
    for place in ("a.pdf", "sub/copy.pdf"):
        make_pdf(tmp_path / place, [LLMU, "Yuanshun Yao"])
    make_pdf(tmp_path / "scan.pdf", [""])
    (tmp_path / "broken.PDF").write_bytes(b"not a pdf")
    (tmp_path / "notes.docx").write_bytes(b"x")
    known, account = check(tmp_path)
    assert known == {"llmu"} and account["entries"] == 4 and account["already_yours"] == 1
    assert {item["entry"] for item in account["unclear"]} == {"scan.pdf", "broken.PDF"}
    assert read_known([str(tmp_path)])[1] == ["notes.docx"]


def test_folders_or_files_that_give_nothing_stop(tmp_path):
    with pytest.raises(KnownListError, match="No PDF files"):
        read_known([str(tmp_path)])
    make_pdf(tmp_path / "scan.pdf", [""])
    with pytest.raises(KnownListError, match="None of the files could be read"):
        read_known([str(tmp_path)])
    with pytest.raises(KnownListError, match="not a list, a PDF"):
        read_known([str(tmp_path / "absent.pdf")])


def test_marks_stay_when_the_folder_is_gone(tmp_path, monkeypatch, capsys):
    import citation_grapher.core.runner as runner_module
    from fakes import World
    monkeypatch.setattr(runner_module, "OpenAlexClient", World)
    monkeypatch.chdir(tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    make_pdf(library / "alpha.pdf", ["Unlearning alpha", "Ada Lovelace"])
    make_pdf(library / "delta.pdf", ["Unlearning delta", "Ada Lovelace"])
    (library / "readme.txt").write_text("x")
    (tmp_path / "more.txt").write_text("Unlearning beta\n")
    assert main(["run", "--seeds", "W1", "--keywords", "unlearning", "--from", "2020", "--json"]) == 0
    capsys.readouterr()
    assert main(["known", "library", "more.txt", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["your_list"]["already_yours"] == 2 and result["files_not_read"] == ["readme.txt"]
    assert result["your_list"]["not_in_graph"] == 1
    assert "delta.pdf" in open(result["your_list"]["not_in_graph_file"]).read()
    shutil.rmtree(library)
    assert main(["expand", "--level", "2", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["your_list"]["already_yours"] == 3
