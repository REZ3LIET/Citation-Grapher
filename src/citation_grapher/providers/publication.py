"""Whether a record is a preprint or a published paper, and where it was published."""

from __future__ import annotations

import re


# Preprint servers by DOI. bioRxiv and medRxiv share 10.1101 with journals, whose DOIs continue with a name.
PREPRINT_DOI = re.compile(
    r"10\.(?:48550|2139/ssrn|21203/rs|20944/preprints|36227|31234|31219|26434|22541|35542|1101/\d|64898)", re.I)
PREPRINT_VENUE = re.compile(r"arxiv|biorxiv|medrxiv|chemrxiv|techrxiv|psyarxiv|ssrn|social science research network|"
                            r"research square|preprint|authorea|openreview|^corr$", re.I)


def is_preprint_doi(doi: str | None) -> bool:
    return bool(doi and PREPRINT_DOI.match(doi))


def publication(doi: str | None, venue: str | None, kind: str | None = None, source: str | None = None) -> dict:
    """{"kind": "published" | "preprint" | "unknown", "venue"}. `kind` and `source` are OpenAlex's types, if known."""
    if is_preprint_doi(doi) or kind == "preprint" or (venue and PREPRINT_VENUE.search(venue)):
        return {"kind": "preprint", "venue": None}
    if venue and source != "repository":
        return {"kind": "published", "venue": venue}
    if doi and source != "repository" and kind in {"article", "book-chapter", "proceedings-article", "review", "book"}:
        return {"kind": "published", "venue": None}
    return {"kind": "unknown", "venue": None}
