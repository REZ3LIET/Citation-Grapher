"""Read paper lists. Every row becomes an item or a problem; nothing is skipped silently."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path


LIST_SUFFIXES = {".csv", ".tsv", ".json", ".txt", ".md", ".bib"}
ID_KEYS = ("doi", "arxiv_id", "arxiv", "openalex_id", "openalex", "paper_id", "id", "url", "link")
TITLE_KEYS = ("title", "paper_title", "paper", "name")
JSON_LIST_KEYS = ("papers", "seeds", "items", "references")


@dataclass
class Item:
    """One paper to look up: identifiers are tried in order, then the title."""

    source: str
    identifiers: list[str] = field(default_factory=list)
    title: str | None = None
    problem: str | None = None
    columns_not_used: list[str] = field(default_factory=list)  # of the whole table, on its first item

    @property
    def label(self) -> str:
        return self.title or (self.identifiers[0] if self.identifiers else self.source)


def _clean_key(key) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key or "").strip().lower()).strip("_")


def column_role(name) -> str | None:
    """The known key a column name stands for, or None.

    Extra words must be harmless: "Paper Link" is the paper's link, but "Code Link" may lead to
    another paper, and "Publication Title" and "Source title" are the journal in Zotero and Scopus.
    """
    key = _clean_key(name)
    if key in ID_KEYS or key in TITLE_KEYS:
        return key
    words = set(key.split("_"))
    if words - {"paper", "article"} == {"title"}:
        return "title"
    rest = words - {"paper", "article", "publication"}
    kinds = rest & {"doi", "arxiv", "openalex"}
    if len(kinds) == 1 and rest - kinds <= {"link", "url", "id"}:
        return kinds.pop()
    if rest & {"link", "url"} and rest <= {"link", "url", "pdf", "acl", "anthology"}:
        return "url"
    return None


def _from_mapping(row: dict, source: str) -> Item:
    values: dict[str, list[str]] = {}
    for name, value in row.items():
        role = column_role(name)
        if role and isinstance(value, (str, int, float)) and str(value).strip():
            values.setdefault(role, []).append(str(value).strip())
    identifiers = []
    for key, value in ((key, value) for key in ID_KEYS for value in values.get(key, [])):
        if re.match(r"(?:www\.|dx\.)?(?:arxiv|doi|openalex|aclanthology)\.org/", value, re.I):
            value = f"https://{value}"
        elif key in {"arxiv_id", "arxiv"} and re.fullmatch(r"[\w.\-/]+", value):
            value = f"arxiv:{value}"
        if key in {"paper_id", "id"}:
            acl = re.fullmatch(r"acl:(.+)", value, re.I)
            if acl:
                value = f"https://aclanthology.org/{acl.group(1)}/"
        if value not in identifiers:
            identifiers.append(value)
    title = next((values[key][0] for key in TITLE_KEYS if key in values), None)
    if not identifiers and not title:
        return Item(source, problem="No ID, URL or title in this entry")
    return Item(source, identifiers, title)


def _row(header: list[str], cells: list[str]) -> dict:
    """Cells by column name. A repeated name keeps its first cell that is not empty."""
    row: dict[str, str] = {}
    for name, cell in zip(header, cells):
        if not row.get(name, "").strip():
            row[name] = cell
    return row


def _read_table(text: str, name: str, delimiter: str) -> list[Item]:
    rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    filled = [(number, row) for number, row in enumerate(rows, 1) if any(cell.strip() for cell in row)]
    if not filled:
        return []
    header = [cell.strip() for cell in filled[0][1]]
    if any(column_role(cell) for cell in header):
        items = [_from_mapping(_row(header, row), f"{name} row {number}") for number, row in filled[1:]]
        if items:
            items[0].columns_not_used = [cell for cell in header if cell and not column_role(cell)]
        return items
    if all(len([cell for cell in row if cell.strip()]) == 1 for _, row in filled):
        return [Item(f"{name} row {number}", title=next(cell.strip() for cell in row if cell.strip()))
                for number, row in filled]
    return [Item(name, problem="No known column. Expected one of: "
                 f"{', '.join((*ID_KEYS, *TITLE_KEYS))}. Found: {', '.join(filled[0][1])}")]


def _read_json(text: str, name: str) -> list[Item]:
    data = json.loads(text)
    if isinstance(data, dict):
        data = next((data[key] for key in JSON_LIST_KEYS if isinstance(data.get(key), list)), [data])
    if not isinstance(data, list):
        return [Item(name, problem="Expected a list of papers")]
    items = []
    for number, entry in enumerate(data, 1):
        source = f"{name} entry {number}"
        if isinstance(entry, str) and entry.strip():
            items.append(Item(source, title=entry.strip()))
        elif isinstance(entry, dict):
            items.append(_from_mapping(entry, source))
        else:
            items.append(Item(source, problem="Expected a text or an object with an ID, URL or title"))
    return items


def _read_lines(text: str, name: str) -> list[Item]:
    items = []
    for number, line in enumerate(text.splitlines(), 1):
        value = re.sub(r"^\s*(?:[-*•]|\d{1,3}[.)])\s+", "", line).strip()
        if value and not value.startswith("#"):
            items.append(Item(f"{name} line {number}", title=value))
    return items


def _bib_fields(body: str) -> dict[str, str]:
    fields, position = {}, 0
    pattern = re.compile(r"([A-Za-z][\w-]*)\s*=\s*")
    while match := pattern.search(body, position):
        start = match.end()
        if start >= len(body):
            break
        if body[start] == "{":
            depth, end = 1, start + 1
            while end < len(body) and depth:
                depth += {"{": 1, "}": -1}.get(body[end], 0)
                end += 1
            value = body[start + 1:end - 1]
        elif body[start] == '"':
            end = body.find('"', start + 1)
            end = len(body) if end < 0 else end
            value, end = body[start + 1:end], end + 1
        else:
            end = body.find(",", start)
            end = len(body) if end < 0 else end
            value = body[start:end]
        fields.setdefault(match.group(1).lower(), " ".join(value.split()))
        position = end
    return fields


def _read_bib(text: str, name: str) -> list[Item]:
    items = []
    for match in re.finditer(r"@(\w+)\s*\{\s*([^,\s]*)\s*,", text):
        if match.group(1).lower() in {"string", "comment", "preamble"}:
            continue
        depth, end = 1, match.end()
        while end < len(text) and depth:
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            end += 1
        fields = _bib_fields(text[match.end():end - 1])
        row = {"doi": fields.get("doi"), "url": fields.get("url")}
        if fields.get("eprint") and "arxiv" in (fields.get("archiveprefix") or fields.get("eprinttype") or "arxiv").lower():
            row["arxiv"] = fields["eprint"]
        title = re.sub(r"\\[a-zA-Z]+\s*|[{}$\\]", "", fields.get("title", "")).strip()
        row["title"] = title or None
        items.append(_from_mapping(row, f"{name} {match.group(2) or 'entry'}"))
    return items


def read_list(path: Path) -> list[Item]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    suffix = path.suffix.lower()
    try:
        if suffix in {".csv", ".tsv"}:
            items = _read_table(text, path.name, "\t" if suffix == ".tsv" else ",")
        elif suffix == ".json":
            items = _read_json(text, path.name)
        elif suffix == ".bib":
            items = _read_bib(text, path.name)
        else:
            items = _read_lines(text, path.name)
    except (json.JSONDecodeError, csv.Error) as exc:
        return [Item(path.name, problem=f"File could not be read: {exc}")]
    return items or [Item(path.name, problem="No papers found in this file")]
