from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable

import httpx

from .openalex import Work


ARXIV_ID_RE = re.compile(r"(?:arxiv:\s*|arxiv\.org/(?:abs|pdf)/)?([a-z-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?", re.I)
ATOM = {"atom": "http://www.w3.org/2005/Atom"}
SECONDS_BETWEEN_REQUESTS = 3.0  # requested by arXiv for its API
IDS_PER_REQUEST = 100
API_URL = "https://export.arxiv.org/api/query"

_last_request = float("-inf")


def _entries(params: dict, consume_request, timeout: float, transport=None, cache=None) -> list[dict]:
    """The papers in one answer of the arXiv API."""
    saved = cache.get(API_URL, params) if cache else None
    if saved is None:
        text = _ask(params, consume_request, timeout, transport)
    else:
        text = saved
    papers = _parse(text)
    if cache and saved is None and papers:  # arXiv also sends empty answers when it has a problem
        cache.put(API_URL, params, text)
    return papers


def _ask(params: dict, consume_request, timeout: float, transport) -> str:
    global _last_request
    consume_request()
    wait = _last_request + SECONDS_BETWEEN_REQUESTS - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()
    with httpx.Client(transport=transport, timeout=timeout, headers={"User-Agent": "Citation-Grapher/0.2"}) as client:
        response = client.get(API_URL, params=params)
        response.raise_for_status()
    return response.text


def _parse(text: str) -> list[dict]:
    papers = []
    for entry in ET.fromstring(text).findall("atom:entry", ATOM):
        raw_id = entry.findtext("atom:id", "", ATOM).rstrip("/").rsplit("/abs/", 1)[-1]
        arxiv_id = re.sub(r"v\d+$", "", raw_id)
        published = entry.findtext("atom:published", "", ATOM)
        papers.append({
            "arxiv_id": arxiv_id,
            "title": " ".join(entry.findtext("atom:title", "", ATOM).split()),
            "abstract": " ".join(entry.findtext("atom:summary", "", ATOM).split()),
            "year": int(published[:4]) if published[:4].isdigit() else None,
            "authors": [node.findtext("atom:name", "", ATOM) for node in entry.findall("atom:author", ATOM)],
            "url": f"https://arxiv.org/abs/{arxiv_id}",
        })
    return papers


def arxiv_work(paper: dict, resolution_method: str | None = None) -> Work:
    doi = f"10.48550/arxiv.{paper['arxiv_id'].lower()}"
    return Work(
        canonical_id=f"doi:{doi}", openalex_id=None, doi=doi, arxiv_id=paper["arxiv_id"],
        title=paper["title"] or "Untitled", authors=paper["authors"], year=paper["year"], venue="arXiv",
        abstract=paper["abstract"] or None, url=paper["url"], citation_count=None,
        raw={"provider": "arxiv", "publication": {"kind": "preprint", "venue": None}}, resolution_method=resolution_method,
    )


def search_arxiv_titles(
    title: str, limit: int, consume_request, timeout: float = 20.0, transport=None, cache=None,
) -> list[Work]:
    words = " ".join(re.findall(r"[^\W_]+", title))
    found = _entries({"search_query": f'ti:"{words}"', "start": 0, "max_results": limit},
                     consume_request, timeout, transport, cache)
    return [arxiv_work(paper, "title_search:arxiv") for paper in found]


def resolve_arxiv_many(
    arxiv_ids: Iterable[str], consume_request, timeout: float = 20.0, transport=None, cache=None,
) -> dict[str, dict]:
    """Papers by lowercase arXiv ID, in one request for up to 100. Unknown IDs are missing from the result."""
    ids = list(arxiv_ids)[:IDS_PER_REQUEST]
    if not ids:
        return {}
    found = _entries({"id_list": ",".join(ids), "max_results": len(ids)}, consume_request, timeout, transport, cache)
    return {paper["arxiv_id"].lower(): paper for paper in found}


def resolve_arxiv(value: str, consume_request, timeout: float = 20.0, cache=None) -> dict | None:
    match = ARXIV_ID_RE.search(value)
    if not match:
        return None
    arxiv_id = match.group(1)
    return resolve_arxiv_many([arxiv_id], consume_request, timeout, cache=cache).get(arxiv_id.lower())
