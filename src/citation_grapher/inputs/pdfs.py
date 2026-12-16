"""Identify a PDF from its own text. The file never leaves this computer."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader


PAGES_READ = 2
MAX_IDENTIFIERS = 4
NEW_ARXIV = r"(?<![\d.])\d{4}\.\d{4,5}(?!\d)"


@dataclass
class PdfClues:
    identifiers: list[str] = field(default_factory=list)  # most trustworthy first
    own_identifiers: list[str] = field(default_factory=list)  # from the file name or the arXiv stamp, never from a citation
    metadata_title: str | None = None
    text: str = ""
    first_page: str = ""
    problem: str | None = None

    @property
    def excerpt(self) -> str:
        return " ".join(self.text.split())[:400]


def in_folder(folder: Path) -> tuple[list[Path], list[str]]:
    """The PDFs of a folder and its subfolders, and the names of the files that are not read."""
    files = sorted(item for item in folder.rglob("*") if item.is_file() and not item.name.startswith("."))
    return ([item for item in files if item.suffix.lower() == ".pdf"],
            [str(item.relative_to(folder)) for item in files if item.suffix.lower() != ".pdf"])


def squeeze(text: str) -> str:
    """Letters and digits only: PDF text loses spaces, hyphens and ligatures unpredictably."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKD", text).casefold())


def title_in_text(title: str, text: str) -> bool:
    wanted = squeeze(title)
    return len(wanted) >= 8 and wanted in squeeze(text)


def read_pdf(path: Path) -> PdfClues:
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    clues = PdfClues()
    identifiers: list[str] = []
    filename_id = re.search(NEW_ARXIV, path.stem)
    if filename_id:
        identifiers.append(f"arxiv:{filename_id.group(0)}")
        clues.own_identifiers = identifiers[:]
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            clues.identifiers, clues.problem = identifiers, "The PDF is password-protected"
            return clues
        metadata = {str(key): str(value) for key, value in (reader.metadata or {}).items()}
        pages = [page.extract_text() or "" for page in reader.pages[:PAGES_READ]]
        clues.text, clues.first_page = "\n".join(pages), pages[0] if pages else ""
    except Exception as exc:  # pypdf raises many types on damaged files
        clues.identifiers, clues.problem = identifiers, f"The PDF could not be read ({type(exc).__name__})"
        return clues
    if not clues.text.strip():
        clues.problem = "The PDF has no text layer (probably a scan)"
    # Only the stamp has the category: "arXiv:2310.10683v2 [cs.CL] 14 Feb 2024".
    clues.own_identifiers += [f"arxiv:{found}" for found in re.findall(rf"arXiv:\s*({NEW_ARXIV})(?:v\d+)?\s*\[", clues.first_page)]
    # arXiv prints the paper's own ID in the margin of page one.
    identifiers += [f"arxiv:{found}" for found in re.findall(rf"arXiv:\s*({NEW_ARXIV})", clues.text)]
    for source in (" ".join(metadata.values()), clues.text):
        identifiers += [found.rstrip(".,;)") for found in re.findall(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", source)]
    clues.identifiers = list(dict.fromkeys(identifiers))[:MAX_IDENTIFIERS]
    title = " ".join(metadata.get("/Title", "").split())
    if len(title.split()) >= 3 and title_in_text(title, clues.text):
        clues.metadata_title = title
    return clues
