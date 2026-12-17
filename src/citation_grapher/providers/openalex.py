from __future__ import annotations

import json
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from urllib.parse import quote

import httpx

from .publication import publication


DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[-._;()/:A-Z0-9]+)$", re.I)
ARXIV_RE = re.compile(r"(?:https?://arxiv\.org/(?:abs|pdf|html)/|arxiv:\s*)?([a-z-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?$", re.I)
OPENALEX_RE = re.compile(r"(?:https?://openalex\.org/)?(W\d+)$", re.I)
ACL_RE = re.compile(r"https?://(?:www\.)?aclanthology\.org/([^/?#]+)/?", re.I)

IDS_PER_REQUEST = 100
SEMANTIC_SCHOLAR = "https://api.semanticscholar.org"
SEMANTIC_SCHOLAR_PAGE = 1000
SEMANTIC_SCHOLAR_BATCH = 500
# Without a key, all of its users share one limit, and the first try is often refused.
SEMANTIC_SCHOLAR_SECONDS_BETWEEN = 1.0
# Without a key, OpenAlex accepts one search per second if it has more than five AND or OR.
SEARCH_SECONDS_BETWEEN = 1.1
SEMANTIC_SCHOLAR_RETRY_SECONDS = 2.0
# All that parse_work() reads. A list answer with only these fields is about a third smaller.
WORK_FIELDS = ("id,doi,ids,title,authorships,publication_year,primary_location,abstract_inverted_index,"
               "cited_by_count,referenced_works,type")


class ProviderBudgetExceeded(RuntimeError):
    pass


class ProviderRateLimited(RuntimeError):
    def __init__(self, retry_after_seconds: float | None, daily_budget_exhausted: bool = False):
        self.retry_after_seconds = retry_after_seconds
        self.daily_budget_exhausted = daily_budget_exhausted
        reason = "daily keyless budget exhausted" if daily_budget_exhausted else "request rate limited"
        retry = f"; retry after {int(retry_after_seconds)} seconds" if retry_after_seconds else ""
        super().__init__(f"Provider {reason}{retry}")


@dataclass(slots=True)
class Work:
    canonical_id: str
    openalex_id: str | None
    doi: str | None
    arxiv_id: str | None
    title: str
    authors: list[str]
    year: int | None
    venue: str | None
    abstract: str | None
    url: str | None
    citation_count: int | None
    referenced_works: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    resolution_method: str | None = None

    @property
    def versions(self) -> list[dict]:
        """Other versions of this paper that were merged into it (see discovery/versions.py)."""
        return self.raw.get("merged_versions", [])

    @property
    def openalex_ids(self) -> list[str]:
        ids = [self.openalex_id, *(version["openalex_id"] for version in self.versions)]
        return [value for value in dict.fromkeys(ids) if value]


class _CitationMetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        attributes = {key.lower(): value for key, value in attrs if value is not None}
        name = attributes.get("name", "").lower()
        content = attributes.get("content")
        if name.startswith("citation_") and content:
            self.values.setdefault(name, []).append(content.strip())


class _ArxivBibliographyParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[dict] = []
        self.current: dict | None = None
        self.current_anchor: dict | None = None
        self.in_tag = False
        self.in_block = False
        self.block_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key.lower(): value for key, value in attrs if value is not None}
        classes = set(attributes.get("class", "").split())
        if tag.lower() == "li" and attributes.get("id", "").startswith("bib.bib"):
            self.current = {"text_parts": [], "anchors": [], "tag_parts": [], "blocks": []}
        elif self.current is not None and tag.lower() == "a":
            self.current_anchor = {"href": attributes.get("href", ""), "text_parts": []}
        elif self.current is not None and tag.lower() == "span" and "ltx_tag_bibitem" in classes:
            self.in_tag = True
        elif self.current is not None and tag.lower() == "span" and "ltx_bibblock" in classes:
            self.in_block = True
            self.block_parts = []

    def handle_data(self, data: str) -> None:
        if self.current is None:
            return
        self.current["text_parts"].append(data)
        if self.current_anchor is not None:
            self.current_anchor["text_parts"].append(data)
        if self.in_tag:
            self.current["tag_parts"].append(data)
        if self.in_block:
            self.block_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.current is None:
            return
        if tag.lower() == "a" and self.current_anchor is not None:
            self.current_anchor["text"] = " ".join("".join(
                self.current_anchor.pop("text_parts")
            ).split())
            self.current["anchors"].append(self.current_anchor)
            self.current_anchor = None
        elif tag.lower() == "span" and self.in_tag:
            self.in_tag = False
        elif tag.lower() == "span" and self.in_block:
            block = " ".join("".join(self.block_parts).split()).strip()
            if block:
                self.current["blocks"].append(block)
            self.block_parts = []
            self.in_block = False
        elif tag.lower() == "li":
            raw = " ".join("".join(self.current.pop("text_parts")).split())
            tag_text = " ".join("".join(self.current.pop("tag_parts")).split())
            anchors = self.current.get("anchors", [])
            title = max((item.get("text", "") for item in anchors), key=len, default=None)
            blocks = self.current.get("blocks", [])
            if not title and len(blocks) >= 2:
                # LaTeXML normally emits authors/year, title, then venue as
                # separate bibliography blocks. Plain-text titles have no link.
                title = blocks[1].strip().rstrip(".") or None
            combined = " ".join([raw, *(item.get("href", "") for item in anchors)])
            doi_match = re.search(r"10\.\d{4,9}/[^\s\"<>?#]+", combined, re.I)
            arxiv_match = re.search(r"(?:arxiv[:./ ]+|arxiv\.org/(?:abs|pdf)/)(\d{4}\.\d{4,5})", combined, re.I)
            year_match = re.search(r"\b((?:19|20)\d{2})\b", raw)
            author_block = blocks[0] if blocks else tag_text
            author_block = re.sub(r"\s+(?:19|20)\d{2}[a-z]?\.?\s*$", "", author_block, flags=re.I)
            first_author = re.split(r",|\s+(?:et\s+al\.|and|&)\s+", author_block, maxsplit=1, flags=re.I)[0]
            title_url = next((item.get("href") for item in anchors if item.get("text") == title), None)
            self.references.append({
                "title": title, "doi": doi_match.group(0).rstrip(".,;)") if doi_match else None,
                "arxiv_id": arxiv_match.group(1) if arxiv_match else None,
                "year": int(year_match.group(1)) if year_match else None,
                "first_author": first_author or None, "raw": raw,
                "url": title_url, "position": len(self.references) + 1,
            })
            self.current = None


