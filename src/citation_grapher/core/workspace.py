"""Find and name the run folders inside `citation-grapher-out/`."""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path

from .store import DATABASE_NAME, RunStore, StoreError


LATEST_NAME = "latest"


def slugify(text: str, limit: int = 48) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    plain = re.sub(r"^https?://(www\.)?", "", plain)
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rsplit("-", 1)[0]
    return slug or "run"


class Workspace:
    def __init__(self, root: Path):
        self.root = Path(root)

    def new_run(self, label: str, name: str | None = None) -> RunStore:
        base = slugify(name, 100) if name else f"{date.today().isoformat()}-{slugify(label)}"
        self.root.mkdir(parents=True, exist_ok=True)
        for number in range(1, 1000):
            candidate = self.root / (base if number == 1 else f"{base}-{number}")
            try:
                candidate.mkdir()
            except FileExistsError:
                continue
            return RunStore(candidate, create=True)
        raise StoreError(f"Too many runs named {base}")

    def mark_latest(self, store: RunStore) -> None:
        (self.root / LATEST_NAME).write_text(store.run_id + "\n", encoding="utf-8")

    def names(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(item.parent.name for item in self.root.glob(f"*/{DATABASE_NAME}"))

    def open(self, name: str | None = None) -> RunStore:
        """Open a run by folder name or path; without a name, the run started last."""
        if name:
            if Path(name).name == name:
                path = self.root / name
            else:
                path = Path(name)
            if not (path / DATABASE_NAME).is_file():
                known = ", ".join(self.names()) or "none"
                raise StoreError(f"No run named {name!r} in {self.root.resolve()}. Known runs: {known}")
            return RunStore(path.resolve())
        pointer = self.root / LATEST_NAME
        latest = pointer.read_text(encoding="utf-8").strip() if pointer.is_file() else ""
        if not latest or not (self.root / latest / DATABASE_NAME).is_file():
            raise StoreError(f"No latest run in {self.root.resolve()}. Start one with `citation-grapher run`, name one with "
                             "--run, or name the folder of earlier runs with --out-dir.")
        return RunStore(self.root / latest)
