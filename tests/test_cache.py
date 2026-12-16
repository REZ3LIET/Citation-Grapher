"""Saved answers: reused for a day, never instead of fresh ones that were asked for, and never in the way."""

import json
import sqlite3

import httpx
import pytest
from pydantic import SecretStr

import citation_grapher.core.runner as runner_module
from citation_grapher.cli import main
from citation_grapher.providers import OpenAlexClient, ProviderRateLimited
from citation_grapher.providers.arxiv import resolve_arxiv_many
from citation_grapher.providers.cache import AnswerCache, cache_path

from test_provider import payload, record, parse_work


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def make(clock, **options):
    return AnswerCache(options.pop("hours", 24), options.pop("max_mb", 10), clock=clock, **options)


def openalex(cache, *, status=200, total=250):
    """A client that counts the pages it really asks for."""
    asked = []

    def handler(request):
        page = int(request.url.params.get("page", 0))
        asked.append(page)
        if status != 200:
            return httpx.Response(status, headers={"Retry-After": "9999"})
        if not page:
            return httpx.Response(200, json=payload())
        first = (page - 1) * 100
        return httpx.Response(200, json={"meta": {"count": total}, "results": [
            record(f"W{number}", f"10.1000/{number}") for number in range(first, min(total, first + 100))]})
    return OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), max_retries=0, cache=cache), asked


def citing(client, consume=lambda: None):
    works, _report = client.forward(parse_work(payload()), 2020, 2026, 3, 600, consume)
    return [work.canonical_id for work in works]


def test_an_answer_is_reused_for_a_day_without_a_request(clock):
    used, reused = [], []
    client, asked = openalex(make(clock))
    first = citing(client, lambda: used.append(1))
    clock.now += 23 * 3600
    client, asked_later = openalex(make(clock, on_reuse=reused.append))
    assert citing(client, lambda: used.append(1)) == first
    assert (asked, asked_later, len(used)) == ([1, 2, 3], [], 3)
    assert reused == [1_000_000.0] * 3
    clock.now += 2 * 3600
    client, asked = openalex(make(clock))
    citing(client)
    assert asked == [1, 2, 3]


def test_fresh_ignores_older_answers_and_replaces_them(clock):
    citing(openalex(make(clock))[0])
    clock.now += 60
    client, asked = openalex(make(clock, since=clock.now))
    citing(client)
    assert asked == [1, 2, 3]
    clock.now += 60  # the same run, resumed: it uses what it has asked itself
    client, asked = openalex(make(clock, since=clock.now - 60))
    citing(client)
    assert asked == []


def test_new_and_saved_pages_of_one_list_are_not_mixed(clock):
    cache = make(clock)
    citing(openalex(cache)[0])
    keys = [row[0] for row in cache.connection.execute("SELECT key FROM answers ORDER BY rowid")]
    cache.connection.execute("DELETE FROM answers WHERE key = ?", (keys[0],))
    client, asked = openalex(cache)
    citing(client)
    assert asked == [1, 2, 3]


def test_errors_and_other_sites_are_not_saved(clock):
    cache = make(clock)
    with pytest.raises(ProviderRateLimited):
        openalex(cache, status=429)[0].resolve("W1", lambda: None)

    def handler(request):
        if request.url.host == "api.test":
            return httpx.Response(200, json={"meta": {"count": 0}, "results": []})
        return httpx.Response(200, json={"data": []})
    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), cache=cache)
    client.forward(parse_work(payload()), 2020, 2026, 3, 600, lambda: None)
    assert cache.describe()["answers"] == 1  # the OpenAlex one, not the one of Semantic Scholar
    feed = '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=feed))
    resolve_arxiv_many(["2310.10683"], lambda: None, transport=transport, cache=cache)
    assert cache.describe()["answers"] == 1


def test_arxiv_answers_are_reused(clock):
    entry = "<entry><id>http://arxiv.org/abs/2310.10683v1</id><title>Unlearning</title></entry>"
    feed = f'<feed xmlns="http://www.w3.org/2005/Atom">{entry}</feed>'
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text=feed))
    cache, used = make(clock), []
    answers = [resolve_arxiv_many(["2310.10683"], lambda: used.append(1), transport=transport, cache=cache) for _ in range(2)]
    assert answers[0] == answers[1] and list(answers[0]) == ["2310.10683"] and used == [1]


