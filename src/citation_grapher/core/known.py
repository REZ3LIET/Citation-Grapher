"""Mark the papers of a graph that the user already has. Works on saved files only, without requests."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from ..exports.writer import write_atomic
from ..inputs.lists import LIST_SUFFIXES, read_list
from ..inputs.pdfs import in_folder, read_pdf, squeeze
from ..providers.openalex import ACL_RE, ARXIV_RE, DOI_RE, OPENALEX_RE, normalized_text


FILE_NAME = "known.json"
SHOWN = 20  # entries named in the output of a command
BEGINNING = 3000  # characters of a PDF's first page that are kept: enough for the title and the authors
AUTHOR_AFTER_TITLE = 15  # letters that may stand between a title and its first author, such as a footnote mark


class KnownListError(Exception):
    """A list of known papers cannot be used."""


def paper_keys(value: str | None) -> set[str]:
    """Comparable forms of an ID or URL. arXiv and ACL papers are also known by a DOI."""
    text = re.sub(r"^openalex:", "", (value or "").strip(), flags=re.I)
    keys = set()
    # DOIs first: the end of one can look like an arXiv ID.
    if match := DOI_RE.search(text):
        doi = match.group(1).lower()
        keys.add(f"doi:{doi}")
        if arxiv := re.fullmatch(r"10\.48550/arxiv\.(.+?)(?:v\d+)?", doi):
            keys.add(f"arxiv:{arxiv.group(1)}")
        if acl := re.fullmatch(r"10\.18653/(?:v1/)?(.+)", doi):
            keys.add(f"acl:{acl.group(1)}")
    elif match := ACL_RE.search(text) or re.fullmatch(r"acl:(\S+)", text, re.I):
        keys.add("acl:" + re.sub(r"\.pdf$", "", match.group(1).lower()))
    elif match := ARXIV_RE.fullmatch(text):
        keys.add(f"arxiv:{match.group(1).lower()}")
    elif match := OPENALEX_RE.fullmatch(text):
        keys.add(f"openalex:{match.group(1).lower()}")
    return keys


def _pdf_entry(path: Path, source: str) -> dict:
    clues = read_pdf(path)
    return {"source": source, "title": clues.metadata_title, "ids": clues.identifiers,
            "own_ids": clues.own_identifiers, "problem": clues.problem,
            "first_page": clues.first_page[:BEGINNING]}


def read_known(paths: list[str], on_progress: Callable[[str], None] = lambda _message: None) -> tuple[list[dict], list[str]]:
    """The entries of the user's lists and PDFs, and the files of their folders that were not read.

    A list that cannot be read stops here: its papers would look new.
    """
    entries, not_read = [], []
    for value in paths:
        path = Path(value).expanduser()
        if path.is_dir():
            pdfs, others = in_folder(path)
            not_read += others
            if not pdfs:
                raise KnownListError(f"No PDF files in {value}")
            for number, item in enumerate(pdfs, 1):
                if number == 1 or number % 10 == 0:
                    on_progress(f"PDF {number}/{len(pdfs)}: {item.name}")
                entries.append(_pdf_entry(item, str(item.relative_to(path))))
            continue
        if path.suffix.lower() == ".pdf" and path.is_file():
            entries.append(_pdf_entry(path, path.name))
            continue
        if path.suffix.lower() not in LIST_SUFFIXES or not path.is_file():
            raise KnownListError(f"{value} is not a list, a PDF or a folder of PDFs. Supported lists: "
                                 f"{', '.join(sorted(LIST_SUFFIXES))}")
        items = read_list(path)
        if all(item.problem for item in items):
            raise KnownListError(f"{path.name}: {items[0].problem}")
        for item in items:
            ids = [item.title, *item.identifiers] if item.title and paper_keys(item.title) else item.identifiers
            entries.append({"source": item.source, "title": item.title, "ids": ids, "problem": item.problem})
    if entries and all(entry["problem"] for entry in entries):
        raise KnownListError(f"None of the files could be read. {entries[0]['source']}: {entries[0]['problem']}")
    return entries, not_read


def save(run_dir: Path, entries: list[dict] | None) -> None:
    if entries is None:
        (run_dir / FILE_NAME).unlink(missing_ok=True)
        return
    write_atomic(run_dir / FILE_NAME, json.dumps({"entries": entries}, ensure_ascii=False, indent=1))


def load(run_dir: Path) -> list[dict] | None:
    path = run_dir / FILE_NAME
    return json.loads(path.read_text(encoding="utf-8"))["entries"] if path.is_file() else None


def _author_follows(author: str, text: str, end: int) -> bool:
    """Whether the first author stands right behind the title. Otherwise the title may be the start of a longer one."""
    words = normalized_text(author).split()
    names = [squeeze(word) for word in {words[0], words[-1]}] if words else []
    behind = text[end:end + len(squeeze(author)) + AUTHOR_AFTER_TITLE]
    return bool(names) and all(name in behind for name in names)


def _match_pdf(entry: dict, by_key: dict, by_title: dict, papers: list[tuple[str, dict]]) -> tuple[list[dict], str | None]:
    """The paper that a PDF is, or nothing and perhaps a reason why that is unclear."""
    def with_id(values):
        return [by_key[key] for value in values for key in sorted(paper_keys(value)) if key in by_key]

    text = squeeze(entry["first_page"])
    on_page = lambda paper: len(squeeze(paper["title"])) >= 8 and squeeze(paper["title"]) in text
    own = with_id(entry["own_ids"])
    for paper in own:
        if on_page(paper):
            return [paper], None
    if entry["title"] and (same := by_title.get(normalized_text(entry["title"]))):
        return same, None
    named = [(len(title), paper) for title, paper in papers
             if len(title) >= 8 and paper["authors"] and title in text
             and any(_author_follows(paper["authors"][0], text, found.end()) for found in re.finditer(re.escape(title), text))]
    if named:
        longest = max(length for length, _ in named)
        return [paper for length, paper in named if length == longest], None
    if own:
        return [], f"it has the ID of \"{own[0]['title']}\", but not that title"
    # Any other ID may belong to a paper that it cites, and a title may be the beginning of a longer one.
    if likely := [paper for paper in with_id(entry["ids"]) if on_page(paper)]:
        return [], f"it is or cites \"{likely[0]['title']}\""
    return [], None


def why_missing(account: dict | None, left_out: list[dict]) -> None:
    """Say for the entries that are not in the graph whether the search found them and left them out."""
    if account is None:
        return
    reasons = {}
    for item in left_out:
        for key in {normalized_text(item["title"] or ""), *paper_keys(item["id"])} - {""}:
            reasons.setdefault(key, item["reason"])
    account["missing_why"] = [{"entry": entry, "left_out_because": next(
        (reasons[key] for key in (normalized_text(entry), *sorted(paper_keys(entry))) if key in reasons), None)}
        for entry in account["not_in_graph"]]


def short_account(account: dict | None, run_dir: Path) -> dict | None:
    """For command output: a list of hundreds of titles helps nobody there."""
    if account is None:
        return None
    return {**{key: value for key, value in account.items() if key not in {"not_in_graph", "missing_why", "unclear"}},
            "not_in_graph": len(account["not_in_graph"]),
            "found_but_left_out": sum(item["left_out_because"] is not None for item in account["missing_why"]),
            "not_in_graph_file": str((run_dir / "not_in_graph.csv").resolve()) if account["not_in_graph"] else None,
            "unclear": account["unclear"][:SHOWN], "unclear_total": len(account["unclear"])}


def mark(papers: list[dict], entries: list[dict] | None) -> dict | None:
    """Set `known` on every paper: True, False, or None when no list was given. Returns the account."""
    for paper in papers:
        paper["known"] = None if entries is None else False
    if entries is None:
        return None
    by_key, by_title = {}, {}
    for paper in papers:
        for form in [paper, *paper["versions"]]:
            for value in (form.get("canonical_id") or form.get("id"), form["doi"], form["openalex_id"], form["url"],
                          form["arxiv_id"] and f"arxiv:{form['arxiv_id']}"):
                for key in paper_keys(value):
                    by_key.setdefault(key, paper)
        by_title.setdefault(normalized_text(paper["title"]), []).append(paper)
    squeezed = [(squeeze(paper["title"]), paper) for paper in papers]
    missing, unclear = [], []
    for entry in entries:
        label = entry["title"] or entry["source"] if "first_page" in entry else entry["title"] or (entry["ids"][0] if entry["ids"] else entry["source"])
        if entry["problem"]:
            unclear.append({"entry": label, "reason": entry["problem"]})
            continue
        if "first_page" in entry:
            matches, doubt = _match_pdf(entry, by_key, by_title, squeezed)
            if doubt:
                unclear.append({"entry": entry["source"], "reason": doubt})
                continue
        else:
            keys = {key for value in entry["ids"] for key in paper_keys(value)}
            matches = [by_key[key] for key in sorted(keys) if key in by_key][:1]
            if not matches and entry["title"]:
                matches = by_title.get(normalized_text(entry["title"]), [])
        if len(matches) == 1:
            matches[0]["known"] = True
        elif matches:
            unclear.append({"entry": label, "reason": f"{len(matches)} papers in the graph have this title"})
        else:
            missing.append(label)
    found = [paper for paper in papers if not paper["seed"]]
    return {
        "entries": len(entries),
        "new": sum(not paper["known"] for paper in found),
        "already_yours": sum(bool(paper["known"]) for paper in found),
        "seeds_in_list": sum(bool(paper["known"]) for paper in papers if paper["seed"]),
        "not_in_graph": missing, "unclear": unclear,
    }
