import httpx

from citation_grapher.providers.arxiv import search_arxiv_titles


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
