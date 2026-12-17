"""One self-contained HTML file: no server, no network."""

from __future__ import annotations

import html
import json
from importlib import resources


NOT_ON_THE_PAGE = {"rejected", "unchecked", "filter_groups", "suggested_words", "coverage", "levelling", "your_list"}  # only the report and the commands use these


def _asset(name: str) -> str:
    return resources.files(__package__).joinpath("assets", name).read_text(encoding="utf-8")


def embed_json(value) -> str:
    """JSON that cannot end its <script> element, whatever the paper titles contain."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for character in ("<", ">", "&", " ", " "):
        text = text.replace(character, f"\\u{ord(character):04x}")
    return text


def build_html(graph: dict) -> str:
    parts = {
        "@@TITLE@@": html.escape(f"Citation graph: {graph['run']['run']}"),
        "@@STYLE@@": _asset("graph.css"),
        "@@DATA@@": embed_json({key: value for key, value in graph.items() if key not in NOT_ON_THE_PAGE}),
        "@@CYTOSCAPE@@": _asset("cytoscape.min.js"),
        "@@SCRIPT@@": _asset("graph.js"),
    }
    page = _asset("graph.html")
    # Split instead of replacing in turn, so paper text can never be taken for a placeholder.
    pieces = [page]
    for name, content in parts.items():
        pieces = [part for piece in pieces for part in _split(piece, name, content)]
    return "".join(piece if isinstance(piece, str) else piece[0] for piece in pieces)


def _split(piece, name: str, content: str) -> list:
    if not isinstance(piece, str):
        return [piece]  # inserted content is never searched again
    before, found, after = piece.partition(name)
    return [before, (content,), after] if found else [piece]
