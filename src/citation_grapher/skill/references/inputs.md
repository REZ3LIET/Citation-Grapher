# Inputs for `citation-grapher resolve`

Any mix of these, in one command:

| Input | Notes |
|---|---|
| Title | In quotes. Accepted only when exactly one paper has this title; otherwise candidates are returned |
| ID | DOI, arXiv ID, or OpenAlex ID (`W2626778328`) |
| URL | doi.org, arxiv.org, openalex.org, aclanthology.org (page or PDF), a publisher URL with the DOI, or another page about one paper, such as NeurIPS, ICLR or Nature |
| `.csv`, `.tsv` | Columns: `doi`, `arxiv_id`, `openalex_id`, `paper_id`, `id`, `url`, `title`, `name`. A single column without a header also works. Names such as `Paper Title`, `Paper Link`, `Article URL` or `arXiv Link` are recognized |
| `.json` | A list of texts or objects with the same names, or `{"papers": [...]}` |
| `.txt`, `.md` | One title, ID or URL per line. Lines that start with `#` are ignored |
| `.bib` | BibTeX entries with `doi`, `eprint`, `url` or `title` |
| `.pdf` or folder | Subfolders included. Other files are listed in `files_not_read` |

In a list, IDs are tried first and the title last. Each entry becomes a paper, an ambiguous entry or an unresolved entry. Repeated papers are merged.

**Columns with other names** are ignored and listed in `columns_not_used`. `Code Link` or `Dataset URL` may point to another paper, and `Publication Title` is usually the journal. If an ignored column holds the papers, write a new CSV with a known column name, and resolve that.

**Other web pages:** the tool reads the DOI and title that the page states, then finds that paper in the databases. If the title fits several papers, candidates are returned. Some sites block programs (IEEE, ACM and OpenReview sometimes do). The tool says so and does not try to get around it: use the title or DOI. Addresses inside the user's own network are refused.

**PDFs** are read on this computer only. An ID or a title is sent to the paper databases, never the file. An ID printed in a PDF is accepted only if that paper's title is also on the first two pages, because it may belong to a cited paper. If a PDF is unresolved, look at `first_page_text` or read the first page, then resolve the title.

**Files for `known`** (papers the user already has) are the same: lists, PDFs and folders of PDFs. They use no requests. List entries are compared with the graph by ID, then by exact title. A PDF counts as a paper only if its own arXiv ID and the title agree, if its built-in title is the same, or if the title on its first page is followed by the first author. Scans and doubtful PDFs are in `unclear`. A PDF under `not_in_graph` is listed by its file name if it has no built-in title.

**Requests:** each title costs about ten times as much of the free daily allowance as a citation lookup. Prefer lists with DOIs or arXiv IDs when there are many papers.
