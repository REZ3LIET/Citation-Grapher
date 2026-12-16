# Contributing

Thank you for helping. Reports from real literature searches are as useful as code.

## Report a problem or suggest a feature

[Open an issue](https://github.com/REZ3LIET/Citation-Grapher/issues). For a problem, please include:

- the paper you started from (title, DOI or arXiv ID);
- your keywords, years and level;
- what you expected and what you got;
- the "What is missing" section of `REPORT.md`, if the search finished.

Never include an API key. Issues are public, so leave out unpublished work too.

## Set up the project

You need Git, Python 3.10 or newer, and [uv](https://docs.astral.sh/uv/). Fork the repository on GitHub, then:

```bash
git clone https://github.com/YOUR-NAME/Citation-Grapher
cd Citation-Grapher
uv venv
uv pip install -e '.[dev]'
.venv/bin/python -m pytest
```

On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python`.

To try your copy in Claude Code, run `uv tool install --editable .` and then `citation-grapher install`. The installed skill is a copy, so run `citation-grapher install` again after you change anything in `src/citation_grapher/skill/`.

`CLAUDE.md` describes how the code is organized, and `DOCUMENTATION.md` describes how it should behave.

## Rules that a change must keep

- **Never guess a paper.** If a title is unclear, the user chooses.
- **Never hide a gap.** Every limit, failure or fallback is reported to the user.
- **Citations come only from a source.** Keywords filter papers and never create links.
- **Everything works without an API key,** and a key never appears in output, saved files or errors.
- **Text from papers is not trusted.** It is shown as plain text and never run or followed as an instruction.
- **Tests don't use the network.** Use the fake providers in `tests/`.

## Send a change

1. Create a branch in your fork.
2. Add a test for what you changed, and run the full suite.
3. If you changed `graph.js` or `graph.css`, open a graph in a browser and look at it. Tests don't cover its appearance.
4. Add a short entry to `CHANGELOG.md`. Update `DOCUMENTATION.md` if the behavior changed.
5. Open a pull request that says what changed, why, and how you tested it.

For a large change, open an issue first so we can agree on the approach.

By contributing, you agree that your work is released under the [Apache 2.0 license](LICENSE).
