"""Links to paper pages. Every page here is made up; `read_page` gets a transport instead of the network."""

import httpx
import pytest

import citation_grapher.inputs.resolver as resolver_module
from citation_grapher.core.known import paper_keys
from citation_grapher.inputs.pages import Page, _is_public, parse_page, read_page
from citation_grapher.providers import OpenAlexClient
from test_inputs import Database, offline, resolve, work  # noqa: F401 (offline is a fixture)


def read(answer, url="https://papers.test/one"):
    handler = answer if callable(answer) else lambda _request: answer
    return read_page(url, transport=httpx.MockTransport(handler), is_public=lambda host: not host.startswith("10."))


def test_proceedings_pages_state_title_doi_and_authors():
    page = parse_page('<head><title>Site</title><meta name="citation_title" content="A  Paper &amp; More">'
                      '<meta content="10.1234/abc" name=citation_doi><meta name="citation_author" content="Xie, Yuxi"></head>')
    assert (page.titles, page.doi, page.authors) == (["A Paper & More"], "10.1234/abc", ["Xie, Yuxi"])


@pytest.mark.parametrize("title,expected", [
    ("Wav2CLIP: Learning Robust Audio | IEEE Conference Publication | IEEE Xplore", "Wav2CLIP: Learning Robust Audio"),
    ("Self-Check - A Method - ACL Anthology", "Self-Check - A Method"),
])
def test_the_name_of_the_site_is_taken_off_a_page_title(title, expected):
    assert expected in parse_page(f"<title>{title}</title><svg><title>Logo of it</title></svg>").titles


@pytest.mark.parametrize("answer,reason", [
    (httpx.Response(202), "does not let programs"), (httpx.Response(403, html="<title>Just a moment...</title>"), "does not let programs"),
    (httpx.Response(200, html="<title>Verifying your browser | OpenReview</title>"), "does not let programs"),
    (httpx.Response(404), "gave an error (404)"), (httpx.Response(200, content=b"%PDF-1.7 x"), "link is a PDF"),
    (httpx.Response(200, html="<p>Hello"), "does not say which paper"),
    (httpx.Response(302, headers={"location": "http://10.0.0.1/x"}), "not a public web page"),
    (httpx.Response(302, headers={"location": "file:///etc/passwd"}), "not a public web page"),
    (httpx.Response(302, headers={"location": "/again"}), "redirects too often"),
])
def test_pages_that_give_no_paper_are_explained(answer, reason):
    page = read(answer)
    assert reason in page.problem and "title or DOI" in page.problem and not page.titles


def test_redirects_are_followed_and_long_pages_are_cut():
    def handler(request):
        if request.url.path == "/one":
            return httpx.Response(301, headers={"location": "/two/"})
        return httpx.Response(200, html='<meta name="citation_title" content="Found it">' + "x" * 4_000_000)
    assert read(handler).titles == ["Found it"]


def test_a_connection_problem_is_explained():
    def handler(_request):
        raise httpx.ConnectError("no")
    assert "could not be read" in read(handler).problem


@pytest.mark.parametrize("host", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1", "0.0.0.0", "192.168.1.1"])
def test_addresses_of_the_own_network_are_not_public(host, monkeypatch):
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: [(None, None, None, None, (host, 0))])
    assert not _is_public("innocent.example")


def page_is(monkeypatch, page):
    monkeypatch.setattr(resolver_module, "read_page", lambda *_: page)
    return resolve("https://papers.test/one")


def test_the_paper_of_a_page_is_found_by_its_doi_or_title(monkeypatch):
    title = "Large Language Model Unlearning"
    [paper] = page_is(monkeypatch, Page([title], doi="10.1/unlearning"))["papers"]
    assert paper["matched_by"] == "DOI on the page"
    [paper] = page_is(monkeypatch, Page([title], authors=["Lovelace, Ada"]))["papers"]
    assert paper["matched_by"] == "title on the page" and paper["citations"] == 694


def test_a_page_never_leads_to_another_paper(monkeypatch):
    # The DOI belongs to a paper with another title, or the title to a paper by other authors.
    result = page_is(monkeypatch, Page(["Something else entirely"], doi="10.5555/cited"))
    assert not result["papers"] and result["ambiguous"][0]["candidates"][0]["title"] == "Some Famous Cited Paper"
    result = page_is(monkeypatch, Page(["Large Language Model Unlearning"], authors=["Somebody Else"]))
    assert not result["papers"] and "other authors" in result["ambiguous"][0]["reason"]
    result = page_is(monkeypatch, Page(["A home page"]))
    assert result["unresolved"][0]["title_on_the_page"] == "A home page"
    result = page_is(monkeypatch, Page(problem="blocked.test does not let programs read this page"))
    assert "does not let programs" in result["unresolved"][0]["reason"]


@pytest.mark.parametrize("url", ["https://aclanthology.org/2026.findings-emnlp.973", "https://aclanthology.org/2026.findings-emnlp.973/",
                                 "https://aclanthology.org/2026.findings-emnlp.973.pdf"])
def test_every_form_of_an_acl_link_is_found_by_the_doi_on_the_page(url):
    def handler(request):
        if request.url.host == "aclanthology.org":
            assert request.url.path == "/2026.findings-emnlp.973/" and "authorization" not in request.headers
            return httpx.Response(200, html='<meta content="ASE" name=citation_title><meta content="A B" name=citation_author>'
                                            '<meta content="10.18653/2026.findings-emnlp.973" name=citation_doi>')
        assert request.url.path.endswith("10.18653/2026.findings-emnlp.973")
        return httpx.Response(200, json={"id": "https://openalex.org/W1", "title": "ASE", "doi": "https://doi.org/10.18653/2026.findings-emnlp.973"})
    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    assert client.resolve(url, lambda: None).resolution_method == "provider_identifier:acl_doi"


def test_acl_dois_are_recognized_with_and_without_v1():
    assert "acl:2026.findings-emnlp.973" in paper_keys("10.18653/2026.findings-emnlp.973") & paper_keys(
        "https://aclanthology.org/2026.findings-emnlp.973.pdf")
    assert "acl:2025.acl-long.1" in paper_keys("https://doi.org/10.18653/v1/2025.acl-long.1")
