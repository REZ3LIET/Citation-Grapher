"""Saved answers of OpenAlex and the arXiv API, so that a repeated search is fast and uses no allowance.

Both allow storing their metadata. Semantic Scholar's terms do not say so, so its answers are never saved here.
The file is only a convenience: any problem with it turns it off, and the search goes on.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import zlib
from collections.abc import Callable
from pathlib import Path


def cache_path() -> Path:
    root = os.environ.get("XDG_CACHE_HOME")
    return (Path(root) if root else Path.home() / ".cache") / "citation-grapher" / "answers.db"


class AnswerCache:
    """`since` ignores anything saved before that moment; it is how a search asks for fresh answers."""

    def __init__(self, hours: float, max_mb: float, *, since: float = 0.0, path: Path | None = None,
                 on_reuse: Callable[[float], None] | None = None, clock: Callable[[], float] = time.time):
        self.clock = clock
        self.on_reuse = on_reuse or (lambda _saved_at: None)
        self.max_bytes = int(max_mb * 1_000_000)
        self.seconds = hours * 3600
        self.since = since
        self.path = path or cache_path()
        self.connection: sqlite3.Connection | None = None
        if hours > 0 and max_mb > 0:
            self._open()

    def _open(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                self._connect()
            except sqlite3.OperationalError:
                raise  # locked or not writable: leave the file alone
            except sqlite3.DatabaseError:  # damaged, and it holds nothing that cannot be asked again
                self.close()
                self.path.unlink()
                self._connect()
        except (OSError, sqlite3.Error):
            self.close()

    def _connect(self) -> None:
        self.connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=OFF")
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY KEY, saved_at REAL NOT NULL, body BLOB NOT NULL)")
        self.connection.execute("DELETE FROM answers WHERE saved_at < ?", (self.clock() - self.seconds,))

    @staticmethod
    def key(url: str, params: dict | None) -> str:
        """Only the address and the question. Headers, which carry an API key, never get here."""
        return hashlib.sha256(json.dumps([url, params or {}], sort_keys=True).encode()).hexdigest()

    def get(self, url: str, params: dict | None) -> str | None:
        if self.connection is None:
            return None
        try:
            row = self.connection.execute(
                "SELECT saved_at, body FROM answers WHERE key = ? AND saved_at >= ?",
                (self.key(url, params), max(self.since, self.clock() - self.seconds))).fetchone()
            if row is None:
                return None
            text = zlib.decompress(row[1]).decode()
        except (sqlite3.Error, zlib.error, UnicodeDecodeError):
            self.close()
            return None
        self.on_reuse(row[0])
        return text

    def put(self, url: str, params: dict | None, text: str) -> None:
        if self.connection is None:
            return
        try:
            self.connection.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?)",
                                    (self.key(url, params), self.clock(), zlib.compress(text.encode(), 6)))
            size = self._size()
            while size > self.max_bytes:
                self.connection.execute(
                    "DELETE FROM answers WHERE key IN (SELECT key FROM answers ORDER BY saved_at, key LIMIT 20)")
                size = self._size()
        except sqlite3.Error:
            self.close()

    def _size(self) -> int:
        return self.connection.execute("SELECT COALESCE(SUM(LENGTH(body)), 0) FROM answers").fetchone()[0]

    def describe(self) -> dict:
        result = {"file": str(self.path), "hours": self.seconds / 3600, "answers": 0, "megabytes": 0.0,
                  "usable": self.connection is not None}
        if self.connection is not None:
            result["answers"] = self.connection.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
            result["megabytes"] = round(self._size() / 1_000_000, 1)
        return result

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None


def clear(path: Path | None = None) -> None:
    """Remove every saved answer. Files that another search has open disappear when it ends."""
    path = path or cache_path()
    for name in (path.name, f"{path.name}-wal", f"{path.name}-shm"):
        path.with_name(name).unlink(missing_ok=True)
