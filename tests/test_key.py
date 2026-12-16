import json

import httpx
import pytest
from pydantic import SecretStr

import citation_grapher.core.key as key_module
import citation_grapher.core.runner as runner_module
from citation_grapher.cli import main
from citation_grapher.core.config import Settings
from citation_grapher.providers import OpenAlexClient
from fakes import World


KEY = "sk-very-secret-123"
RUN = ["run", "--json", "--seeds", "W1", "--keywords", "unlearning", "--from", "2020", "--to", "2026"]


@pytest.fixture(autouse=True)
def openalex(monkeypatch, tmp_path):
    """Accepts only KEY, or no key at all."""
    state = {"online": True, "seen": []}

    def handler(request):
        if not state["online"]:
            raise httpx.ConnectError("offline")
        sent = request.headers.get("Authorization")
        state["seen"].append(sent)
        assert KEY not in str(request.url)
        if sent not in {None, f"Bearer {KEY}"}:
            return httpx.Response(401, json={"error": "Invalid or missing API key"})
        limit = "1" if sent else "0.1"
        return httpx.Response(200, json={}, headers={"X-RateLimit-Limit-USD": limit, "X-RateLimit-Remaining-USD": "0.05"})

    original = key_module.check
    monkeypatch.setattr(key_module, "check", lambda settings: original(settings, httpx.MockTransport(handler)))
    monkeypatch.setattr(runner_module, "OpenAlexClient", World)
    monkeypatch.chdir(tmp_path)
    return state


def call(capsys, *argv):
    code = main([*argv])
    captured = capsys.readouterr()
    assert KEY not in captured.out + captured.err
    return code, json.loads(captured.out)


def saved_text():
    return key_module.config_path().read_text()


@pytest.mark.parametrize("content,options", [
    (KEY, []), (f"# my key\n{KEY}\n", []), (f'OTHER=1\nexport OPENALEX_API_KEY="{KEY}"\n', []),
    (f"OPENALEX_OLD=x\nOPENALEX_NEW={KEY}\n", ["--name", "OPENALEX_NEW"]), (f"MY_TOKEN={KEY}\n", ["--name", "MY_TOKEN"]),
])
def test_key_file_is_read_and_only_its_place_is_saved(capsys, tmp_path, content, options):
    (tmp_path / "secrets.env").write_text(content)
    code, status = call(capsys, "key", "--json", "--from", "secrets.env", *options)
    assert (code, status["key"], status["daily_allowance_usd"]) == (0, "in use", 1.0)
    assert str(tmp_path / "secrets.env") in status["kept_in"]
    assert KEY not in saved_text()


def test_environment_variable(capsys, monkeypatch):
    monkeypatch.setenv("MY_OPENALEX", KEY)
    assert call(capsys, "key", "--json", "--from", "MY_OPENALEX")[1]["kept_in"] == "environment variable MY_OPENALEX"
    assert KEY not in saved_text()
    monkeypatch.delenv("MY_OPENALEX")
    code, error = call(capsys, *RUN)
    assert code == 2 and "MY_OPENALEX is not set" in error["error"]


def test_the_question_is_asked_once(capsys):
    assert call(capsys, "key", "--json")[1]["key"] == "not asked"
    status = call(capsys, "key", "--json", "--none")[1]
    assert (status["key"], status["daily_allowance_usd"]) == ("none", 0.1)
    assert call(capsys, "key", "--json")[1]["key"] == "none"
    assert call(capsys, "key", "--json", "--forget")[1]["key"] == "not asked"


@pytest.mark.parametrize("content,message", [
    ("wrong-key", "rejected"), ("", "No OpenAlex key"), ("A=1\nB=2\n", "No OpenAlex key"),
    ("OPENALEX_A=1\nOPENALEX_B=2\n", "several OpenAlex entries"), ("two words here", "No OpenAlex key"),
    ("käse", "does not look like an API key"),
])
def test_unusable_key_is_refused_and_not_saved(capsys, tmp_path, content, message):
    (tmp_path / "k").write_text(content, encoding="utf-8")
    code, error = call(capsys, "key", "--json", "--from", "k")
    assert code == 2 and message in error["error"]
    assert call(capsys, "key", "--json")[1]["key"] == "not asked"


def test_a_pasted_key_is_not_repeated_or_saved(capsys):
    code, error = call(capsys, "key", "--json", "--from", KEY)  # call() checks that the output hides it
    assert code == 2 and "not the key itself" in error["error"]
    assert not key_module.config_path().exists()


def test_run_uses_the_key_and_never_stores_it(capsys, monkeypatch, tmp_path):
    used = []

    class Recording(World):
        def __init__(self, *args, api_key=None, **kwargs):
            super().__init__()
            used.append(api_key)

    monkeypatch.setattr(runner_module, "OpenAlexClient", Recording)
    (tmp_path / "k").write_text(KEY)
    call(capsys, "key", "--json", "--from", "k")
    assert call(capsys, *RUN)[0] == 0
    assert used[0].get_secret_value() == KEY and KEY not in repr(used[0])
    for path in (tmp_path / "citation-grapher-out").rglob("*"):
        assert path.is_dir() or KEY.encode() not in path.read_bytes(), path


def test_rejected_key_stops_a_run_before_it_starts_but_an_outage_does_not(capsys, monkeypatch, tmp_path, openalex):
    monkeypatch.setenv(key_module.ENV_NAME, "expired")
    code, error = call(capsys, *RUN)
    assert code == 2 and error["openalex_key_problem"] is True and "rejected" in error["error"]
    assert not (tmp_path / "citation-grapher-out").exists()
    openalex["online"] = False
    assert call(capsys, *RUN)[0] == 0


def test_questions_about_a_saved_graph_do_not_contact_openalex(capsys, openalex):
    call(capsys, *RUN)
    openalex["seen"].clear()
    assert call(capsys, "papers", "--json")[0] == 0
    assert openalex["seen"] == []


def test_key_goes_to_openalex_only():
    seen = {}

    def handler(request):
        seen[request.url.host] = request.headers.get("Authorization")
        assert KEY not in str(request.url)
        return httpx.Response(200, json={"results": []})

    client = OpenAlexClient("https://api.test", transport=httpx.MockTransport(handler), api_key=SecretStr(KEY))
    client._get("/works", {}, lambda: None)
    client._get("https://api.semanticscholar.org/graph/v1/paper/x", {}, lambda: None)
    client.close()
    assert seen == {"api.test": f"Bearer {KEY}", "api.semanticscholar.org": None}


def test_settings_do_not_print_the_key(monkeypatch):
    monkeypatch.setenv(key_module.ENV_NAME, KEY)
    assert KEY not in repr(Settings())