def normalized_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(re.findall(r"[a-z0-9]+", decomposed))


def _conservative_metadata_match(payload: dict, title: str, authors: list[str], year: int | None) -> bool:
    candidate = parse_work(payload)
    if normalized_text(candidate.title) != normalized_text(title):
        return False
    if year is not None and candidate.year != year:
        return False
    candidate_authors = {normalized_text(author) for author in candidate.authors}
    expected_authors = {normalized_text(author) for author in authors}
    return bool(expected_authors) and expected_authors.issubset(candidate_authors)


def _conservative_reference_match(payload: dict, reference: dict) -> bool:
    candidate = parse_work(payload)
    title = reference.get("title")
    if not title or normalized_text(candidate.title) != normalized_text(title):
        return False
    year = reference.get("year")
    if year is not None and candidate.year != year:
        return False
    first_author = normalized_text(reference.get("first_author") or "")
    if not first_author or not candidate.authors:
        return False
    expected_surname = first_author.split()[-1]
    return expected_surname in normalized_text(candidate.authors[0]).split()


def _abstract_from_inverted(index: dict | None) -> str | None:
    if not index:
        return None
    positioned = [(position, word) for word, positions in index.items() for position in positions]
    return " ".join(word for _, word in sorted(positioned)) or None


def _batches(values: list[str]) -> list[list[str]]:
    return [values[start : start + IDS_PER_REQUEST] for start in range(0, len(values), IDS_PER_REQUEST)]


def _short_openalex_id(value: str | None) -> str | None:
    if not value:
        return None
    return value.rstrip("/").rsplit("/", 1)[-1].upper()


def parse_work(payload: dict, resolution_method: str | None = None) -> Work:
    openalex_id = _short_openalex_id(payload.get("id"))
    doi = payload.get("doi")
    if doi:
        doi = doi.lower().removeprefix("https://doi.org/")
    ids = payload.get("ids") or {}
    arxiv_id = ids.get("arxiv")
    if arxiv_id:
        arxiv_id = arxiv_id.rstrip("/").rsplit("/", 1)[-1]
    elif doi and doi.startswith("10.48550/arxiv."):
        arxiv_id = doi.removeprefix("10.48550/arxiv.")
    canonical = f"doi:{doi}" if doi else f"openalex:{openalex_id}"
    primary = payload.get("primary_location") or {}
    source = primary.get("source") or {}
    return Work(
        canonical_id=canonical,
        openalex_id=openalex_id,
        doi=doi,
        arxiv_id=arxiv_id,
        title=(payload.get("title") or "Untitled").strip(),
        authors=[
            entry.get("author", {}).get("display_name", "").strip()
            for entry in payload.get("authorships") or []
            if entry.get("author", {}).get("display_name")
        ],
        year=payload.get("publication_year"),
        venue=source.get("display_name"),
        abstract=_abstract_from_inverted(payload.get("abstract_inverted_index")),
        url=primary.get("landing_page_url") or (f"https://doi.org/{doi}" if doi else payload.get("id")),
        citation_count=payload.get("cited_by_count"),
        referenced_works=[_short_openalex_id(item) for item in payload.get("referenced_works") or []],
        raw={**payload, "publication": publication(
            doi, source.get("display_name"), payload.get("type"), source.get("type"), primary.get("landing_page_url"))},
        resolution_method=resolution_method,
    )


