"""Turn names, IDs, URLs, lists and PDFs into seed papers, without guessing."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from ..core.config import Settings
from ..discovery.versions import same_paper
from ..providers import OpenAlexClient, ProviderBudgetExceeded, ProviderRateLimited, Work
from ..providers.arxiv import arxiv_work, resolve_arxiv, search_arxiv_titles
from ..providers.cache import AnswerCache
from ..providers.openalex import ACL_RE, ARXIV_RE, DOI_RE, OPENALEX_RE, normalized_text
from .lists import LIST_SUFFIXES, Item, read_list
from .pdfs import read_pdf, title_in_text


CANDIDATES_SHOWN = 5
BATCH_FROM = 5  # single ID lookups are free at OpenAlex, so a batch only pays off in time


def is_identifier(value: str) -> bool:
    """Whether the value is a paper ID or a paper URL the providers understand."""
    compact = re.sub(r"^(doi|arxiv)\s*:\s*", r"\1:", value.strip(), flags=re.I)
    if not compact or re.search(r"\s", compact):
        return False
    if OPENALEX_RE.fullmatch(compact) or ARXIV_RE.fullmatch(compact) or ACL_RE.fullmatch(compact):
        return True
    doi = DOI_RE.search(compact)
    return bool(doi) and (doi.start() == 0 or compact.lower().startswith(("http://", "https://")))


def _seed_id(work: Work) -> str:
    if work.arxiv_id:
        return f"https://arxiv.org/abs/{work.arxiv_id}"
    if work.doi:
        return f"https://doi.org/{work.doi}"
    return work.openalex_id or work.url or work.canonical_id


def _card(work: Work, seed: str | None = None) -> dict:
    return {
        "seed": seed or _seed_id(work), "title": work.title, "authors": work.authors[:6],
        "year": work.year, "venue": work.venue, "citations": work.citation_count, "url": work.url,
    }


class InputResolver:
    def __init__(self, settings: Settings, on_progress: Callable[[str], None] | None = None, fresh: bool = False):
        self.settings = settings
        self.on_progress = on_progress or (lambda _message: None)
        self.requests = 0
        self.columns_not_used: dict[str, list[str]] = {}
        self._prefetched: dict[str, Work] = {}
        self.reused = 0
        self.cache = AnswerCache(settings.cache_hours, settings.cache_max_mb, since=time.time() if fresh else 0.0,
                                 on_reuse=self._count_reused)
        self.client = OpenAlexClient(
            settings.openalex_base_url, settings.request_timeout_seconds,
            max_retries=settings.provider_max_retries,
            retry_base_seconds=settings.provider_retry_base_seconds,
            retry_max_seconds=settings.provider_retry_max_seconds,
            api_key=settings.openalex_api_key, cache=self.cache,
        )

    def close(self) -> None:
        self.client.close()
        self.cache.close()

    def _count_reused(self, _saved_at: float) -> None:
        self.reused += 1

    def _consume(self) -> None:
        if self.requests >= self.settings.max_provider_requests_per_run:
            raise ProviderBudgetExceeded("Request limit for one `resolve` call reached")
        self.requests += 1

    # --- single lookups --------------------------------------------------------------------

    def prefetch(self, items: list[Item]) -> None:
        """Look up the first ID of each entry together. What is not found here is looked up on its own."""
        values = []
        for item in items:
            identifiers = [value for value in [*item.identifiers, item.title] if value and is_identifier(value)]
            values += identifiers[:1]
        if len(set(values)) >= BATCH_FROM:
            self._prefetched |= self.client.resolve_many(values, self._consume)

    def by_identifier(self, value: str) -> tuple[Work | None, str | None]:
        """Returns the paper, or None and the reason."""
        if value in self._prefetched:
            return self._prefetched[value], None
        problem = None
        try:
            work = self.client.resolve(value, self._consume)
            if work:
                return work, None
        except ProviderRateLimited as exc:
            problem = str(exc)
        except (httpx.HTTPError, ValueError) as exc:
            problem = f"{type(exc).__name__}: {exc}"
        if ARXIV_RE.search(value.strip()):
            try:
                found = resolve_arxiv(value, self._consume, self.settings.request_timeout_seconds,
                                      cache=self.cache)
            except Exception as exc:
                return None, problem or f"arXiv: {type(exc).__name__}: {exc}"
            if found and found["title"]:
                return arxiv_work(found), None
        return None, problem or "No paper with this ID was found"

    def by_title(self, title: str) -> dict:
        """One exact title match is accepted. Anything else is returned for the user to choose."""
        wanted = normalized_text(title)
        candidates: list[Work] = []
        problems = []
        for search in (self._openalex_titles, self._arxiv_titles):
            try:
                found = search(title)
            except ProviderBudgetExceeded:
                raise
            except Exception as exc:
                problems.append(str(exc) if isinstance(exc, ProviderRateLimited) else f"{type(exc).__name__}: {exc}")
                continue
            candidates += found
            exact = self._merge_versions([work for work in found if wanted and normalized_text(work.title) == wanted])
            if len(exact) == 1:
                return {"status": "resolved", "work": exact[0], "matched_by": "exact title"}
            if exact:
                return {"status": "ambiguous", "candidates": exact, "reason": "Several papers have this title"}
        candidates = self._merge_versions(candidates)
        if candidates:
            return {"status": "ambiguous", "candidates": candidates, "reason": "No exact title match"}
        return {"status": "unresolved", "reason": "; ".join(problems) or "No paper with a similar title was found"}

    def _openalex_titles(self, title: str) -> list[Work]:
        return self.client.search_titles(title, 10, self._consume)

    def _arxiv_titles(self, title: str) -> list[Work]:
        return search_arxiv_titles(title, 5, self._consume, self.settings.request_timeout_seconds, cache=self.cache)

    @staticmethod
    def _merge_versions(works: list[Work]) -> list[Work]:
        """Keep the most-cited version when the title and an author are the same (preprint, proceedings)."""
        kept: list[Work] = []
        for work in sorted(works, key=lambda item: -(item.citation_count or 0)):
            if not any(same_paper(other, work) for other in kept):
                kept.append(work)
        # Most-cited first only decides between versions; show candidates in the database's order.
        return sorted(kept, key=works.index)

    # --- inputs ------------------------------------------------------------------------------

    def _resolved(self, source: str, work: Work, matched_by: str, seed: str | None = None) -> dict:
        return {"status": "resolved", "source": source, "matched_by": matched_by,
                "canonical_id": work.canonical_id, "abstract": work.abstract, **_card(work, seed)}

    def _from_title(self, source: str, title: str, note: str = "") -> dict:
        result = self.by_title(title)
        if result["status"] == "resolved":
            return self._resolved(source, result["work"], result["matched_by"] + note)
        entry = {"status": result["status"], "source": source, "input": title, "reason": result["reason"]}
        if result.get("candidates"):
            entry["candidates"] = [_card(work) for work in result["candidates"][:CANDIDATES_SHOWN]]
        return entry

    def item(self, item: Item) -> dict:
        if item.problem:
            return {"status": "unresolved", "source": item.source, "input": item.label, "reason": item.problem}
        identifiers = [value for value in item.identifiers if is_identifier(value)]
        title = item.title
        if title and is_identifier(title):
            identifiers.append(title)
            title = None
        reason = None
        for value in identifiers:
            work, reason = self.by_identifier(value)
            if work:
                return self._resolved(item.source, work, "ID", seed=value.strip())
        if title and re.match(r"https?://", title, re.I):
            item.identifiers.append(title)
            title = None
        if title:
            return self._from_title(item.source, title)
        if reason is None:
            reason = "This page is not a supported paper URL (DOI, arXiv, OpenAlex, ACL Anthology). Give the paper's title or DOI."
        return {"status": "unresolved", "source": item.source, "input": item.label, "reason": reason}

    def pdf(self, path: Path, source: str) -> dict:
        clues = read_pdf(path)
        unverified = []
        for value in clues.identifiers:
            work, _reason = self.by_identifier(value)
            if work is None:
                continue
            if title_in_text(work.title, clues.text):
                return self._resolved(source, work, "ID in the PDF, confirmed by its title", seed=value)
            unverified.append(work)
        if clues.metadata_title:
            return self._from_title(source, clues.metadata_title, " from the PDF")
        if not clues.text.strip() and unverified:
            return {"status": "ambiguous", "source": source, "input": path.name,
                    "reason": f"{clues.problem}. The ID comes from the file name only.",
                    "candidates": [_card(work) for work in unverified]}
        entry = {"status": "unresolved", "source": source, "input": str(path),
                 "reason": clues.problem or "The PDF does not state its own ID. Read its first page and look up the title."}
        if clues.excerpt:
            entry["first_page_text"] = clues.excerpt
        return entry

    def value(self, value: str) -> tuple[list[dict], list[str]]:
        """Resolve one command-line value. Returns entries and files that were not read."""
        path = Path(value).expanduser()
        try:
            exists = path.exists()
        except OSError:  # e.g. a title longer than a file name may be
            exists = False
        if exists and path.is_dir():
            files = sorted(item for item in path.rglob("*") if item.is_file() and not item.name.startswith("."))
            pdfs = [item for item in files if item.suffix.lower() == ".pdf"]
            skipped = [str(item.relative_to(path)) for item in files if item.suffix.lower() != ".pdf"]
            if not pdfs:
                return [{"status": "unresolved", "source": value, "input": value, "reason": "No PDF files in this folder"}], skipped
            entries = []
            for number, item in enumerate(pdfs, 1):
                self.on_progress(f"PDF {number}/{len(pdfs)}: {item.name}")
                entries.append(self._guarded(lambda item=item: self.pdf(item, str(item.relative_to(path))), item.name))
            return entries, skipped
        if exists and path.suffix.lower() == ".pdf":
            return [self._guarded(lambda: self.pdf(path, path.name), path.name)], []
        if exists and path.suffix.lower() in LIST_SUFFIXES:
            items = read_list(path)
            if items[0].columns_not_used:
                self.columns_not_used[path.name] = items[0].columns_not_used
            self.prefetch(items)
            entries = []
            for number, item in enumerate(items, 1):
                if number == 1 or number % 10 == 0:
                    self.on_progress(f"{path.name}: {number}/{len(items)}")
                entries.append(self._guarded(lambda item=item: self.item(item), item.source))
            return entries, []
        if exists:
            return [{"status": "unresolved", "source": value, "input": value, "reason":
                     f"Unsupported file type. Supported: .pdf, {', '.join(sorted(LIST_SUFFIXES))}"}], []
        if path.suffix.lower() in {".pdf", *LIST_SUFFIXES} and not re.match(r"https?://", value, re.I):
            return [{"status": "unresolved", "source": value, "input": value, "reason": "File not found"}], []
        return [self._guarded(lambda: self.item(Item("input", title=value.strip())), value)], []

    @staticmethod
    def _guarded(work: Callable[[], dict], source: str) -> dict:
        try:
            return work()
        except (ProviderBudgetExceeded, OSError) as exc:
            return {"status": "unresolved", "source": source, "input": source, "reason": str(exc)}


def resolve_inputs(values: list[str], settings: Settings, on_progress=None, fresh: bool = False) -> dict:
    resolver = InputResolver(settings, on_progress, fresh)
    entries: list[dict] = []
    skipped: list[str] = []
    try:
        resolver.prefetch([Item("input", title=value.strip()) for value in values])
        for value in values:
            if value.strip():
                found, unread = resolver.value(value)
                entries += found
                skipped += unread
    finally:
        resolver.close()
    papers: dict[str, dict] = {}
    for entry in entries:
        if entry["status"] != "resolved":
            continue
        paper = {key: value for key, value in entry.items() if key not in {"status", "source"}}
        papers.setdefault(entry["canonical_id"], {**paper, "sources": []})["sources"].append(entry["source"])
    years = [paper["year"] for paper in papers.values() if paper["year"]]
    return {
        "papers": list(papers.values()),
        "ambiguous": [entry for entry in entries if entry["status"] == "ambiguous"],
        "unresolved": [entry for entry in entries if entry["status"] == "unresolved"],
        "files_not_read": skipped,
        "columns_not_used": resolver.columns_not_used,
        "seed_years": [min(years), max(years)] if years else None,
        "requests_used": resolver.requests, "answers_reused": resolver.reused,
    }
