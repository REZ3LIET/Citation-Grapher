import httpx
import pytest

from citation_grapher.providers.openalex import (
    OpenAlexClient, ProviderRateLimited, _ArxivBibliographyParser, parse_work,
)


def payload(identifier="W1", year=2024, cited=4):
    return {
        "id": f"https://openalex.org/{identifier}", "doi": "https://doi.org/10.1/example",
        "title": "A Paper", "publication_year": year, "cited_by_count": cited,
        "authorships": [{"author": {"display_name": "Ada Author"}}],
        "primary_location": {"landing_page_url": "https://example.test/paper", "source": {"display_name": "Journal"}},
        "abstract_inverted_index": {"hello": [0], "world": [1]},
        "referenced_works": ["https://openalex.org/W2"], "ids": {},
    }


def test_parse_work_normalizes_identity_and_abstract():
    work = parse_work(payload())
    assert work.canonical_id == "doi:10.1/example"
    assert work.openalex_id == "W1"
    assert work.abstract == "hello world"
    assert work.referenced_works == ["W2"]


def paged_client(total, fail_on_page=None, per_page=100):
    """OpenAlex without an API key: numbered pages work, and cursor paging is refused."""
    pages = []

    def handler(request):
        if request.url.host != "api.test":
            return httpx.Response(200, json={"offset": 0, "data": []})
        params = request.url.params
        assert "cursor" not in params, "cursor paging needs an API key"
        assert params["sort"] == "cited_by_count:desc", "a list that is cut off must keep the best-cited"
        page = int(params["page"])
        pages.append(page)
        if page == fail_on_page:
            return httpx.Response(401, json={"error": "refused"})
        first = (page - 1) * per_page
        return httpx.Response(200, json={
            "meta": {"count": total},
            "results": [payload(f"W{index}") for index in range(first, min(total, first + per_page))],
        })
    return OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), max_retries=0), pages


@pytest.mark.parametrize("total,max_pages,retrieved,requested,capped", [
    (250, 3, 250, [1, 2, 3], False), (200, 3, 200, [1, 2], False),
    (653, 3, 300, [1, 2, 3], True), (653, 9, 600, [1, 2, 3, 4, 5, 6], True), (40, 3, 40, [1], False),
])
def test_forward_collection_uses_numbered_pages_within_its_budget(total, max_pages, retrieved, requested, capped):
    client, pages = paged_client(total)
    used = []
    try:
        works, report = client.forward(parse_work(payload()), 2020, 2025, max_pages, 600, lambda: used.append(1))
    finally:
        client.close()
    assert (len(works), pages, len(used)) == (retrieved, requested, len(requested))
    assert (report["known_total"], report["capped"]) == (total, capped)


def test_forward_keeps_earlier_pages_when_a_later_page_fails():
    client, pages = paged_client(250, fail_on_page=2)
    try:
        works, report = client.forward(parse_work(payload()), 2020, 2025, 3, 600, lambda: None)
    finally:
        client.close()
    assert len(works) == 100 and pages == [1, 2]
    assert report["capped"] is True and report["reason"] == "later_page_failed"


def test_forward_falls_back_to_semantic_scholar_when_openalex_is_empty():
    def handler(request):
        if request.url.host == "api.test":
            return httpx.Response(200, json={
                "meta": {"count": 0}, "results": [],
            })
        assert request.url.host == "api.semanticscholar.org"
        assert "/paper/DOI:10.1%2Fexample/citations" in str(request.url)
        return httpx.Response(200, json={
            "offset": 0,
            "data": [{"citingPaper": {
                "paperId": "s2-citing", "externalIds": {"ArXiv": "2605.12345"},
                "title": "A verified citing paper", "authors": [{"name": "Ada Author"}],
                "year": 2026, "venue": "arXiv", "abstract": "Citation evidence",
                "url": "https://www.semanticscholar.org/paper/s2-citing", "citationCount": 0,
            }}],
        })

    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    used = 0
    def consume():
        nonlocal used
        used += 1
    try:
        works, report = client.forward(parse_work(payload()), 2024, 2026, 1, 5, consume)
    finally:
        client.close()

    assert [work.canonical_id for work in works] == ["doi:10.48550/arxiv.2605.12345"]
    assert works[0].raw["provider"] == "semantic_scholar"
    assert report["provider"] == "semantic_scholar"
    assert report["fallback_from"] == "openalex"
    assert [attempt["provider"] for attempt in report["provider_attempts"]] == [
        "openalex", "semantic_scholar",
    ]
    assert used == 2


