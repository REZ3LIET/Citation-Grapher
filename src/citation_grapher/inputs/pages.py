"""Read which paper a web page is about, from what the page states for search engines."""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from ..providers.openalex import DOI_RE


MAX_BYTES = 3_000_000
MAX_SECONDS = 30
MAX_REDIRECTS = 5
BLOCKED_STATUS = {202, 401, 403, 429, 503}
BLOCKED_TITLE = re.compile(r"just a moment|verifying your browser|access denied|attention required|are you a robot|captcha", re.I)
BLOCKED = "{host} does not let programs read this page. Give the paper's title or DOI."


@dataclass
class Page:
    titles: list[str] = field(default_factory=list)  # the most trustworthy first
    doi: str | None = None
    authors: list[str] = field(default_factory=list)
    problem: str | None = None


class _Head(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, list[str]] = {}
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        values = {key: value for key, value in attrs if value}
        if tag == "meta" and values.get("content"):
            name = (values.get("name") or values.get("property") or "").lower()
            self.meta.setdefault(name, []).append(" ".join(values["content"].split()))
        self._in_title = tag == "title" and not self.title  # an inline image may have a title of its own

    def handle_endtag(self, tag):
        self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def _is_public(host: str) -> bool:
    """Links can come from other people's lists, so they must not lead into the user's own network."""
    try:
        found = {item[4][0] for item in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return True  # unknown names fail on their own, with a better message
    return all(ipaddress.ip_address(address.split("%")[0]).is_global for address in found)


def _download(client: httpx.Client, url: str, is_public) -> tuple[httpx.Response, bytes] | str:
    """The page after its redirects, or the reason why there is none."""
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or not is_public(parts.hostname):
            return "This is not a public web page"
        started = time.monotonic()
        with client.stream("GET", url) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            content = b""
            for chunk in response.iter_bytes():
                content += chunk
                if len(content) > MAX_BYTES or time.monotonic() - started > MAX_SECONDS:
                    break  # what identifies a paper stands at the beginning
            return response, content
    return "The page redirects too often"


def parse_page(text: str) -> Page:
    head = _Head()
    head.feed(text)
    first = lambda *names: next((head.meta[name][0] for name in names if name in head.meta), None)
    page = Page(authors=head.meta.get("citation_author", []) or head.meta.get("dc.creator", []))
    if doi := DOI_RE.search(first("citation_doi", "dc.identifier", "prism.doi") or ""):
        page.doi = doi.group(1)
    if stated := first("citation_title", "dc.title"):
        page.titles = [stated]
        return page
    for name in (first("og:title"), " ".join(head.title.split())):
        if name:
            # Sites add their own name: "Title | Site", "Title - Site".
            page.titles += [name, name.split(" | ")[0].strip(), re.split(r" [-–—] (?!.* [-–—] )", name)[0].strip()]
    page.titles = [name for name in dict.fromkeys(page.titles) if len(name.split()) > 1]
    return page


def read_page(url: str, timeout: float = 20.0, transport=None, is_public=_is_public) -> Page:
    host = urlsplit(url).hostname or url
    # A client of its own: these sites must never see the OpenAlex key.
    with httpx.Client(timeout=timeout, transport=transport, headers={"User-Agent": "Citation-Grapher/0.2"}) as client:
        try:
            answer = _download(client, url, is_public)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            return Page(problem=f"The page could not be read ({type(exc).__name__}). Give the paper's title or DOI.")
    if isinstance(answer, str):
        return Page(problem=f"{answer}. Give the paper's title or DOI.")
    response, content = answer
    if response.status_code in BLOCKED_STATUS:
        return Page(problem=BLOCKED.format(host=host))
    if response.status_code != 200:
        return Page(problem=f"The page gave an error ({response.status_code}). Give the paper's title or DOI.")
    if content.startswith(b"%PDF"):
        return Page(problem="This link is a PDF. Download it and give the file, or give the paper's title or DOI.")
    page = parse_page(content.decode(response.encoding or "utf-8", errors="replace"))
    if not page.doi and any(BLOCKED_TITLE.search(title) for title in page.titles):
        return Page(problem=BLOCKED.format(host=host))
    if not page.titles and not page.doi:
        page.problem = "The page does not say which paper it is about. Give the paper's title or DOI."
    return page
