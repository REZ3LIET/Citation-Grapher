import json

import pytest

import citation_grapher.inputs.resolver as resolver_module
from citation_grapher.cli import main
from citation_grapher.core.config import Settings
from citation_grapher.inputs import is_identifier, resolve_inputs
from citation_grapher.inputs.lists import column_role, read_list
from citation_grapher.providers import ProviderRateLimited, Work


def work(identifier, title, authors=("Ada Lovelace",), year=2023, citations=5, arxiv=None, doi=None):
    return Work(
        canonical_id=f"doi:{doi}" if doi else f"openalex:{identifier}", openalex_id=identifier, doi=doi,
        arxiv_id=arxiv, title=title, authors=list(authors), year=year, venue=None, abstract="Abstract",
        url=None, citation_count=citations,
    )


UNLEARNING = work("W1", "Large Language Model Unlearning", doi="10.1/unlearning", citations=694)
PREPRINT = work("W9", "Large language model unlearning", doi="10.2/preprint", citations=3)
CITED = work("W2", "Some Famous Cited Paper", doi="10.5555/cited")
PAPERS = {"10.1/unlearning": UNLEARNING, "arxiv:2310.10683": UNLEARNING, "10.5555/cited": CITED,
          "W2": CITED, "https://arxiv.org/abs/2310.10683": UNLEARNING}


class Database:
    limited = False
    asked = []

    def __init__(self, *_args, **_kwargs):
        pass

    def close(self):
        pass

    def resolve(self, value, consume):
        consume()
        Database.asked.append(value)
        return PAPERS.get(value)

    def resolve_many(self, values, consume):
        consume()
        Database.asked.append(len(values))
        return {value: PAPERS[value] for value in values if value in PAPERS and value != "W2"}

    def search_titles(self, title, _limit, consume):
        consume()
        if Database.limited:
            raise ProviderRateLimited(None, daily_budget_exhausted=True)
        if "unlearning" in title.lower():
            return [PREPRINT, UNLEARNING, work("W3", "Large Language Model Unlearning via Prompts")]
        if title == "Attention Is All You Need":
            return [work("W4", title, ["Ashish Vaswani"], 2017, 100), work("W5", title, ["J. Bishop"], 2025, 3)]
        return []


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    Database.limited, Database.asked = False, []
    monkeypatch.setattr(resolver_module, "OpenAlexClient", Database)
    monkeypatch.setattr(resolver_module, "search_arxiv_titles", lambda _title, _limit, consume, _timeout, **_options: consume() or [])
    monkeypatch.setattr(resolver_module, "resolve_arxiv", lambda _value, consume, _timeout, **_options: consume())
    monkeypatch.chdir(tmp_path)


def resolve(*values):
    return resolve_inputs([str(value) for value in values], Settings())


def make_pdf(path, lines, title=None):
    """A minimal one-page PDF with a real text layer."""
    escaped = [line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)") for line in lines]
    stream = ("BT /F1 12 Tf 14 TL 50 750 Td " + " ".join(f"({line}) Tj T*" for line in escaped) + " ET").encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Title ({title or ''}) >>".encode(),
    ]
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (number, content)
    start = len(body)
    body += b"xref\n0 7\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    body += b"trailer << /Size 7 /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF" % start
    path.write_bytes(body)
    return path


@pytest.mark.parametrize("value,expected", [
    ("2310.10683", True), ("arXiv: 2310.10683v2", True), ("https://arxiv.org/pdf/2310.10683.pdf", True),
    ("10.1/x", False), ("10.1145/3442188.3445922", True), ("https://dl.acm.org/doi/10.1145/3442188.3445922", True),
    ("W2626778328", True), ("https://aclanthology.org/2025.semeval-1.308/", True),
    ("Attention Is All You Need", False), ("BERT", False), ("raw2", False),
    ("https://openreview.net/forum?id=abc", False), ("", False),
])
def test_identifiers_are_told_apart_from_titles(value, expected):
    assert is_identifier(value) is expected


def test_exact_title_is_accepted_and_versions_are_merged():
    result = resolve("large language model  unlearning")
    assert [(paper["title"], paper["citations"]) for paper in result["papers"]] == [("Large Language Model Unlearning", 694)]
    assert result["papers"][0]["matched_by"] == "exact title"
    assert result["seed_years"] == [2023, 2023]


def test_same_title_by_different_authors_is_not_guessed():
    result = resolve("Attention Is All You Need")
    assert result["papers"] == []
    assert [item["authors"] for item in result["ambiguous"][0]["candidates"]] == [["Ashish Vaswani"], ["J. Bishop"]]


def test_inexact_title_returns_candidates():
    result = resolve("Model Unlearning survey")
    assert result["ambiguous"][0]["reason"] == "No exact title match"
    assert len(result["ambiguous"][0]["candidates"]) == 2


def test_unknown_title_unsupported_page_and_missing_file_are_explained():
    reasons = [entry["reason"] for entry in resolve("Nothing like this", "https://openreview.net/forum?id=abc", "gone.csv")["unresolved"]]
    assert reasons[0].startswith("No paper with a similar title")
    assert "not a supported paper URL" in reasons[1]
    assert reasons[2] == "File not found"