def test_forward_reports_keyless_semantic_scholar_throttling():
    def handler(request):
        if request.url.host == "api.test":
            return httpx.Response(200, json={
                "meta": {"count": 0}, "results": [],
            })
        return httpx.Response(429, json={"message": "Too Many Requests"})

    client = OpenAlexClient(
        "https://api.test", transport=httpx.MockTransport(handler), max_retries=0,
    )
    try:
        works, report = client.forward(parse_work(payload()), 2024, 2026, 1, 5, lambda: None)
    finally:
        client.close()

    assert works == []
    assert report["failed"] is True
    assert report["provider"] == "semantic_scholar"
    assert report["reason"] == "provider_rate_limited"


def test_provider_retries_throttled_requests_and_counts_each_attempt():
    calls = 0
    delays = []
    def handler(_request):
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(429, headers={"Retry-After": "0.25"})
        return httpx.Response(200, json=payload())
    client = OpenAlexClient(
        "https://api.test", transport=httpx.MockTransport(handler),
        max_retries=3, sleeper=delays.append,
    )
    used = 0
    def consume():
        nonlocal used
        used += 1
    try:
        work = client.resolve("W1", consume)
    finally:
        client.close()
    assert work is not None
    assert calls == used == 3
    assert delays == [0.25, 0.25]


def test_provider_does_not_sleep_or_retry_a_long_daily_limit():
    calls = 0
    def handler(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={
            "Retry-After": "24000", "X-RateLimit-Remaining": "0",
        })
    client = OpenAlexClient(
        "https://api.test", transport=httpx.MockTransport(handler), sleeper=lambda _: None,
    )
    with pytest.raises(ProviderRateLimited) as caught:
        client.resolve("W1", lambda: None)
    client.close()
    assert calls == 1
    assert caught.value.daily_budget_exhausted is True
    assert caught.value.retry_after_seconds == 24000


def test_title_search_removes_filter_syntax_from_the_title():
    def handler(request):
        assert request.url.params["filter"] == "title.search:Unlearning a survey methods and limits"
        return httpx.Response(200, json={"results": [payload("WSEARCH", 2025, 7)]})
    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    try:
        works = client.search_titles("Unlearning: a survey, (methods | and limits)", 10, lambda: None)
    finally:
        client.close()
    assert [work.openalex_id for work in works] == ["WSEARCH"]


def test_exact_arxiv_url_resolves_through_canonical_doi():
    def handler(request):
        assert str(request.url).endswith("10.48550%2FarXiv.2604.15847")
        result = payload("W2604", 2026, 0)
        result.update({
            "doi": "https://doi.org/10.48550/arxiv.2604.15847",
            "title": "CiPO: Counterfactual Unlearning for Large Reasoning Models through Iterative Preference Optimization",
            "authorships": [
                {"author": {"display_name": "Junyi Li"}},
                {"author": {"display_name": "Yongqiang Chen"}},
                {"author": {"display_name": "Ningning Ding"}},
            ],
            "referenced_works": [],
        })
        return httpx.Response(200, json=result)

    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    used = 0
    def consume():
        nonlocal used
        used += 1
    try:
        work = client.resolve("https://arxiv.org/abs/2604.15847", consume)
    finally:
        client.close()

    assert work is not None
    assert work.canonical_id == "doi:10.48550/arxiv.2604.15847"
    assert work.resolution_method == "provider_identifier:arxiv_doi"
    assert used == 1


