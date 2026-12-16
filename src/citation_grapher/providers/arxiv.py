from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import httpx

from .openalex import Work


ARXIV_ID_RE = re.compile(r"(?:arxiv:\s*|arxiv\.org/(?:abs|pdf)/)?([a-z-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?", re.I)
ATOM = {"atom": "http://www.w3.org/2005/Atom"}


def search_arxiv_titles(
    title: str, limit: int, consume_request, timeout: float = 20.0, transport=None,
) -> list[Work]:
    words = " ".join(re.findall(r"[^\W_]+", title))
    consume_request()
    with httpx.Client(transport=transport, timeout=timeout, headers={"User-Agent": "Citation-Grapher/0.2"}) as client:
        response = client.get(
            "https://export.arxiv.org/api/query",
            params={"search_query": f'ti:"{words}"', "start": 0, "max_results": limit},
        )
        response.raise_for_status()
    works: list[Work] = []
    for entry in ET.fromstring(response.text).findall("atom:entry", ATOM):
        raw_id = entry.findtext("atom:id", "", ATOM).rstrip("/").rsplit("/abs/", 1)[-1]
        arxiv_id = re.sub(r"v\d+$", "", raw_id)
        published = entry.findtext("atom:published", "", ATOM)
        doi = f"10.48550/arxiv.{arxiv_id.lower()}"
        works.append(Work(
            canonical_id=f"doi:{doi}", openalex_id=None, doi=doi, arxiv_id=arxiv_id,
            title=" ".join(entry.findtext("atom:title", "Untitled", ATOM).split()),
            authors=[node.findtext("atom:name", "", ATOM) for node in entry.findall("atom:author", ATOM)],
            year=int(published[:4]) if published[:4].isdigit() else None, venue="arXiv",
            abstract=" ".join(entry.findtext("atom:summary", "", ATOM).split()) or None,
            url=f"https://arxiv.org/abs/{arxiv_id}", citation_count=None,
            raw={"provider": "arxiv"}, resolution_method="title_search:arxiv",
        ))
    return works


def resolve_arxiv(value: str, consume_request, timeout: float = 20.0) -> dict | None:
    match = ARXIV_ID_RE.search(value)
    if not match:
        return None
    arxiv_id = match.group(1)
    consume_request()
    response = httpx.get(
        "https://export.arxiv.org/api/query",
        params={"id_list": arxiv_id},
        timeout=timeout,
        headers={"User-Agent": "Citation-Grapher/0.2"},
    )
    response.raise_for_status()
    root = ET.fromstring(response.text)
    entry = root.find("atom:entry", ATOM)
    if entry is None:
        return None
    title = " ".join((entry.findtext("atom:title", "", ATOM)).split())
    abstract = " ".join((entry.findtext("atom:summary", "", ATOM)).split())
    published = entry.findtext("atom:published", "", ATOM)
    return {
        "arxiv_id": arxiv_id,
        "title": title,
        "abstract": abstract,
        "year": int(published[:4]) if published[:4].isdigit() else None,
        "authors": [node.findtext("atom:name", "", ATOM) for node in entry.findall("atom:author", ATOM)],
        "url": f"https://arxiv.org/abs/{arxiv_id}",
    }

