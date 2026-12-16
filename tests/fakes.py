"""A small offline citation world shared by the CLI tests."""

import os
import time

from citation_grapher.providers import Work


FILLER = " ".join(["filler"] * 25)


def make(identifier: str, title: str, abstract: str | None, year: int = 2024) -> Work:
    return Work(
        canonical_id=f"openalex:{identifier}", openalex_id=identifier, doi=None, arxiv_id=None,
        title=title, authors=["Ada Lovelace"], year=year, venue="Venue", abstract=abstract,
        url=f"https://openalex.org/{identifier}", citation_count=1, referenced_works=[],
        raw={"referenced_works": []},
    )


def report(found):
    return found, {"retrieved": len(found), "known_total": len(found), "capped": False, "reason": None}


class World:
    """Seed W1 cites W2-W4 (relevant), W5 (off topic), W6 (no abstract). W2 cites W7 (relevant)."""

    def __init__(self, *_args, **_kwargs):
        self.delay = float(os.environ.get("FAKE_DELAY", "0"))

    def close(self):
        pass

    def resolve(self, value, consume):
        consume()
        if value.upper().startswith("W"):
            return make(value.upper(), f"Seed paper {value.upper()}", f"Graph methods. {FILLER}", 2022)
        return None

    def backward(self, work, _limit, consume):
        consume()
        print(f"lookup {work.openalex_id}", flush=True) if self.delay else None
        time.sleep(self.delay)
        relevant = f"Machine unlearning for graphs. {FILLER}"
        if work.openalex_id == "W1":
            return report([
                make("W2", "Unlearning alpha", relevant), make("W3", "Unlearning beta", relevant),
                make("W4", "Unlearning gamma", relevant), make("W5", "Protein folding", f"Proteins. {FILLER}"),
                make("W6", "Untitled draft", None),
            ])
        if work.openalex_id == "W2":
            return report([make("W7", "Unlearning delta", relevant)])
        return report([])

    def forward(self, *_args, **_kwargs):
        return report([])