def test_exhausted_allowance_is_named():
    Database.limited = True
    assert "daily keyless budget exhausted" in resolve("Some Title Here")["unresolved"][0]["reason"]


def test_csv_uses_ids_first_then_title_and_merges_duplicates(tmp_path):
    (tmp_path / "papers.csv").write_text(
        "Title,DOI\nLarge Language Model Unlearning,\nIgnored because of the ID,10.5555/cited\n"
        "Large Language Model Unlearning,10.9999/unknown\n,\nUnknown paper,\n", encoding="utf-8-sig")
    result = resolve(tmp_path / "papers.csv")
    assert [paper["title"] for paper in result["papers"]] == ["Large Language Model Unlearning", "Some Famous Cited Paper"]
    assert result["papers"][0]["sources"] == ["papers.csv row 2", "papers.csv row 4"]
    assert [entry["source"] for entry in result["unresolved"]] == ["papers.csv row 6"]


@pytest.mark.parametrize("name,content,expected", [
    ("a.csv", "W2\n2310.10683\n", [("W2", []), ("2310.10683", [])]),
    ("a.tsv", "arxiv id\tnote\n2310.10683\tx\n", [(None, ["arxiv:2310.10683"])]),
    ("a.json", '["W2", {"title": "T", "doi": "10.1/x"}, 5]', [("W2", []), ("T", ["10.1/x"]), None]),
    ("a.json", '{"papers": [{"id": "acl:2025.x-1.1"}]}', [(None, ["https://aclanthology.org/2025.x-1.1/"])]),
    ("a.txt", "# reading list\n- First paper\n2. Second paper\n\n2310.10683\n",
     [("First paper", []), ("Second paper", []), ("2310.10683", [])]),
    ("a.bib", '@string{x = "y"}\n@article{k1, title={The {LLM} Paper}, doi = "10.1/a"}\n'
              "@misc{k2,\n title = {Nested {A {B}} title},\n eprint = {2310.10683},\n archivePrefix={arXiv}}\n@misc{k3, year=2020}",
     [("The LLM Paper", ["10.1/a"]), ("Nested A B title", ["arxiv:2310.10683"]), None]),
])
def test_list_formats(tmp_path, name, content, expected):
    (tmp_path / name).write_text(content)
    items = read_list(tmp_path / name)
    assert [None if item.problem else (item.title, item.identifiers) for item in items] == expected


@pytest.mark.parametrize("name,content,problem", [
    ("a.json", "{broken", "could not be read"), ("a.csv", "", "No papers found"),
    ("a.csv", "color,size\nred,2\n", "Found: color, size"), ("a.json", "3", "Expected a list"),
])
def test_unusable_lists_say_why(tmp_path, name, content, problem):
    (tmp_path / name).write_text(content)
    assert problem in resolve(tmp_path / name)["unresolved"][0]["reason"]


def test_pdf_with_its_own_arxiv_stamp(tmp_path):
    make_pdf(tmp_path / "download.pdf", ["Large Language Model", "Unlearning", "arXiv:2310.10683v2 [cs.CL] 14 Feb 2024"])
    result = resolve(tmp_path / "download.pdf")
    assert result["papers"][0]["seed"] == "arxiv:2310.10683"


def test_pdf_never_takes_the_id_of_a_paper_it_cites(tmp_path):
    make_pdf(tmp_path / "mine.pdf", ["My Own New Manuscript", "We build on prior work, doi 10.5555/cited."])
    result = resolve(tmp_path / "mine.pdf")
    assert result["papers"] == []
    assert "My Own New Manuscript" in result["unresolved"][0]["first_page_text"]


def test_pdf_falls_back_to_a_metadata_title_found_on_the_page(tmp_path):
    make_pdf(tmp_path / "a.pdf", ["Large Language Model Unlearning", "Abstract"], title="Large Language Model Unlearning")
    make_pdf(tmp_path / "b.pdf", ["Something else entirely"], title="Large Language Model Unlearning")
    assert resolve(tmp_path / "a.pdf")["papers"][0]["matched_by"] == "exact title from the PDF"
    assert resolve(tmp_path / "b.pdf")["papers"] == []


def test_pdf_folder_reports_scans_broken_and_other_files(tmp_path):
    folder = tmp_path / "pdfs"
    (folder / "sub").mkdir(parents=True)
    make_pdf(folder / "sub" / "good.pdf", ["Large Language Model Unlearning", "arXiv:2310.10683"])
    make_pdf(folder / "2310.10683.pdf", [""])
    (folder / "broken.pdf").write_bytes(b"not a pdf")
    (folder / "notes.docx").write_bytes(b"x")
    result = resolve(folder)
    assert [paper["sources"] for paper in result["papers"]] == [["sub/good.pdf"]]
    assert "scan" in result["ambiguous"][0]["reason"] and "file name only" in result["ambiguous"][0]["reason"]
    assert "could not be read" in result["unresolved"][0]["reason"]
    assert result["files_not_read"] == ["notes.docx"]


