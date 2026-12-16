import socket

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail loudly if a test tries to reach a real paper database."""
    def refuse(*args, **_kwargs):
        raise AssertionError(f"Tests must not use the network: {args[:2]}")
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture(autouse=True)
def no_personal_key(monkeypatch, tmp_path_factory):
    """Keep the developer's own OpenAlex key choice out of the tests."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    monkeypatch.delenv("CITATION_GRAPHER_OPENALEX_API_KEY", raising=False)