def parse_semantic_scholar_work(payload: dict) -> Work:
    external_ids = payload.get("externalIds") or {}
    doi = external_ids.get("DOI")
    doi = doi.lower() if doi else None
    arxiv_id = external_ids.get("ArXiv")
    if doi:
        canonical = f"doi:{doi}"
    elif arxiv_id:
        doi = f"10.48550/arxiv.{arxiv_id.lower()}"
        canonical = f"doi:{doi}"
    else:
        canonical = f"semantic_scholar:{payload['paperId']}"
    url = payload.get("url")
    if not url and arxiv_id:
        url = f"https://arxiv.org/abs/{arxiv_id}"
    elif not url and doi:
        url = f"https://doi.org/{doi}"
    return Work(
        canonical_id=canonical, openalex_id=None, doi=doi, arxiv_id=arxiv_id,
        title=(payload.get("title") or "Untitled").strip(),
        authors=[
            author.get("name", "").strip()
            for author in payload.get("authors") or []
            if author.get("name")
        ],
        year=payload.get("year"), venue=payload.get("venue"),
        abstract=payload.get("abstract"), url=url,
        citation_count=payload.get("citationCount"), referenced_works=[],
        raw={
            "provider": "semantic_scholar",
            "semantic_scholar_id": payload.get("paperId"),
            "publication": publication(doi, payload.get("venue"), url=url),
        },
        resolution_method="citation_edge:semantic_scholar",
    )