def test_the_key_never_reaches_the_file(clock):
    cache = make(clock)
    client, _asked = openalex(cache)
    client.api_key = SecretStr("sk-very-secret")
    citing(client)
    cache.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    rows = cache.connection.execute("SELECT * FROM answers").fetchall()
    assert rows and b"very-secret" not in cache_path().read_bytes()
    anonymous, asked = openalex(cache)
    citing(anonymous)
    assert asked == []  # the key is no part of the question either


def test_a_damaged_file_is_replaced_and_an_unusable_place_is_ignored(clock, tmp_path):
    cache_path().parent.mkdir(parents=True)
    cache_path().write_text("this is not a database, but it is long enough to look like one. " * 50)
    cache = make(clock)
    assert cache.describe()["usable"]
    citing(openalex(cache)[0])
    assert cache.describe()["answers"] == 3
    (tmp_path / "file").write_text("")
    broken = make(clock, path=tmp_path / "file" / "answers.db")
    assert not broken.describe()["usable"]
    client, asked = openalex(broken)
    assert len(citing(client)) == 250 and asked == [1, 2, 3]


def test_a_file_that_breaks_during_a_search_does_not_stop_it(clock):
    cache = make(clock)
    cache.connection.execute("DROP TABLE answers")
    client, asked = openalex(cache)
    assert len(citing(client)) == 250 and asked == [1, 2, 3]
    assert cache.connection is None


def test_two_searches_can_use_the_file_at_once(clock):
    first, second = make(clock), make(clock)
    citing(openalex(first)[0])
    client, asked = openalex(second)
    citing(client)
    assert asked == []
    blocker = sqlite3.connect(cache_path(), isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    second.connection.execute("PRAGMA busy_timeout=1")
    second.put("https://api.test/x", None, "{}")  # cannot write now: goes on without the file
    blocker.execute("ROLLBACK")
    assert second.connection is None


def test_the_oldest_answers_go_first_when_the_file_is_full(clock):
    cache = AnswerCache(24, 0.002, clock=clock)
    for number in range(60):
        clock.now += 1
        cache.put(f"https://api.test/{number}", None, json.dumps({"number": number, "text": str(hash(str(number))) * 5}))
    assert cache._size() <= 2000
    assert cache.get("https://api.test/0", None) is None and cache.get("https://api.test/59", None) is not None


def test_zero_hours_turns_it_off(clock):
    cache = make(clock, hours=0)
    citing(openalex(cache)[0])
    assert not cache_path().exists()


def test_command_line_reports_and_clears(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    class Real(OpenAlexClient):
        asked = []

        def __init__(self, _url, timeout, **options):
            def handler(request):
                if request.url.host != "api.test":
                    return httpx.Response(200, json={"data": []})
                Real.asked.append(str(request.url))
                if request.url.path != "/works":
                    return httpx.Response(200, json=payload())
                return httpx.Response(200, json={"meta": {"count": 1}, "results": [record("W7", "10.1000/7", title="Unlearning")]})
            super().__init__("https://api.test", timeout, transport=httpx.MockTransport(handler), **options)
    monkeypatch.setattr(runner_module, "OpenAlexClient", Real)

    def run(*options):
        Real.asked = []
        main(["run", "--seeds", "W1", "--keywords", "unlearning OR hello", "--from", "2020", "--to", "2026", "--json", *options])
        return json.loads(capsys.readouterr().out)
    first, again, fresh = run(), run(), run("--fresh")
    assert (first["answers_reused"], first["oldest_answer"]) == (0, None) and first["requests_used"] > 0
    assert again["requests_used"] == 1  # Semantic Scholar, whose answers are not saved
    assert again["answers_reused"] == first["requests_used"] - 1
    assert again["papers_kept"] == first["papers_kept"] == fresh["papers_kept"] == 2
    assert (fresh["answers_reused"], fresh["requests_used"]) == (0, first["requests_used"])
    report = open(again["files"]["REPORT.md"], encoding="utf-8").read()
    assert "reused from earlier searches" in report
    assert main(["cache", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["answers"] > 0
    assert main(["cache", "--clear"]) == 0
    assert "0 saved answers" in capsys.readouterr().out
