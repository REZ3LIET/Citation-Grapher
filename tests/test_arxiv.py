import httpx

from citation_grapher.providers import arxiv
from citation_grapher.providers.arxiv import resolve_arxiv_many, search_arxiv_titles


def test_arxiv_title_search_quotes_the_title_and_parses_the_feed():
    xml = '''<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>http://arxiv.org/abs/2501.12345v2</id><title>A causal: unlearning
      paper</title><summary>An abstract.</summary><published>2025-01-20T00:00:00Z</published>
      <author><name>Ada Author</name></author></entry>
      <entry><id>http://arxiv.org/abs/cs/0101001v1</id><title>Old paper</title>
      <published>2001-01-20T00:00:00Z</published></entry>
    </feed>'''
    used = []
    def handler(request):
        assert request.url.params["search_query"] == 'ti:"A causal unlearning paper"'
        return httpx.Response(200, text=xml)
    works = search_arxiv_titles(
        'A causal: "unlearning" paper', 5, lambda: used.append(1), transport=httpx.MockTransport(handler),
    )
    assert [(work.arxiv_id, work.year) for work in works] == [("2501.12345", 2025), ("cs/0101001", 2001)]
    assert works[0].title == "A causal: unlearning paper"
    assert works[0].canonical_id == "doi:10.48550/arxiv.2501.12345"
    assert used == [1]


def test_many_ids_use_one_request_and_unknown_ones_are_missing():
    def handler(request):
        assert request.url.params["id_list"] == "2310.10683,9999.99999"
        return httpx.Response(200, text=(
            '<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2310.10683v2</id>'
            "<title>Large Language\n Model Unlearning</title><published>2023-10-14T00:00:00Z</published>"
            "<author><name>Yuanshun Yao</name></author></entry></feed>"))
    used = []
    found = resolve_arxiv_many(["2310.10683", "9999.99999"], lambda: used.append(1),
                               transport=httpx.MockTransport(handler))
    assert list(found) == ["2310.10683"] and used == [1]
    assert found["2310.10683"]["title"] == "Large Language Model Unlearning"


def test_requests_keep_the_distance_that_arxiv_asks_for(monkeypatch):
    waits = []
    monkeypatch.setattr(arxiv, "SECONDS_BETWEEN_REQUESTS", 3.0)
    monkeypatch.setattr(arxiv, "_last_request", float("-inf"))
    monkeypatch.setattr(arxiv.time, "sleep", waits.append)
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text="<feed/>"))
    for _ in range(2):
        resolve_arxiv_many(["2310.10683"], lambda: None, transport=transport)
    assert len(waits) == 1 and 2 < waits[0] <= 3
