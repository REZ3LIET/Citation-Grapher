"""Whether a record is a preprint or a published paper, and where it was published."""

from __future__ import annotations

import re


# Preprint servers by DOI. bioRxiv and medRxiv share 10.1101 with journals, whose DOIs continue with a name.
PREPRINT_DOI = re.compile(
    r"10\.(?:48550|2139/ssrn|21203/rs|20944/preprints|36227|31234|31219|26434|22541|35542|1101/\d|64898)", re.I)
PREPRINT_VENUE = re.compile(r"arxiv|biorxiv|medrxiv|chemrxiv|techrxiv|psyarxiv|ssrn|social science research network|"
                            r"research square|preprint|authorea|openreview|^corr$", re.I)
REPOSITORY = re.compile(r"repositor|research archive|electronic library|digital library|zenodo|figshare|^hal\b", re.I)
# Publishers that register only published work, so their DOI is enough when a record names no venue.
PUBLISHED_DOI = re.compile(r"10\.(?:52202|18653|1109|1145|5753|1609|24963|1162|21437)/", re.I)
PUBLISHED_SITE = re.compile(r"https?://(?:proceedings\.mlr\.press|aclanthology\.org|openaccess\.thecvf\.com|"
                            r"proceedings\.neurips\.cc|papers\.nips\.cc|proceedings\.iclr\.cc)/", re.I)


def is_preprint_doi(doi: str | None) -> bool:
    return bool(doi and PREPRINT_DOI.match(doi))


def without_version(doi: str | None) -> str | None:
    """The DOI that all versions of one preprint share. Some servers register one DOI per version."""
    return re.sub(r"[./]v\d+$", "", doi.lower()) if doi and is_preprint_doi(doi) else None


def publication(doi: str | None, venue: str | None, kind: str | None = None, source: str | None = None,
                url: str | None = None) -> dict:
    """{"kind": "published" | "preprint" | "unknown", "venue"}. `kind` and `source` are OpenAlex's types, if known.

    A named venue comes first: records often keep the arXiv DOI after the paper has appeared elsewhere.
    """
    repository = source == "repository" or bool(venue and REPOSITORY.search(venue))
    if venue and not repository and not PREPRINT_VENUE.search(venue):
        return {"kind": "published", "venue": venue}
    if (doi and PUBLISHED_DOI.match(doi)) or (url and PUBLISHED_SITE.match(url)):
        return {"kind": "published", "venue": None}
    if is_preprint_doi(doi) or kind == "preprint" or (venue and PREPRINT_VENUE.search(venue)):
        return {"kind": "preprint", "venue": None}
    if doi and not repository and kind in {"article", "conference-paper", "book-chapter", "proceedings-article", "review", "book"}:
        return {"kind": "published", "venue": None}
    return {"kind": "unknown", "venue": None}