class OpenAlexClient:
    def __init__(
        self, base_url: str, timeout: float = 20.0, transport=None, *,
        max_retries: int = 3, retry_base_seconds: float = 0.5,
        retry_max_seconds: float = 8.0, sleeper=time.sleep, api_key=None, cache=None,
    ):
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.sleeper = sleeper
        self.api_key = api_key  # a pydantic SecretStr, so it cannot be printed by accident
        self.base_url = base_url.rstrip("/")
        self.cache = cache  # an AnswerCache, or None
        self._last_shared = self._last_search = float("-inf")
        self._looked_up: dict[str, Work | None] = {}
        self.answer_was_saved = False  # whether the last answer came from there
        self.client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "Citation-Grapher/0.2 (keyless literature discovery)"},
        )

    def close(self) -> None:
        self.client.close()
        if self.cache:
            self.cache.close()

    def _request(self, path: str, params: dict | None, consume_request, *, body: dict | None = None) -> httpx.Response:
        """A GET request, or with a `body` a question that some sites take as POST."""
        # Relative paths are OpenAlex. Absolute URLs are other sites, which must not see the key.
        headers = (
            {"Authorization": f"Bearer {self.api_key.get_secret_value()}"}
            if self.api_key and path.startswith("/") else None
        )
        shared = path.startswith(SEMANTIC_SCHOLAR)
        for attempt in range(self.max_retries + 1):
            consume_request()
            if shared:
                wait = self._last_shared + SEMANTIC_SCHOLAR_SECONDS_BETWEEN - time.monotonic()
                if wait > 0:
                    self.sleeper(wait)
                self._last_shared = time.monotonic()
            response = self.client.request("GET" if body is None else "POST", path, params=params, headers=headers, json=body)
            if response.status_code not in {429, 500, 502, 503, 504}:
                response.raise_for_status()
                return response
            retry_after = response.headers.get("Retry-After", "")
            try:
                delay = float(retry_after)
            except ValueError:
                delay = (SEMANTIC_SCHOLAR_RETRY_SECONDS if shared else self.retry_base_seconds) * (2 ** attempt)
            if response.status_code == 429 and (
                delay > self.retry_max_seconds or attempt == self.max_retries
            ):
                raise ProviderRateLimited(
                    delay if retry_after else None,
                    daily_budget_exhausted=response.headers.get("X-RateLimit-Remaining") == "0",
                )
            if attempt == self.max_retries:
                response.raise_for_status()
            self.sleeper(min(max(0.0, delay), self.retry_max_seconds))
        raise RuntimeError("Provider retry loop ended unexpectedly")

    def _get(self, path: str, params: dict | None, consume_request, *, reuse: bool = True) -> dict:
        """One JSON answer. A saved one uses no request; only OpenAlex answers are saved."""
        cache = self.cache if path.startswith("/") else None
        saved = cache.get(self.base_url + path, params) if cache and reuse else None
        self.answer_was_saved = saved is not None
        if saved is not None:
            return json.loads(saved)
        response = self._request(path, params, consume_request)
        payload = response.json()
        if cache:
            cache.put(self.base_url + path, params, response.text)
        return payload

    def resolve(self, value: str, consume_request) -> Work | None:
        cleaned = value.strip()
        doi_match = DOI_RE.search(cleaned)
        openalex_match = OPENALEX_RE.search(cleaned)
        arxiv_match = ARXIV_RE.search(cleaned)
        try:
            if doi_match:
                payload = self._get(f"/works/https://doi.org/{quote(doi_match.group(1), safe='')}", None, consume_request)
                return parse_work(payload, "provider_identifier:doi")
            if openalex_match:
                payload = self._get(f"/works/{openalex_match.group(1).upper()}", None, consume_request)
                return parse_work(payload, "provider_identifier:openalex")
            if arxiv_match:
                arxiv_id = arxiv_match.group(1)
                doi = f"10.48550/arXiv.{arxiv_id}"
                payload = self._get(f"/works/https://doi.org/{quote(doi, safe='')}", None, consume_request)
                work = parse_work(payload, "provider_identifier:arxiv_doi")
                work.arxiv_id = arxiv_id
                return work
            acl_match = ACL_RE.fullmatch(cleaned)
            if acl_match:
                return self._resolve_acl(re.sub(r"\.pdf$", "", acl_match.group(1), flags=re.I), consume_request)
            # An arbitrary URL path is not paper metadata. Searching it and
            # accepting the first result can silently substitute another paper.
            return None
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise

    def _by_dois(self, dois: list[str], consume_request, method: str) -> dict[str, Work]:
        """Papers by the DOI asked for, in one request for up to 100.

        OpenAlex may keep an arXiv paper under its published DOI, so the arXiv ID in the record counts too.
        """
        # Commas and pipes are filter syntax.
        asked = {doi for doi in (item.lower() for item in dois) if not re.search(r"[,|]", doi)}
        if not asked:
            return {}
        payload = self._get("/works", {
            "filter": f"doi:{'|'.join(sorted(asked))}", "select": WORK_FIELDS, "per-page": IDS_PER_REQUEST,
        }, consume_request)
        works = [parse_work(item, method) for item in payload.get("results") or []]
        found = {work.doi: work for work in works if work.doi in asked}
        by_arxiv: dict[str, list[Work]] = {}
        for work in works:
            if work.arxiv_id:
                by_arxiv.setdefault(f"10.48550/arxiv.{work.arxiv_id.lower()}", []).append(work)
        for doi, matches in by_arxiv.items():
            if doi in asked and doi not in found and len(matches) == 1:
                found[doi] = matches[0]
        return found

    def resolve_many(self, values: Iterable[str], consume_request) -> dict[str, Work]:
        """The part of lookup_many() that callers need when they try the missing values on their own."""
        return self.lookup_many(values, consume_request)[0]

    def lookup_many(self, values: Iterable[str], consume_request) -> tuple[dict[str, Work], bool]:
        """What resolve() returns for each value, with few requests.

        Values that are missing from the result have to go through resolve(): other kinds of IDs, papers that
        were not found, and batches that failed. The second result is True when a batch failed.
        Values asked for before, also unknown ones, are not asked for again.
        """
        values = list(dict.fromkeys(values))
        resolved = {value: replace(work) for value in values if (work := self._looked_up.get(value))}
        waiting = [value for value in values if value not in self._looked_up]
        dois: dict[str, list[tuple[str, str | None]]] = {}
        identifiers: dict[str, list[str]] = {}
        for value in waiting:
            cleaned = value.strip()
            if match := DOI_RE.search(cleaned):
                dois.setdefault(match.group(1).lower(), []).append((value, None))
            elif match := OPENALEX_RE.search(cleaned):
                identifiers.setdefault(match.group(1).upper(), []).append(value)
            elif match := ARXIV_RE.search(cleaned):
                dois.setdefault(f"10.48550/arxiv.{match.group(1).lower()}", []).append((value, match.group(1)))
        failed = False
        try:
            for batch in _batches(list(dois)):
                for doi, work in self._by_dois(batch, consume_request, "provider_identifier:doi").items():
                    for value, arxiv_id in dois[doi]:
                        resolved[value] = replace(work) if arxiv_id is None else replace(
                            work, arxiv_id=arxiv_id, resolution_method="provider_identifier:arxiv_doi")
            for batch in _batches(list(identifiers)):
                for work in self.works_by_ids(batch, consume_request):
                    for value in identifiers.get(work.openalex_id, ()):
                        resolved[value] = replace(work, resolution_method="provider_identifier:openalex")
        except (httpx.HTTPError, ValueError, ProviderRateLimited, ProviderBudgetExceeded):
            failed = True
        else:
            self._looked_up.update({value: None for value in waiting})
        self._looked_up.update({value: replace(resolved[value]) for value in waiting if value in resolved})
        return resolved, failed

    def _resolve_acl(self, anthology_id: str, consume_request) -> Work | None:
        url = f"https://aclanthology.org/{anthology_id}/"  # without the last slash the site only redirects
        response = self._request(url, None, consume_request)
        parser = _CitationMetaParser()
        parser.feed(response.text)
        title = next(iter(parser.values.get("citation_title", [])), None)
        authors = parser.values.get("citation_author", [])
        publication_date = next(iter(parser.values.get("citation_publication_date", [])), "")
        year_match = re.match(r"(\d{4})", publication_date)
        year = int(year_match.group(1)) if year_match else None
        if not title or not authors:
            return None

        # The ACL identifier and page metadata are independently sufficient to
        # preserve the seed even when OpenAlex has not indexed an equivalent.
        acl_work = Work(
            canonical_id=f"acl:{anthology_id.lower()}", openalex_id=None, doi=None,
            arxiv_id=None, title=title, authors=authors, year=year,
            venue=next(iter(parser.values.get("citation_conference_title", [])), None),
            abstract=None, url=url, citation_count=None, referenced_works=[],
            raw={"provider": "acl_anthology", "anthology_id": anthology_id},
            resolution_method="provider_identifier:acl_anthology",
        )
        if doi := DOI_RE.search(next(iter(parser.values.get("citation_doi", [])), "")):
            try:
                payload = self._get(f"/works/https://doi.org/{quote(doi.group(1), safe='')}", None, consume_request)
                if normalized_text(payload.get("title") or "") == normalized_text(title):
                    work = parse_work(payload, "provider_identifier:acl_doi")
                    work.raw.setdefault("seed_source", {"provider": "acl_anthology", "id": anthology_id})
                    return work
            except httpx.HTTPError:
                pass  # OpenAlex may have the paper without this DOI
        try:
            payload = self._get("/works", {"search": title, "select": WORK_FIELDS, "per-page": 5}, consume_request)
        except (httpx.HTTPError, ProviderBudgetExceeded):
            return acl_work
        for result in payload.get("results") or []:
            if _conservative_metadata_match(result, title, authors, year):
                work = parse_work(result, "conservative_title_author_match:acl_to_openalex")
                work.raw.setdefault("seed_source", {"provider": "acl_anthology", "id": anthology_id})
                return work
        return acl_work

    def works_by_ids(self, ids: list[str], consume_request) -> list[Work]:
        works: list[Work] = []
        for batch in _batches([item for item in ids if item]):
            payload = self._get(
                "/works",
                {"filter": f"openalex_id:{'|'.join(batch)}", "select": WORK_FIELDS, "per-page": IDS_PER_REQUEST},
                consume_request,
            )
            works.extend(parse_work(item) for item in payload.get("results") or [])
        return works

    def search_titles(self, title: str, limit: int, consume_request) -> list[Work]:
        # Commas, pipes and colons are filter syntax, and quotes or wildcards change the search.
        words = " ".join(re.sub(r"[,|:!\"&()*?~+]", " ", title).split())
        payload = self._get("/works", {"filter": f"title.search:{words}", "select": WORK_FIELDS, "per-page": limit}, consume_request)
        return [parse_work(item, "title_search:openalex") for item in payload.get("results") or []]

    def search_works(self, filters: list[str], limit: int, consume_request) -> list[Work]:
        """The best-cited papers for these OpenAlex filters, such as `title.search.exact:...`."""
        payload = self._get("/works", {
            "filter": ",".join(filters), "sort": "cited_by_count:desc", "select": WORK_FIELDS, "per-page": limit, "page": 1,
        }, self._paced(consume_request))
        return [parse_work(item, "topic_search:openalex") for item in payload.get("results") or []]

    def _paced(self, consume_request):
        """For searches. The waiting is only done before a real request."""
        def paced() -> None:
            wait = self._last_search + SEARCH_SECONDS_BETWEEN - time.monotonic()
            if wait > 0:
                self.sleeper(wait)
            self._last_search = time.monotonic()
            consume_request()
        return paced

    def backward(self, work: Work, limit: int, consume_request) -> tuple[list[Work], dict]:
        if not work.referenced_works and work.arxiv_id:
            return self._backward_from_arxiv(work, limit, consume_request)
        ids = work.referenced_works[:limit]
        works = self.works_by_ids(ids, consume_request)
        capped = len(work.referenced_works) > limit
        return works, {
            "retrieved": len(works),
            "known_total": len(work.referenced_works),
            "capped": capped,
            "reason": "candidate_budget" if capped else None,
        }

    def _backward_from_arxiv(
        self, work: Work, limit: int, consume_request
    ) -> tuple[list[Work], dict]:
        response = self._request(f"https://arxiv.org/html/{work.arxiv_id}", None, consume_request)
        parser = _ArxivBibliographyParser()
        parser.feed(response.text)
        references = parser.references
        works: list[Work] = []
        unresolved = 0
        lookup_failures = 0
        provisional = 0
        seen: set[str] = set()
        limited = references[:limit]
        by_doi: dict[str, dict] = {}
        for reference in limited:
            doi = reference.get("doi")
            if not doi and reference.get("arxiv_id"):
                doi = f"10.48550/arxiv.{reference['arxiv_id']}"
            if doi:
                by_doi[doi.lower()] = reference

        resolved_positions: set[int] = set()
        for batch in _batches(list(by_doi)):
            try:
                for doi, resolved in self._by_dois(batch, consume_request, "bibliography_identifier").items():
                    reference = by_doi[doi]
                    resolved_positions.add(reference["position"])
                    if resolved.canonical_id in seen or resolved.canonical_id == work.canonical_id:
                        continue
                    seen.add(resolved.canonical_id)
                    resolved.raw.setdefault("bibliography_evidence", {
                        "source_arxiv_id": work.arxiv_id,
                        "reference_position": reference["position"],
                        "raw_reference": reference.get("raw"),
                    })
                    works.append(resolved)
            except (httpx.HTTPError, ProviderBudgetExceeded, ProviderRateLimited):
                lookup_failures += len(batch)

        # An arXiv identifier is authoritative even when OpenAlex has not indexed the work.
        from .arxiv import arxiv_work, resolve_arxiv_many

        at_arxiv: dict[str, dict] = {}
        arxiv_failed: set[str] = set()
        for batch in _batches(list(dict.fromkeys(
            reference["arxiv_id"].lower() for reference in limited
            if reference.get("arxiv_id") and reference["position"] not in resolved_positions
        ))):
            try:
                at_arxiv.update(resolve_arxiv_many(batch, consume_request, cache=self.cache))
            except (httpx.HTTPError, ET.ParseError, ProviderBudgetExceeded):
                arxiv_failed.update(batch)

        for reference in limited:
            if reference["position"] in resolved_positions:
                continue
            resolved = None
            try:
                if reference.get("arxiv_id"):
                    arxiv_id = reference["arxiv_id"].lower()
                    lookup_failures += arxiv_id in arxiv_failed
                    metadata = at_arxiv.get(arxiv_id)
                    if metadata and metadata.get("year") is not None:
                        resolved = arxiv_work(metadata, "bibliography_identifier:arxiv_api")
                elif reference.get("url") and ACL_RE.fullmatch(reference["url"]):
                    resolved = self.resolve(reference["url"], consume_request)
                elif reference.get("title"):
                    search = self._get(
                        "/works", {"search.exact": reference["title"], "select": WORK_FIELDS, "per-page": 5}, consume_request
                    )
                    payload = next((
                        item for item in search.get("results") or []
                        if _conservative_reference_match(item, reference)
                    ), None)
                    if payload is not None:
                        resolved = parse_work(payload, "bibliography_exact_title_author_year_match")
            except (httpx.HTTPError, ProviderBudgetExceeded, ProviderRateLimited):
                lookup_failures += 1

            if resolved is None:
                unresolved += 1
                # Retain source-attested entries without claiming a canonical
                # match. A known year is required so run year constraints and
                # the non-null storage schema remain truthful.
                if reference.get("year") is None:
                    continue
                provisional += 1
                resolved = Work(
                    canonical_id=(
                        f"bibliography:arxiv:{work.arxiv_id}:ref:{reference['position']}"
                    ),
                    openalex_id=None, doi=None, arxiv_id=None,
                    title=reference.get("title") or reference.get("raw") or "Unresolved reference",
                    authors=[reference["first_author"]] if reference.get("first_author") else [],
                    year=reference["year"], venue=None, abstract=None,
                    url=reference.get("url"), citation_count=None,
                    raw={"provider": "source_bibliography", "resolution_status": "source_attested_unresolved"},
                    resolution_method="source_attested_unresolved",
                )

            if resolved.canonical_id in seen or resolved.canonical_id == work.canonical_id:
                continue
            seen.add(resolved.canonical_id)
            resolved.raw.setdefault("bibliography_evidence", {
                "source_arxiv_id": work.arxiv_id,
                "reference_position": reference["position"],
                "raw_reference": reference.get("raw"),
            })
            resolved_positions.add(reference["position"])
            works.append(resolved)
        capped = len(references) > limit
        return works, {
            "retrieved": len(works), "known_total": len(references),
            "bibliography_total": len(references), "unresolved": unresolved,
            "provisional": provisional, "lookup_failures": lookup_failures,
            "source": "arxiv_html_bibliography", "capped": capped,
            "failed": bool(lookup_failures),
            "reason": (
                "provider_failure" if lookup_failures else
                "candidate_budget" if capped else
                "unresolved_bibliography_entries" if unresolved else None
            ),
        }

    def forward(
        self,
        work: Work,
        min_year: int,
        max_year: int,
        max_pages: int,
        candidate_limit: int,
        consume_request,
    ) -> tuple[list[Work], dict]:
        openalex_report: dict
        if not work.openalex_id:
            openalex_report = {
                "provider": "openalex", "retrieved": 0, "unsupported": True,
                "reason": "missing_openalex_id",
            }
            works = []
        else:
            try:
                works, openalex_report = self._forward_openalex(
                    work, min_year, max_year, max_pages, candidate_limit,
                    consume_request,
                )
            except ProviderBudgetExceeded:
                raise
            except ProviderRateLimited as exc:
                works = []
                openalex_report = {
                    "provider": "openalex", "retrieved": 0, "failed": True,
                    "reason": "provider_daily_budget" if exc.daily_budget_exhausted else "provider_rate_limited",
                    "retry_after_seconds": exc.retry_after_seconds,
                }
            except httpx.HTTPError as exc:
                works = []
                openalex_report = {
                    "provider": "openalex", "retrieved": 0, "failed": True,
                    "reason": type(exc).__name__,
                }
        if works:
            openalex_report.setdefault("provider", "openalex")
            openalex_report["provider_attempts"] = [dict(openalex_report)]
            return works, openalex_report

        semantic_works, semantic_report = self._forward_semantic_scholar(
            work, min_year, max_year, max_pages, candidate_limit, consume_request,
        )
        report = dict(semantic_report)
        report["provider_attempts"] = [openalex_report, semantic_report]
        if semantic_works:
            report["fallback_from"] = "openalex"
            return semantic_works, report
        report["failed"] = bool(openalex_report.get("failed") or semantic_report.get("failed"))
        if report["failed"]:
            report["reason"] = semantic_report.get("reason") or openalex_report.get("reason")
        elif openalex_report.get("unsupported") and semantic_report.get("unsupported"):
            report["unsupported"] = True
            report["reason"] = "missing_provider_identifier"
        return [], report

    def _forward_openalex(
        self,
        work: Work,
        min_year: int,
        max_year: int,
        max_pages: int,
        candidate_limit: int,
        consume_request,
    ) -> tuple[list[Work], dict]:
        per_page = min(100, candidate_limit)
        works, known_total, pages, failure = self._citing_pages(
            work, min_year, max_year, range(1, max_pages + 1), candidate_limit, per_page, None, True, consume_request)
        more = bool(failure) or known_total is None or pages * per_page < known_total
        capped = more or len(works) > candidate_limit
        report = {
            "provider": "openalex",
            "retrieved": min(len(works), candidate_limit),
            "known_total": known_total,
            "pages": pages,
            "capped": capped,
            "reason": "later_page_failed" if failure else ("page_or_candidate_budget" if capped else None),
        }
        if failure:
            report["error_type"] = failure
        return works[:candidate_limit], report

    def _citing_pages(
        self, work: Work, min_year: int, max_year: int, numbers: range, limit: int, per_page: int, search: str | None,
        reuse: bool, consume_request,
    ) -> tuple[list[Work], int | None, int, str | None]:
        """Papers on these pages of the citing papers, best cited first: (papers, total, pages read, failure)."""
        # Without an API key OpenAlex serves numbered pages (up to 10,000 results) and refuses
        # `cursor` after the first page.
        works: list[Work] = []
        pages, known_total = 0, None
        filters = [f"cites:{'|'.join(work.openalex_ids)}", f"from_publication_date:{min_year}-01-01",
                   f"to_publication_date:{max_year}-12-31"]
        if search:
            filters.append(f"title_and_abstract.search.exact:{search}")
        for number in numbers:
            if len(works) >= limit:
                break
            try:
                payload = self._get(
                    "/works",
                    {
                        "filter": ",".join(filters),
                        # A long list is cut off at the page budget, so start with the best-cited.
                        "sort": "cited_by_count:desc",
                        "select": WORK_FIELDS,
                        "per-page": per_page,
                        "page": number,
                    },
                    consume_request, reuse=reuse,
                )
            except (httpx.HTTPError, ProviderRateLimited) as exc:
                if not works:
                    raise
                return works, known_total, pages, type(exc).__name__  # keep the pages that did arrive
            pages += 1
            # After a new page, a saved one could repeat papers or miss some, because the order changes.
            reuse = self.answer_was_saved
            results = payload.get("results") or []
            known_total = (payload.get("meta") or {}).get("count", known_total)
            works.extend(parse_work(item) for item in results)
            if len(results) < per_page or (known_total is not None and number * per_page >= known_total):
                break
        return works, known_total, pages, None

    def more_citing(
        self, work: Work, min_year: int, max_year: int, numbers: range, search: str | None, consume_request,
    ) -> tuple[list[Work], dict]:
        """Further pages of the citing papers, or with `search` the pages of those that contain the keywords.

        Whatever goes wrong is in the report, because the papers found so far stay useful.
        """
        reason = None
        works, known_total, pages = [], None, 0
        try:
            works, known_total, pages, failure = self._citing_pages(
                work, min_year, max_year, numbers, 10_000, 100, search, True if search else self.answer_was_saved,
                self._paced(consume_request) if search else consume_request)
            reason = "later_page_failed" if failure else None
        except ProviderBudgetExceeded:
            reason = "run_request_budget"
        except ProviderRateLimited as exc:
            reason = "provider_daily_budget" if exc.daily_budget_exhausted else "provider_rate_limited"
        except httpx.HTTPStatusError as exc:
            reason = "filter_refused" if search and exc.response.status_code in {400, 414} else type(exc).__name__
        except (httpx.HTTPError, ValueError) as exc:
            reason = type(exc).__name__
        complete = reason is None and known_total is not None and (numbers.start - 1 + pages) * 100 >= known_total
        return works, {"known_total": known_total, "pages": pages, "complete": complete, "reason": reason}

    def _forward_semantic_scholar(
        self,
        work: Work,
        min_year: int,
        max_year: int,
        max_pages: int,
        candidate_limit: int,
        consume_request,
    ) -> tuple[list[Work], dict]:
        """The citing papers within the years, best cited first, as the backup for OpenAlex."""
        listed, report = self.semantic_scholar_citing(work, max_pages, consume_request)
        works = [item for item in listed if item.year is not None and min_year <= item.year <= max_year]
        works.sort(key=lambda item: (-(item.citation_count or 0), -item.year, item.canonical_id))
        if listed:
            report.update({
                "retrieved": min(len(works), candidate_limit),
                "excluded_by_year_at_provider": len(listed) - len(works),
                "capped": report["capped"] or len(works) > candidate_limit,
            })
            if report["capped"] and not report["reason"]:
                report["reason"] = "candidate_budget"
        return works[:candidate_limit], report

    def arxiv_papers(self, arxiv_ids: list[str], consume_request) -> dict[str, dict]:
        """What arXiv says about up to 100 papers, by lowercase ID."""
        from .arxiv import resolve_arxiv_many

        return resolve_arxiv_many([item.lower() for item in arxiv_ids], consume_request, cache=self.cache)

    def semantic_scholar_papers(self, identifiers: list[str], consume_request) -> dict[str, dict]:
        """What Semantic Scholar says about up to 500 papers, by the ID asked for ("ARXIV:..." or "DOI:...")."""
        response = self._request(
            f"{SEMANTIC_SCHOLAR}/graph/v1/paper/batch", {"fields": "title,abstract,venue,externalIds"},
            consume_request, body={"ids": identifiers[:SEMANTIC_SCHOLAR_BATCH]},
        )
        answers = response.json()
        if not isinstance(answers, list) or len(answers) != len(identifiers[:SEMANTIC_SCHOLAR_BATCH]):
            raise ValueError("Semantic Scholar gave an answer of another length than the question")
        return {identifier: answer for identifier, answer in zip(identifiers, answers) if answer}

    def semantic_scholar_citing(self, work: Work, max_pages: int, consume_request) -> tuple[list[Work], dict]:
        """All citing papers that Semantic Scholar lists, newest first, whatever their year."""
        if work.arxiv_id:
            identifier = f"ARXIV:{work.arxiv_id}"
        elif work.doi:
            identifier = f"DOI:{work.doi}"
        else:
            return [], {
                "provider": "semantic_scholar", "retrieved": 0,
                "unsupported": True, "reason": "missing_external_identifier",
            }
        works: list[Work] = []
        pages, offset, problem = 0, 0, {}
        while offset is not None and pages < max_pages and offset + SEMANTIC_SCHOLAR_PAGE < 10_000:
            try:
                payload = self._get(
                    f"{SEMANTIC_SCHOLAR}/graph/v1/paper/{quote(identifier, safe=':')}/citations",
                    {
                        "fields": (
                            "citingPaper.paperId,citingPaper.externalIds,citingPaper.title,"
                            "citingPaper.authors,citingPaper.year,citingPaper.venue,"
                            "citingPaper.abstract,citingPaper.url,citingPaper.citationCount"
                        ),
                        "limit": SEMANTIC_SCHOLAR_PAGE, "offset": offset,
                    },
                    consume_request,
                )
            except ProviderBudgetExceeded:
                if not works:
                    raise
                problem = {"reason": "run_request_budget"}
                break
            except ProviderRateLimited as exc:
                problem = {"reason": "provider_daily_budget" if exc.daily_budget_exhausted else "provider_rate_limited",
                           "retry_after_seconds": exc.retry_after_seconds}
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:  # it does not have this paper, which is an answer
                    return [], {"provider": "semantic_scholar", "retrieved": 0, "unsupported": True,
                                "reason": "unknown_to_semantic_scholar"}
                problem = {"reason": type(exc).__name__}
                break
            except (httpx.HTTPError, ValueError) as exc:
                problem = {"reason": type(exc).__name__}
                break
            pages += 1
            works += [parse_semantic_scholar_work(entry["citingPaper"]) for entry in payload.get("data") or []
                      if (entry.get("citingPaper") or {}).get("paperId")]
            offset = payload.get("next")
        report = {"provider": "semantic_scholar", "retrieved": len(works), "known_total": None, "pages": pages,
                  "next_offset": offset, "capped": offset is not None, "reason": None}
        if problem:
            report.update(problem, failed=not works, capped=bool(works))
            if works:
                report["reason"] = "later_page_failed"
        elif offset is not None:
            report["reason"] = "candidate_budget"
        return works, report