def test_acl_url_uses_conservative_title_author_match_not_first_search_result():
    title = "SHA256 at SemEval-2025 Task 4: Selective Amnesia – Constrained Unlearning for Large Language Models via Knowledge Isolation"
    acl_html = (
        f'<meta content="{title}" name="citation_title">'
        '<meta content="Saransh Agrawal" name="citation_author">'
        '<meta content="Kuan-Hao Huang" name="citation_author">'
        '<meta content="2025/7" name="citation_publication_date">'
    )
    wrong = payload("WRONG", 2020, 100)
    right = payload("W2504", 2025, 0)
    right.update({
        "doi": "https://doi.org/10.48550/arxiv.2504.12996",
        "title": title.replace("–", "--"),
        "authorships": [
            {"author": {"display_name": "Saransh Agrawal"}},
            {"author": {"display_name": "Kuan-Hao Huang"}},
        ],
        "referenced_works": [],
    })

    def handler(request):
        if request.url.host == "aclanthology.org":
            return httpx.Response(200, text=acl_html)
        assert request.url.path == "/works"
        return httpx.Response(200, json={"results": [wrong, right]})

    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    used = 0
    def consume():
        nonlocal used
        used += 1
    try:
        work = client.resolve("https://aclanthology.org/2025.semeval-1.308/", consume)
    finally:
        client.close()

    assert work is not None
    assert work.canonical_id == "doi:10.48550/arxiv.2504.12996"
    assert work.openalex_id == "W2504"
    assert work.resolution_method == "conservative_title_author_match:acl_to_openalex"
    assert used == 2


def test_backward_uses_arxiv_bibliography_when_openalex_references_are_empty():
    html = '''
    <section id="bib"><ul>
      <li id="bib.bib1" class="ltx_bibitem">
        <span class="ltx_tag_bibitem">Author et al. (2024)</span>
        Author et al. 2024. <a href="https://doi.org/10.1000/first">First cited paper</a>.
      </li>
      <li id="bib.bib2" class="ltx_bibitem">
        <span class="ltx_tag_bibitem">Writer et al. (2023)</span>
        Writer et al. 2023. <a href="https://arxiv.org/abs/2301.12345">Second cited paper</a>.
      </li>
    </ul></section>
    '''

    def handler(request):
        if request.url.host == "arxiv.org":
            return httpx.Response(200, text=html)
        assert request.url.path == "/works"
        first = payload("WREF1", 2024, 2)
        first["doi"] = "https://doi.org/10.1000/first"
        first["title"] = "First cited paper"
        second = payload("WREF2", 2023, 3)
        second["doi"] = "https://doi.org/10.48550/arxiv.2301.12345"
        second["title"] = "Second cited paper"
        return httpx.Response(200, json={"results": [first, second]})

    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler))
    seed = parse_work(payload("WSEED", 2025, 0))
    seed.doi = "10.48550/arxiv.2504.12996"
    seed.canonical_id = f"doi:{seed.doi}"
    seed.arxiv_id = "2504.12996"
    seed.referenced_works = []
    used = 0
    def consume():
        nonlocal used
        used += 1
    try:
        works, report = client.backward(seed, 50, consume)
    finally:
        client.close()

    assert {work.canonical_id for work in works} == {
        "doi:10.1000/first", "doi:10.48550/arxiv.2301.12345",
    }
    assert report["bibliography_total"] == 2
    assert report["unresolved"] == 0
    assert report["source"] == "arxiv_html_bibliography"
    assert used == 2


def test_bibliography_parser_extracts_unlinked_title_and_real_first_author():
    parser = _ArxivBibliographyParser()
    parser.feed('''
      <li id="bib.bib2" class="ltx_bibitem">
        <span class="ltx_tag_bibitem">Cao and Yang (2015)</span>
        <span class="ltx_bibblock">Yinzhi Cao and Junfeng Yang. 2015.</span>
        <span class="ltx_bibblock">Towards making systems forget with machine unlearning.</span>
        <span class="ltx_bibblock">In <em>IEEE symposium on security and privacy</em>.</span>
      </li>
    ''')

    [reference] = parser.references
    assert reference["title"] == "Towards making systems forget with machine unlearning"
    assert reference["first_author"] == "Yinzhi Cao"
    assert reference["position"] == 1


