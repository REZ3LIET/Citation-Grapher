from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import quote

import httpx


DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?(10\.\d{4,9}/[-._;()/:A-Z0-9]+)$", re.I)
ARXIV_RE = re.compile(r"(?:https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?([a-z-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?$", re.I)
OPENALEX_RE = re.compile(r"(?:https?://openalex\.org/)?(W\d+)$", re.I)
ACL_RE = re.compile(r"https?://(?:www\.)?aclanthology\.org/([^/?#]+)/?", re.I)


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
        raw=payload,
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
        },
        resolution_method="citation_edge:semantic_scholar",
    )


class OpenAlexClient:
    def __init__(
        self, base_url: str, timeout: float = 20.0, transport=None, *,
        max_retries: int = 3, retry_base_seconds: float = 0.5,
        retry_max_seconds: float = 8.0, sleeper=time.sleep, api_key=None,
    ):
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.sleeper = sleeper
        self.api_key = api_key  # a pydantic SecretStr, so it cannot be printed by accident
        self.client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "Citation-Grapher/0.2 (keyless literature discovery)"},
        )

    def close(self) -> None:
        self.client.close()

    def _request(self, path: str, params: dict | None, consume_request) -> httpx.Response:
        # Relative paths are OpenAlex. Absolute URLs are other sites, which must not see the key.
        headers = (
            {"Authorization": f"Bearer {self.api_key.get_secret_value()}"}
            if self.api_key and path.startswith("/") else None
        )
        for attempt in range(self.max_retries + 1):
            consume_request()
            response = self.client.get(path, params=params, headers=headers)
            if response.status_code not in {429, 500, 502, 503, 504}:
                response.raise_for_status()
                return response
            retry_after = response.headers.get("Retry-After", "")
            try:
                delay = float(retry_after)
            except ValueError:
                delay = self.retry_base_seconds * (2 ** attempt)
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

    def _get(self, path: str, params: dict | None, consume_request) -> dict:
        return self._request(path, params, consume_request).json()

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
                return self._resolve_acl(cleaned, acl_match.group(1), consume_request)
            # An arbitrary URL path is not paper metadata. Searching it and
            # accepting the first result can silently substitute another paper.
            return None
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise

    def _resolve_acl(self, url: str, anthology_id: str, consume_request) -> Work | None:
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
        try:
            payload = self._get("/works", {"search": title, "per-page": 5}, consume_request)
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
        for start in range(0, len(ids), 50):
            batch = [item for item in ids[start : start + 50] if item]
            if not batch:
                continue
            payload = self._get(
                "/works",
                {"filter": f"openalex_id:{'|'.join(batch)}", "per-page": 100},
                consume_request,
            )
            works.extend(parse_work(item) for item in payload.get("results") or [])
        return works

    def search_titles(self, title: str, limit: int, consume_request) -> list[Work]:
        # Commas, pipes and colons are filter syntax, and quotes or wildcards change the search.
        words = " ".join(re.sub(r"[,|:!\"&()*?~+]", " ", title).split())
        payload = self._get("/works", {"filter": f"title.search:{words}", "per-page": limit}, consume_request)
        return [parse_work(item, "title_search:openalex") for item in payload.get("results") or []]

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
        doi_values = list(by_doi)
        for start in range(0, len(doi_values), 50):
            try:
                batch = doi_values[start : start + 50]
                payload = self._get(
                    "/works", {"filter": f"doi:{'|'.join(batch)}", "per-page": 100},
                    consume_request,
                )
                for item in payload.get("results") or []:
                    resolved = parse_work(item, "bibliography_identifier")
                    if not resolved.doi or resolved.doi not in by_doi:
                        continue
                    if resolved.canonical_id in seen or resolved.canonical_id == work.canonical_id:
                        continue
                    seen.add(resolved.canonical_id)
                    reference = by_doi[resolved.doi]
                    resolved_positions.add(reference["position"])
                    resolved.raw.setdefault("bibliography_evidence", {
                        "source_arxiv_id": work.arxiv_id,
                        "reference_position": reference["position"],
                        "raw_reference": reference.get("raw"),
                    })
                    works.append(resolved)
            except (httpx.HTTPError, ProviderBudgetExceeded, ProviderRateLimited):
                lookup_failures += len(doi_values[start : start + 50])

        for reference in limited:
            if reference["position"] in resolved_positions:
                continue
            resolved = None
            try:
                # An arXiv identifier is authoritative even when OpenAlex has
                # not indexed the work or maps the DOI incorrectly.
                if reference.get("arxiv_id"):
                    from .arxiv import resolve_arxiv

                    metadata = resolve_arxiv(reference["arxiv_id"], consume_request)
                    if metadata and metadata.get("year") is not None:
                        arxiv_id = metadata["arxiv_id"]
                        doi = f"10.48550/arxiv.{arxiv_id.lower()}"
                        resolved = Work(
                            canonical_id=f"doi:{doi}", openalex_id=None, doi=doi,
                            arxiv_id=arxiv_id, title=metadata["title"],
                            authors=metadata["authors"], year=metadata["year"],
                            venue="arXiv", abstract=metadata["abstract"], url=metadata["url"],
                            citation_count=None, raw={"provider": "arxiv"},
                            resolution_method="bibliography_identifier:arxiv_api",
                        )
                elif reference.get("url") and ACL_RE.fullmatch(reference["url"]):
                    resolved = self.resolve(reference["url"], consume_request)
                elif reference.get("title"):
                    search = self._get(
                        "/works", {"search.exact": reference["title"], "per-page": 5}, consume_request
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
            work, min_year, max_year, candidate_limit, consume_request,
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
        # Without an API key OpenAlex serves numbered pages (up to 10,000 results) and refuses
        # `cursor` after the first page.
        works: list[Work] = []
        pages = 0
        known_total = None
        more = True
        failure = None
        per_page = min(100, candidate_limit)
        while more and pages < max_pages and len(works) < candidate_limit:
            try:
                payload = self._get(
                    "/works",
                    {
                        "filter": f"cites:{'|'.join(work.openalex_ids)},from_publication_date:{min_year}-01-01,to_publication_date:{max_year}-12-31",
                        # A long list is cut off at the page budget, so start with the best-cited.
                        "sort": "cited_by_count:desc",
                        "per-page": per_page,
                        "page": pages + 1,
                    },
                    consume_request,
                )
            except (httpx.HTTPError, ProviderRateLimited) as exc:
                if not works:
                    raise
                failure = type(exc).__name__  # keep the pages that did arrive
                break
            pages += 1
            results = payload.get("results") or []
            known_total = (payload.get("meta") or {}).get("count", known_total)
            works.extend(parse_work(item) for item in results)
            more = len(results) == per_page and (known_total is None or pages * per_page < known_total)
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

    def _forward_semantic_scholar(
        self,
        work: Work,
        min_year: int,
        max_year: int,
        candidate_limit: int,
        consume_request,
    ) -> tuple[list[Work], dict]:
        if work.arxiv_id:
            identifier = f"ARXIV:{work.arxiv_id}"
        elif work.doi:
            identifier = f"DOI:{work.doi}"
        else:
            return [], {
                "provider": "semantic_scholar", "retrieved": 0,
                "unsupported": True, "reason": "missing_external_identifier",
            }
        try:
            payload = self._get(
                f"https://api.semanticscholar.org/graph/v1/paper/{quote(identifier, safe=':')}/citations",
                {
                    "fields": (
                        "citingPaper.paperId,citingPaper.externalIds,citingPaper.title,"
                        "citingPaper.authors,citingPaper.year,citingPaper.venue,"
                        "citingPaper.abstract,citingPaper.url,citingPaper.citationCount"
                    ),
                    "limit": min(100, candidate_limit),
                },
                consume_request,
            )
        except ProviderBudgetExceeded:
            raise
        except ProviderRateLimited as exc:
            return [], {
                "provider": "semantic_scholar", "retrieved": 0, "failed": True,
                "reason": "provider_daily_budget" if exc.daily_budget_exhausted else "provider_rate_limited",
                "retry_after_seconds": exc.retry_after_seconds,
            }
        except httpx.HTTPError as exc:
            return [], {
                "provider": "semantic_scholar", "retrieved": 0, "failed": True,
                "reason": type(exc).__name__,
            }
        works = []
        excluded_by_year = 0
        for entry in payload.get("data") or []:
            paper = entry.get("citingPaper") or {}
            if not paper.get("paperId"):
                continue
            parsed = parse_semantic_scholar_work(paper)
            if parsed.year is None or not min_year <= parsed.year <= max_year:
                excluded_by_year += 1
                continue
            works.append(parsed)
        next_offset = payload.get("next")
        capped = next_offset is not None or len(works) >= candidate_limit
        return works[:candidate_limit], {
            "provider": "semantic_scholar", "retrieved": min(len(works), candidate_limit),
            "known_total": None, "pages": 1, "next_offset": next_offset,
            "excluded_by_year_at_provider": excluded_by_year,
            "capped": capped, "reason": "candidate_budget" if capped else None,
        }