def call(capsys, *argv):
    code = main([*argv])
    return code, json.loads(capsys.readouterr().out)


def test_cli_seeds_file_grows_with_the_users_choices(capsys, tmp_path):
    code, result = call(capsys, "resolve", "--json", "Large Language Model Unlearning", "Attention Is All You Need",
                        "--out", "work/seeds.json")
    assert code == 3 and result["papers_in_seeds_file"] == 1
    assert result["papers"][0]["abstract"] == "Abstract"
    code, result = call(capsys, "resolve", "--json", "W2", "--out", "work/seeds.json", "--append")
    assert code == 0 and result["papers_in_seeds_file"] == 2
    saved = json.loads((tmp_path / "work/seeds.json").read_text())
    assert [paper["seed"] for paper in saved["papers"]] == ["https://doi.org/10.1/unlearning", "W2"]
    (tmp_path / "other.json").write_text("{}")
    assert call(capsys, "resolve", "--json", "W2", "--out", "other.json", "--append")[0] == 2


def test_run_accepts_a_seeds_file_and_refuses_unclear_titles(capsys, monkeypatch, tmp_path):
    import citation_grapher.core.runner as runner_module
    from fakes import World

    monkeypatch.setattr(runner_module, "OpenAlexClient", World)
    options = ["--keywords", "unlearning", "--from", "2020", "--to", "2026"]
    code, error = call(capsys, "run", "--json", "--seeds", "Attention Is All You Need", *options)
    assert code == 2 and len(error["ambiguous"][0]["candidates"]) == 2
    assert not (tmp_path / "citation-grapher-out").exists()
    call(capsys, "resolve", "--json", "W2", "--out", "seeds.json")
    code, status = call(capsys, "run", "--json", "--seeds", "seeds.json", *options)
    assert code == 0 and status["run"].endswith("some-famous-cited-paper")


@pytest.mark.parametrize("name,role", [
    ("Paper Title", "paper_title"), ("Article Title", "title"), ("Title", "title"),
    ("Paper Link", "url"), ("Article URL", "url"), ("publication-url", "url"), ("PDF Link", "url"),
    ("Paper DOI", "doi"), ("DOI Link", "doi"), ("arXiv Link", "arxiv"), ("arXiv URL", "arxiv"), ("OpenAlex URL", "openalex"),
    ("Code Link", None), ("Dataset URL", None), ("Project Page URL", None), ("Notes", None), ("", None),
    ("Publication Title", None), ("Source title", None), ("Source", None),  # the journal in Zotero and Scopus
])
def test_column_names_are_recognized_only_when_unmistakable(name, role):
    assert column_role(name) == role


def test_paper_link_is_used_and_other_columns_are_reported(tmp_path):
    (tmp_path / "list.csv").write_text(
        "Paper Title,Code Link,Paper Link,Notes\n"
        "Wrong spelling of the title,https://arxiv.org/abs/9999.99999,https://arxiv.org/abs/2310.10683,good\n")
    result = resolve_inputs([str(tmp_path / "list.csv")], Settings())
    assert [(paper["title"], paper["matched_by"]) for paper in result["papers"]] == [("Large Language Model Unlearning", "ID")]
    assert result["requests_used"] == 1  # no title search
    assert result["columns_not_used"] == {"list.csv": ["Code Link", "Notes"]}


def test_arxiv_link_column_keeps_urls(tmp_path):
    (tmp_path / "list.csv").write_text("arXiv Link\nhttps://arxiv.org/abs/2310.10683\narxiv.org/abs/2310.10683\n2310.10683\n")
    assert [item.identifiers for item in read_list(tmp_path / "list.csv")] == [
        ["https://arxiv.org/abs/2310.10683"], ["https://arxiv.org/abs/2310.10683"], ["arxiv:2310.10683"]]


def test_a_list_of_ids_is_looked_up_together_and_missing_ones_again(tmp_path):
    (tmp_path / "four.txt").write_text("https://arxiv.org/abs/2310.10683\n10.5555/cited\nW2\nAttention Is All You Need\n")
    (tmp_path / "five.txt").write_text("https://arxiv.org/abs/2310.10683\n10.5555/cited\nW2\narxiv:2310.10683\n10.9999/none\n")
    few = resolve("four.txt")
    assert Database.asked == ["https://arxiv.org/abs/2310.10683", "10.5555/cited", "W2"]  # single lookups are free
    Database.asked = []
    many = resolve("five.txt")
    assert Database.asked == [5, "W2", "10.9999/none"]
    assert [paper["title"] for paper in many["papers"]] == [paper["title"] for paper in few["papers"]]
    assert [entry["input"] for entry in many["unresolved"]] == ["10.9999/none"]
    Database.asked = []
    resolve("https://arxiv.org/abs/2310.10683", "10.5555/cited", "W2", "arxiv:2310.10683", "10.9999/none")
    assert Database.asked[0] == 5  # also without a file