def test_backward_retains_all_five_and_uses_native_arxiv_fallback(monkeypatch):
    html = '''
    <section id="bib"><ul>
      <li id="bib.bib1"><span class="ltx_tag_bibitem">Bao et al. (2025)</span>
        <span class="ltx_bibblock">Guangsheng Bao et al. 2025.</span>
        <span class="ltx_bibblock"><a href="https://aclanthology.org/2025.coling-main.524/">How likely do LLMs with CoT mimic human reasoning?</a></span></li>
      <li id="bib.bib2"><span class="ltx_tag_bibitem">Cao and Yang (2015)</span>
        <span class="ltx_bibblock">Yinzhi Cao and Junfeng Yang. 2015.</span>
        <span class="ltx_bibblock">Towards making systems forget with machine unlearning.</span></li>
      <li id="bib.bib3"><span class="ltx_tag_bibitem">Chen et al. (2024)</span>
        <span class="ltx_bibblock">Kongyang Chen et al. 2024.</span>
        <span class="ltx_bibblock"><a href="https://arxiv.org/abs/2404.16841">Machine unlearning in large language models</a>.</span></li>
      <li id="bib.bib4"><span class="ltx_tag_bibitem">DeepSeek-AI (2024)</span>
        <span class="ltx_bibblock">DeepSeek-AI. 2024.</span>
        <span class="ltx_bibblock"><a href="https://arxiv.org/abs/2412.19437">Deepseek-v3 technical report</a>.</span></li>
      <li id="bib.bib5"><span class="ltx_tag_bibitem">DeepSeek-AI (2025)</span>
        <span class="ltx_bibblock">DeepSeek-AI. 2025.</span>
        <span class="ltx_bibblock"><a href="https://arxiv.org/abs/2501.12948">Deepseek-r1: Incentivizing reasoning capability in llms via reinforcement learning</a>.</span></li>
    </ul></section>
    '''

    def cited(identifier, doi, title, year, author):
        item = payload(identifier, year, 1)
        item.update({
            "doi": f"https://doi.org/{doi}", "title": title,
            "publication_year": year,
            "authorships": [{"author": {"display_name": author}}],
        })
        return item

    def handler(request):
        if request.url.host == "arxiv.org":
            return httpx.Response(200, text=html)
        if request.url.host == "aclanthology.org":
            return httpx.Response(200, text=(
                '<meta name="citation_title" content="How likely do LLMs with CoT mimic human reasoning?">'
                '<meta name="citation_author" content="Guangsheng Bao">'
                '<meta name="citation_publication_date" content="2025">'
            ))
        if "filter" in request.url.params:
            return httpx.Response(200, json={"results": [
                cited("W3", "10.48550/arxiv.2404.16841", "Machine Unlearning in Large Language Models", 2024, "Kongyang Chen"),
                cited("W4", "10.48550/arxiv.2412.19437", "DeepSeek-V3 Technical Report", 2024, "DeepSeek-AI"),
            ]})
        if "search.exact" in request.url.params:
            return httpx.Response(200, json={"results": [
                cited("W2", "10.1109/sp.2015.35", "Towards Making Systems Forget with Machine Unlearning", 2015, "Yinzhi Cao"),
            ]})
        # ACL-to-OpenAlex enrichment may fail; the authoritative ACL record is
        # still a resolved identity and the question mark must not abort BFS.
        return httpx.Response(400, json={"error": "invalid search punctuation"})

    monkeypatch.setattr("citation_grapher.providers.arxiv.resolve_arxiv_many", lambda ids, consume, **_options: (
        consume() or {value: {
            "arxiv_id": value, "title": "DeepSeek-R1: Incentivizing Reasoning Capability in LLMs via Reinforcement Learning",
            "authors": ["DeepSeek-AI"], "year": 2025, "abstract": "Reasoning model",
            "url": f"https://arxiv.org/abs/{value}",
        } for value in ids}
    ))
    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), max_retries=0)
    seed = parse_work(payload("WSEED", 2026, 0))
    seed.canonical_id = "doi:10.48550/arxiv.2604.15847"
    seed.doi = "10.48550/arxiv.2604.15847"
    seed.arxiv_id = "2604.15847"
    seed.referenced_works = []
    used = 0
    def consume():
        nonlocal used
        used += 1
    try:
        works, report = client.backward(seed, 5, consume)
    finally:
        client.close()

    assert len(works) == 5
    assert {item.canonical_id for item in works} == {
        "acl:2025.coling-main.524", "doi:10.1109/sp.2015.35",
        "doi:10.48550/arxiv.2404.16841", "doi:10.48550/arxiv.2412.19437",
        "doi:10.48550/arxiv.2501.12948",
    }
    assert report["retrieved"] == 5
    assert report["unresolved"] == 0
    assert report["provisional"] == 0
    assert report["failed"] is False


