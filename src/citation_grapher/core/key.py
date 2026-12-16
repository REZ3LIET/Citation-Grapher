"""An optional OpenAlex API key.

Only the place where the user keeps the key is saved, never the key. The key itself must
not appear in output, errors, saved runs or URLs.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx
from pydantic import SecretStr

from .config import Settings


ENV_NAME = "CITATION_GRAPHER_OPENALEX_API_KEY"
CHECK_PATH = "/works/W2741809807"  # any single work; the cheapest request there is


class KeyProblem(Exception):
    """The key cannot be used. The message never contains the key."""


def config_path() -> Path:
    root = os.environ.get("XDG_CONFIG_HOME")
    return (Path(root) if root else Path.home() / ".config") / "citation-grapher" / "openalex-key.json"


def _load() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _from_file(path: Path, name: str | None) -> str:
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    except (OSError, UnicodeDecodeError) as exc:
        raise KeyProblem(f"The key file {path} cannot be read ({type(exc).__name__})") from exc
    lines = [line for line in lines if line and not line.startswith("#")]
    values = {}
    for line in lines:
        match = re.match(r"(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)$", line)
        if match:
            values[match.group(1)] = match.group(2).strip().strip("\"'")
    if name:
        if not values.get(name):
            raise KeyProblem(f"{path} has no value for {name}")
        return values[name]
    named = {key: value for key, value in values.items() if "OPENALEX" in key.upper() and value}
    if len(named) == 1:
        return next(iter(named.values()))
    if len(named) > 1:
        raise KeyProblem(f"{path} has several OpenAlex entries. Choose one with --name: {', '.join(sorted(named))}")
    if not values and len(lines) == 1 and not re.search(r"\s", lines[0]):
        return lines[0]
    raise KeyProblem(f"No OpenAlex key was found in {path}. If it has another name there, give it with --name.")


def read_key(source: dict) -> str:
    if source.get("env"):
        value = os.environ.get(source["env"], "").strip()
        if not value:
            raise KeyProblem(f"The environment variable {source['env']} is not set")
        return value
    return _from_file(Path(source["file"]), source.get("name"))


def describe_source(source: dict) -> str:
    if source.get("env"):
        return f"environment variable {source['env']}"
    return f"file {source['file']}" + (f" ({source['name']})" if source.get("name") else "")


def saved_choice() -> dict:
    """What the user decided: {"source": ...}, {"declined": True}, or {} when never asked."""
    if os.environ.get(ENV_NAME, "").strip():
        return {"source": {"env": ENV_NAME}}
    return _load()


def parse_source(value: str, name: str | None) -> dict:
    """A file path or the name of an environment variable. The value itself is never repeated back."""
    path = Path(value).expanduser()
    try:
        if path.is_file():
            return {"file": str(path.resolve()), **({"name": name} if name else {})}
    except OSError:
        pass
    if re.fullmatch(r"[A-Za-z_]\w*", value) and os.environ.get(value, "").strip():
        return {"env": value}
    raise KeyProblem("That is neither an existing file nor an environment variable that is set here. "
                     "Give the place where the key is kept, not the key itself.")


def remember(source: dict) -> None:
    _save({"source": source})


def decline() -> None:
    _save({"declined": True})


def forget() -> None:
    config_path().unlink(missing_ok=True)


def apply_key(settings: Settings) -> Settings:
    """Put the user's key into the settings, if they have one."""
    source = saved_choice().get("source")
    if source:
        settings.openalex_api_key = SecretStr(read_key(source))
    return settings


def check(settings: Settings, transport=None) -> dict:
    """Ask OpenAlex whether the key works, and how much of today's allowance is left."""
    key = settings.openalex_api_key
    headers = {"Authorization": f"Bearer {key.get_secret_value()}"} if key else {}
    try:
        with httpx.Client(base_url=settings.openalex_base_url, timeout=settings.request_timeout_seconds,
                          transport=transport) as client:
            response = client.get(CHECK_PATH, params={"select": "id"}, headers=headers)
    except (httpx.HTTPError, UnicodeEncodeError, ValueError) as exc:
        if isinstance(exc, httpx.HTTPError) and not isinstance(exc, httpx.LocalProtocolError):
            return {"reachable": False}
        # A value that cannot even be sent as a header; the original error would quote it.
        raise KeyProblem("The text found there does not look like an API key") from None
    if key and response.status_code in {401, 403}:
        raise KeyProblem("OpenAlex rejected this key")

    def dollars(name: str) -> float | None:
        try:
            return float(response.headers[name])
        except (KeyError, ValueError):
            return None

    return {"reachable": True, "daily_allowance_usd": dollars("X-RateLimit-Limit-USD"),
            "left_today_usd": dollars("X-RateLimit-Remaining-USD")}
