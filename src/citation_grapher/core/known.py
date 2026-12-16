"""Mark the papers of a graph that the user already has. Works on saved files only, without requests."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..exports.writer import write_atomic
from ..inputs.lists import LIST_SUFFIXES, read_list
from ..providers.openalex import ACL_RE, ARXIV_RE, DOI_RE, OPENALEX_RE, normalized_text


FILE_NAME = "known.json"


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
        if acl := re.fullmatch(r"10\.18653/v1/(.+)", doi):
            keys.add(f"acl:{acl.group(1)}")
    elif match := ACL_RE.search(text) or re.fullmatch(r"acl:(\S+)", text, re.I):
        keys.add("acl:" + re.sub(r"\.pdf$", "", match.group(1).lower()))
    elif match := ARXIV_RE.fullmatch(text):
        keys.add(f"arxiv:{match.group(1).lower()}")
    elif match := OPENALEX_RE.fullmatch(text):
        keys.add(f"openalex:{match.group(1).lower()}")
    return keys


def read_known(paths: list[str]) -> list[dict]:
    """The entries of the user's lists. A list that cannot be read stops here: its papers would look new."""
    entries = []
    for value in paths:
        path = Path(value).expanduser()
        if path.suffix.lower() not in LIST_SUFFIXES or not path.is_file():
            raise KnownListError(f"{value} is not a list file. Supported: {', '.join(sorted(LIST_SUFFIXES))}")
        items = read_list(path)
        if all(item.problem for item in items):
            raise KnownListError(f"{path.name}: {items[0].problem}")
        for item in items:
            ids = [item.title, *item.identifiers] if item.title and paper_keys(item.title) else item.identifiers
            entries.append({"source": item.source, "title": item.title, "ids": ids, "problem": item.problem})
    return entries


def save(run_dir: Path, entries: list[dict] | None) -> None:
    if entries is None:
        (run_dir / FILE_NAME).unlink(missing_ok=True)
        return
    write_atomic(run_dir / FILE_NAME, json.dumps({"entries": entries}, ensure_ascii=False, indent=1))


def load(run_dir: Path) -> list[dict] | None:
    path = run_dir / FILE_NAME
    return json.loads(path.read_text(encoding="utf-8"))["entries"] if path.is_file() else None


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
    missing, unclear = [], []
    for entry in entries:
        label = entry["title"] or (entry["ids"][0] if entry["ids"] else entry["source"])
        if entry["problem"]:
            unclear.append({"entry": label, "reason": entry["problem"]})
            continue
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