def test_backward_lookup_failure_isolated_and_retained_as_provisional():
    html = '''
      <li id="bib.bib1"><span class="ltx_tag_bibitem">One (2024)</span>
        <span class="ltx_bibblock">Ada One. 2024.</span><span class="ltx_bibblock">Bad query?</span></li>
      <li id="bib.bib2"><span class="ltx_tag_bibitem">Two (2023)</span>
        <span class="ltx_bibblock">Bob Two. 2023.</span><span class="ltx_bibblock">Resolvable paper</span></li>
    '''
    search_calls = 0
    def handler(request):
        nonlocal search_calls
        if request.url.host == "arxiv.org":
            return httpx.Response(200, text=html)
        search_calls += 1
        if search_calls == 1:
            return httpx.Response(400, json={"error": "bad query"})
        item = payload("WOK", 2023, 0)
        item.update({
            "doi": "https://doi.org/10.1/resolved", "title": "Resolvable paper",
            "authorships": [{"author": {"display_name": "Bob Two"}}],
        })
        return httpx.Response(200, json={"results": [item]})

    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), max_retries=0)
    seed = parse_work(payload("WSEED", 2025, 0))
    seed.arxiv_id = "2501.00001"
    seed.referenced_works = []
    try:
        works, report = client.backward(seed, 2, lambda: None)
    finally:
        client.close()

    assert len(works) == 2
    provisional = next(item for item in works if item.canonical_id.startswith("bibliography:"))
    assert provisional.raw["resolution_status"] == "source_attested_unresolved"
    assert any(item.canonical_id == "doi:10.1/resolved" for item in works)
    assert report["unresolved"] == 1
    assert report["provisional"] == 1
    assert report["lookup_failures"] == 1



def test_all_versions_of_a_paper_are_looked_up_in_one_request():
    filters = []

    def handler(request):
        filters.append(request.url.params["filter"])
        return httpx.Response(200, json={"meta": {"count": 1}, "results": [payload("W9")]})

    client = OpenAlexClient("https://api.test", 5, transport=httpx.MockTransport(handler))
    work = parse_work(payload())
    work.raw = {"merged_versions": [{"openalex_id": "W7"}, {"openalex_id": None}]}
    found, report = client.forward(work, 2020, 2026, 3, 600, lambda: None)
    assert [item.openalex_id for item in found] == ["W9"] and report["known_total"] == 1
    assert len(filters) == 1 and filters[0].startswith("cites:W1|W7,")


def record(identifier, doi, arxiv=None, title="A Paper"):
    item = payload(identifier)
    item.update({"doi": f"https://doi.org/{doi}", "title": title,
                 "ids": {"arxiv": f"https://arxiv.org/abs/{arxiv}"} if arxiv else {}})
    return item


