# Troubleshooting

**`citation-grapher` is not found.** The skill needs its command-line tool (Python 3.10 or newer). Ask the user before installing. From a copy of the repository:

```
uv tool install /path/to/Citation-Grapher
pipx install /path/to/Citation-Grapher
```

**`provider_daily_budget` or "daily keyless budget exhausted".** OpenAlex gives everyone on the same network address one small free allowance per day: roughly 1,000 citation lookups, or 100 searches for titles or keywords. Finished work is saved. Tell the user. They can add a free key (`citation-grapher key --from PLACE`), continue the next day, or use fewer seeds or a lower level. With a key, the allowance is about ten times as large and not shared.

**A problem with the OpenAlex key.** The search does not start if the saved key is missing or rejected. Ask the user for the right place (`citation-grapher key --from PLACE`), or go on without one (`citation-grapher key --none`). `--forget` makes the skill ask again. If the environment variable `CITATION_GRAPHER_OPENALEX_API_KEY` is set, it is used before the saved choice.

**`provider_fallback`.** OpenAlex failed for a paper, and Semantic Scholar was used instead. Its list differs from that of OpenAlex, and reference lists are missing for these papers.

**`second_source_incomplete`.** Semantic Scholar did not answer completely for some starting papers, usually because too many people use it without a key. The OpenAlex papers are there. Running the same search again later is quick, because OpenAlex answers are reused for 24 hours.

**New papers are missing.** Answers are reused for 24 hours. `--fresh` on `resolve` or `run` asks the databases again. `citation-grapher cache --clear` removes the saved answers.

**`abstracts_not_looked_up`.** A database did not answer when the tool asked for missing abstracts. These papers are in `unchecked.csv`. Run the same search again later.

**A website blocks programs.** The tool cannot read that page. Ask the user for the paper's title or DOI.

**`seeds_without_citing_papers`.** No database lists a paper that cites this seed. This is common for new papers, and for papers whose citations were not processed. Look for follow-up work elsewhere, or add related seeds.

**No run found.** The message names the folder that was searched. Change to the folder where the search ran, or add `--out-dir`.

**`application_collection_budget`.** A paper has more citations than were collected. The tool reads the 300 best-cited citing papers. If there are up to about 1,300, it reads the rest, too. If there are more, it asks OpenAlex for those that match the keywords: up to 1,000 for a seed and 300 for other papers. This reason appears if even more match, if OpenAlex refuses the filter, or if the allowance runs out. The user can raise this for a new run with the environment variable `CITATION_GRAPHER_MAX_PAGES_PER_QUERY` (100 papers per page, up to 600 papers).

**The estimate says that the search does not fit into today's allowance.** Use fewer seeds, a filter with fewer matches, a key, or wait a day. A search that runs out keeps its results and says what is missing.

**`level_paper_capacity`.** The run reached its maximum number of papers and stopped looking up citations to save time. The text says how many seeds were not completely looked up. Start a new run with a higher `--max-papers`, a narrower filter or fewer seeds. Answers of the same day are reused, so this is quick.

**`insufficient_resolved_seeds`.** No seed could be used: the databases did not find it, or have no year for it. See `seed_problems`. (Runs of older versions also left out seeds outside the year range. Run the search again.)

**"already being processed".** Another process is working on this run. Use `citation-grapher status`, or `citation-grapher stop` to end it. A stop takes effect after the current lookup.

**`interrupted`.** The process ended early. `citation-grapher resume` carries on from the last finished lookup.

**"written by another version of citation-grapher".** The run is from an older version. `citation-grapher render --run NAME` rebuilds its files without requests. Old runs keep their unchecked papers in the graph, do not say why papers were rejected, and know publications less well. Run the search again to change that. If the report warns about citations in the wrong direction, run the search again.

**Too many papers.** Narrow the result with `papers --filter`, or narrow the filter (`keywords.md`), shorten the years, or use one direction. **Too few papers:** look at `citation-grapher papers --rejected` for missing words, add variants to each group, widen the years, or expand one level.

**Where files are.** `citation-grapher-out/` in the folder where the command ran. Use `--out-dir` to choose another. Each run has its own folder, which is safe to delete when the run is finished.