PUBLISHED = record("W1", "10.52202/079017-3346", "2310.10683", "Unlearning")  # kept under its published DOI
PREPRINT = record("W2", "10.48550/arxiv.2310.02238", "2310.02238", "Harry Potter")
JOURNAL = record("W3", "10.1038/s42256-025-00985-0", title="Rethinking")


def batch_client(*records, fail=False):
    asked = []

    def handler(request):
        if request.url.path != "/works":
            asked.append("single")
            return httpx.Response(200, json=JOURNAL)
        kind, _, values = request.url.params["filter"].partition(":")
        values = values.split("|")
        asked.append(len(values))
        if fail:
            return httpx.Response(500)
        assert "select" in request.url.params
        if kind == "openalex_id":
            found = [item for item in records if item["id"].rsplit("/", 1)[-1] in values]
        else:
            found = [item for item in records if item["doi"].removeprefix("https://doi.org/") in values
                     or "10.48550/arxiv." + item["ids"].get("arxiv", "").rsplit("/", 1)[-1] in values]
        return httpx.Response(200, json={"results": found})
    return OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), max_retries=0), asked


def test_many_ids_are_resolved_together_like_single_ones():
    client, asked = batch_client(PUBLISHED, PREPRINT, JOURNAL)
    values = ["https://arxiv.org/abs/2310.10683v2", "arXiv:2310.02238", "10.1038/S42256-025-00985-0", "W3",
              "https://doi.org/10.52202/079017-3346", "2401.99999", "https://aclanthology.org/2025.x-1.1/"]
    found = client.resolve_many(values, lambda: None)
    assert asked == [5, 1]  # DOIs (two for the first paper), then OpenAlex IDs
    assert {value: work.openalex_id for value, work in found.items()} == {
        values[0]: "W1", values[1]: "W2", values[2]: "W3", "W3": "W3", values[4]: "W1"}
    first = found[values[0]]
    assert (first.canonical_id, first.arxiv_id) == ("doi:10.52202/079017-3346", "2310.10683")
    assert first.resolution_method == "provider_identifier:arxiv_doi"
    assert first is not found[values[4]]  # a run may change one of them


def test_an_unclear_or_failed_batch_leaves_the_papers_to_single_lookups():
    twin = record("W9", "10.1/other", "2310.10683")
    client, _asked = batch_client(PUBLISHED, twin)
    assert client.resolve_many(["2310.10683"], lambda: None) == {}
    client, asked = batch_client(PUBLISHED, fail=True)
    assert client.resolve_many([f"10.1000/{number}" for number in range(250)], lambda: None) == {}
    assert asked == [100]


def test_references_known_under_their_published_doi_keep_their_openalex_data(monkeypatch):
    html = "".join(
        f'<li id="bib.bib{number}"><span class="ltx_bibblock">Ada Author. 2024.</span>'
        f'<span class="ltx_bibblock"><a href="{url}">Cited {number}</a></span></li>'
        for number, url in enumerate(("https://arxiv.org/abs/2310.10683", "https://arxiv.org/abs/2501.00001",
                                      "https://arxiv.org/abs/2501.00002", "https://arxiv.org/abs/2501.99999"), 1))
    batches = []

    def at_arxiv(ids, consume, **_options):
        consume()
        batches.append(ids)
        return {value: {"arxiv_id": value, "title": f"Only arXiv {value}", "authors": ["Ada Author"], "year": 2025,
                        "abstract": "", "url": f"https://arxiv.org/abs/{value}"} for value in ids[:2]}
    monkeypatch.setattr("citation_grapher.providers.arxiv.resolve_arxiv_many", at_arxiv)
    client, _asked = batch_client(PUBLISHED)
    openalex = client.client._transport.handler
    client.client = httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text=html) if request.url.host == "arxiv.org" else openalex(request)))
    seed = parse_work(payload("WSEED"))
    seed.arxiv_id, seed.referenced_works = "2604.15847", []
    works, report = client.backward(seed, 50, lambda: None)
    assert works[0].openalex_id == "W1" and works[0].canonical_id == "doi:10.52202/079017-3346"
    assert batches == [["2501.00001", "2501.00002", "2501.99999"]]  # one request, not three
    assert [work.arxiv_id for work in works[1:3]] == ["2501.00001", "2501.00002"]
    assert report["unresolved"] == 1 and report["provisional"] == 1 and not report["failed"]


def scholar_client(pages, fail_at=None, status=429, **options):
    """Semantic Scholar with the given pages of (number, year, citations)."""
    asked = []

    def handler(request):
        assert request.url.host == "api.semanticscholar.org" and request.url.params["limit"] == "1000"
        offset = int(request.url.params["offset"])
        asked.append(offset)
        if len(asked) == fail_at:
            return httpx.Response(status)
        page = offset // 1000
        data = [{"citingPaper": {"paperId": str(number), "title": f"Paper {number}", "externalIds": None, "authors": [],
                                 "year": year, "citationCount": cited}} for number, year, cited in pages[page]]
        more = {"next": offset + 1000} if page + 1 < len(pages) else {}
        return httpx.Response(200, json={"data": [*data, {"citingPaper": {"paperId": None}}], **more})
    return OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), **options), asked


def test_semantic_scholar_backup_reads_pages_and_keeps_the_best_cited():
    pages = [[(1, 2026, 0), (2, 2025, 5)], [(3, 2024, 50), (4, 1999, 900)], [(5, None, 7), (6, 2024, 2)]]
    seed = parse_work(payload())
    seed.openalex_id = None
    client, asked = scholar_client(pages)
    works, report = client.forward(seed, 2020, 2026, 3, 3, lambda: None)
    assert asked == [0, 1000, 2000]
    assert [work.title for work in works] == ["Paper 3", "Paper 2", "Paper 6"]
    assert report["capped"] and report["excluded_by_year_at_provider"] == 2
    client, asked = scholar_client(pages)
    works, report = client.forward(seed, 2020, 2026, 1, 600, lambda: None)
    assert asked == [0] and len(works) == 2 and report["capped"]


def test_semantic_scholar_keeps_earlier_pages_and_waits_longer_when_refused():
    waits = []
    client, asked = scholar_client([[(1, 2025, 1)], [(2, 2025, 1)]], fail_at=2, max_retries=0)
    works, report = client.semantic_scholar_citing(parse_work(payload()), 3, lambda: None)
    assert len(works) == 1 and (report["capped"], report["failed"], report["reason"]) == (True, False, "later_page_failed")
    client, asked = scholar_client([[(1, 2025, 1)]], fail_at=1, sleeper=waits.append)
    works, report = client.semantic_scholar_citing(parse_work(payload()), 3, lambda: None)
    assert len(works) == 1 and asked == [0, 0] and waits == [2.0]


def test_semantic_scholar_requests_keep_a_distance(monkeypatch):
    waits = []
    monkeypatch.setattr("citation_grapher.providers.openalex.SEMANTIC_SCHOLAR_SECONDS_BETWEEN", 1.0)
    client, _asked = scholar_client([[(1, 2025, 1)], [(2, 2025, 1)]], sleeper=waits.append)
    client.semantic_scholar_citing(parse_work(payload()), 3, lambda: None)
    assert len(waits) == 1 and 0.5 < waits[0] <= 1


def test_a_paper_that_semantic_scholar_does_not_have_is_no_failure():
    client, _asked = scholar_client([[]], fail_at=1, status=404)
    works, report = client.semantic_scholar_citing(parse_work(payload()), 3, lambda: None)
    assert works == [] and report["unsupported"] and not report.get("failed")


def test_ids_that_were_asked_for_are_not_asked_for_again():
    client, asked = batch_client(PUBLISHED)
    for _ in range(2):
        found, failed = client.lookup_many(["arxiv:2310.10683", "10.1000/unknown"], lambda: None)
        assert list(found) == ["arxiv:2310.10683"] and not failed
    assert asked == [2]
    broken, _asked = batch_client(fail=True)
    assert broken.lookup_many(["10.1000/x"], lambda: None) == ({}, True)
