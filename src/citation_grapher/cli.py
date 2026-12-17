"""Command line for agents and shells. Results go to stdout, progress to stderr."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from datetime import date
from pathlib import Path

import httpx
from pydantic import SecretStr, ValidationError

from . import __version__, estimate, install, query
from .core import key, known, runs
from .core.config import Settings
from .core.runner import DiscoveryRunner, loads
from .core.status import EXIT_CODES, describe
from .core.store import RunBusy, RunStore, StoreError
from .core.workspace import Workspace
from .filter_test import try_filter
from .inputs import is_identifier, resolve_inputs
from .inputs.resolver import BATCH_FROM, InputResolver, add_abstracts
from .inputs.topic import TopicError, suggest_papers
from .providers import ProviderRateLimited, cache
from .render import render_run
from .render.report import count, md
from .schemas import RunCreate
from .suggest import other_names
from .topics import KeywordExpressionError, parse_expression
from .topics.keywords import usable_abstract


BAD_INPUT = 2
NEEDS_ANSWER = 3
FRESH = "ask the paper databases again instead of reusing recent answers"


class UsageError(Exception):
    """The request cannot be carried out as given."""

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.details = details


def emit(args, payload: dict, text: str) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else text)


def note(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


# --- running -----------------------------------------------------------------------------


class Progress:
    """Print a line when the phase changes and at most every two seconds in between."""

    def __init__(self):
        self.phase = None
        self.printed = 0.0

    def __call__(self, run) -> None:
        now = time.monotonic()
        if run.phase == self.phase and now - self.printed < 2:
            return
        self.phase, self.printed = run.phase, now
        if run.phase == "resolving":
            note("Looking up the seed papers")
            return
        level = loads(run.counters_json, {}).get("level_progress") or {}
        counts = loads(run.coverage_json, {}).get("keyword_filter", {}).get("levels", [])
        if run.phase == "collecting_frontier" and level.get("total") and level.get("done") == level["total"]:
            note(f"Level {level.get('level')}: looking for missing abstracts")
            return
        kept = sum(item["matched"] for item in counts)
        note(f"Level {level.get('level')}: {level.get('done')}/{level.get('total')} lookups, {kept} relevant papers found")


def headline(status: dict) -> str:
    """The number that counts is how many papers match, not how many are there."""
    if status["papers_matched"] is None:
        text = f"{count(status['papers_kept'], 'paper')} so far, {status['seeds']} of them seeds"
    else:
        text = f"{status['papers_matched']} papers match the keywords, besides {count(status['seeds'], 'seed')}"
    if status["papers_unchecked"]:
        text += (f". {status['papers_unchecked']} could not be checked, because they have no abstract "
                 f"({'they are in the graph' if status['unchecked_are_in_the_graph'] else 'see unchecked.csv'})")
    return text


def status_text(status: dict) -> str:
    settings = status["settings"]
    lines = [
        f"Run {status['run']}: {status['state']}" + (f" ({status['outcome']})" if status["outcome"] else ""),
        f"  {headline(status)}. Citations: {status['citations'] or 0}",
        f"  Keywords: {settings['keywords']}",
        f"  Years {settings['from']}-{settings['to']}, level {settings['level']}, "
        f"pause at {settings['pause_at'] or 'never'}, maximum {settings['max_papers']}",
    ]
    if test := status["seeds_and_the_filter"]:
        lines.append(f"  Seeds that match the keywords: {test['pass']} of {test['tested']}"
                     + (f". Not: {'; '.join(test['not_matching'])}" if test["not_matching"] else ""))
    if status["state"] in {"running", "interrupted"} and status["progress"]:
        progress = status["progress"]
        lines.append(f"  Level {progress['level']}: {progress['done']}/{progress['total']} lookups")
    for level in status["keyword_counts"]:
        lines.append(f"  Level {level['level']}: {level['checked']} checked, {level['matched']} matched, "
                     f"{level['unchecked']} unchecked, {level['rejected']} rejected")
    if "papers_waiting" in status:
        lines.append(f"  Waiting at the pause: {status['papers_waiting']} more relevant papers found at this level")
    for title in status["seeds_without_citing_papers"]:
        lines.append(f"  No database lists a paper of these years that cites: {title}")
    for problem in status["seed_problems"]:
        lines.append(f"  Seed not used: {problem['input']} ({problem['status']})")
    for item in status["incomplete_because"]:
        lines.append(f"  Incomplete: {item['meaning']} ({item['count']}x)")
    if status["error"]:
        lines.append(f"  Error: {status['error']}")
    lines.append(f"  Folder: {status['folder']}")
    if "graph.html" in status["files"]:
        lines.append(f"  Graph: {status['files']['graph.html']}")
    if status.get("next"):
        lines.append(f"  Next: {status['next']}")
    return "\n".join(lines)


def settings_for(args) -> Settings:
    settings = Settings()
    if args.out_dir:
        settings.runs_dir = Path(args.out_dir)
    return settings


def online_settings(args) -> Settings:
    """Settings for commands that contact the databases. A key that cannot be used stops them here,
    because going on without it would quietly use the small shared allowance."""
    settings = settings_for(args)
    try:
        key.apply_key(settings)
        if settings.openalex_api_key:
            key.check(settings)
    except key.KeyProblem as exc:
        raise UsageError(f"{exc}. Fix the key with `citation-grapher key --from`, or go without one: "
                         "`citation-grapher key --none`.", openalex_key_problem=True) from exc
    return settings


def execute(args, store: RunStore, settings: Settings) -> int:
    """Work on an open, locked run and report where it ended."""
    settings = settings.model_copy(update={"runs_dir": store.run_dir.parent})
    try:
        DiscoveryRunner(settings, store.sessions, Progress()).execute(store.run_id)
    except KeyboardInterrupt:
        note("Interrupted. Everything up to the last finished lookup is saved.")
    status = describe(store, busy=False)
    if status["state"] in {"completed", "partial"}:
        own_list = render_run(store, status)["your_list"]
        status = describe(store, busy=False)  # now lists the rendered files
        if own_list:
            status["your_list"] = known.short_account(own_list, store.run_dir)
    emit(args, status, status_text(status))
    return EXIT_CODES[status["state"]]


def change_and_execute(args, change) -> int:
    """Apply a state change to a saved run and carry on with it, holding its lock throughout."""
    settings = online_settings(args)
    store = Workspace(settings.runs_dir).open(args.run)
    with store.exclusive():
        with store.sessions() as session:
            change(session, store.run(session))
        return execute(args, store, settings)


# --- seeds -------------------------------------------------------------------------------


SEEDS_KIND = "citation-grapher-seeds"
ABSTRACTS_UP_TO = 20  # papers; longer lists would flood the agent's context


def read_seeds_file(path: Path) -> list[dict] | None:
    """The papers in a file written by `resolve --out`, or None when it is something else."""
    if path.suffix.lower() != ".json" or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return data["papers"] if isinstance(data, dict) and data.get("kind") == SEEDS_KIND else None


def write_seeds_file(path: Path, papers: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # With the abstracts, so that `validate --papers` can test a filter without requests.
    path.write_text(json.dumps({"kind": SEEDS_KIND, "papers": papers}, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_text(result: dict) -> str:
    def line(paper):
        authors = ", ".join(paper["authors"][:2]) + (" et al." if len(paper["authors"]) > 2 else "")
        return f"{paper['title']} ({authors}, {paper['year']}) [{paper['seed']}]"

    lines = [f"Found {len(result['papers'])} papers"]
    lines += [f"  {line(paper)}" for paper in result["papers"]]
    for entry in result["ambiguous"]:
        lines.append(f"Choose one for {entry['input']!r} ({entry['reason']}):")
        lines += [f"  {number}. {line(paper)}" for number, paper in enumerate(entry["candidates"], 1)]
    lines += [f"Not found: {entry['input']} ({entry['source']}): {entry['reason']}" for entry in result["unresolved"]]
    if result["files_not_read"]:
        lines.append(f"Files not read: {', '.join(result['files_not_read'])}")
    lines += [f"Columns not used in {name}: {', '.join(columns)}" for name, columns in result["columns_not_used"].items()]
    return "\n".join(lines)


def cmd_resolve(args) -> int:
    out = Path(args.out) if args.out else None
    saved = read_seeds_file(out) if out and args.append else []
    if saved is None and out.exists():
        raise UsageError(f"{out} is not a seeds file, so nothing can be added to it")
    result = resolve_inputs(args.inputs, online_settings(args), note, args.fresh)
    if out:
        merged = {paper["canonical_id"]: paper for paper in [*(saved or []), *result["papers"]]}
        write_seeds_file(out, list(merged.values()))
        result["seeds_file"], result["papers_in_seeds_file"] = str(out), len(merged)
    for paper in result["papers"]:
        abstract = paper.pop("abstract", None)
        if abstract and len(result["papers"]) <= ABSTRACTS_UP_TO:
            paper["abstract"] = abstract[:800]
    emit(args, result, resolve_text(result))
    return NEEDS_ANSWER if result["ambiguous"] or result["unresolved"] else 0


def cmd_suggest(args) -> int:
    try:
        expression = parse_expression(args.topic)
        result = suggest_papers(expression, (args.year_from, args.year_to), online_settings(args), args.fresh)
    except (KeywordExpressionError, TopicError) as exc:
        raise UsageError(str(exc)) from exc
    result = {"topic": expression.explain().replace("Keep papers", "Papers"), **result,
              "note": "Suggestions only. Choose with the user, then pass the `seed` values to `resolve --out`."}
    emit(args, result, "\n".join([
        f"{result['topic']}: {count(len(result['papers']), 'suggestion')}",
        *[f"- {paper['title']} ({paper['year']}, cited by {paper['citations']}, {paper['publication']}; {', '.join(paper['why'])}) [{paper['seed']}]"
          for paper in result["papers"]],
        *([f"Not answered: {', '.join(result['not_answered'])}"] if result["not_answered"] else [])]))
    return 0 if result["papers"] else NEEDS_ANSWER


def collect_seeds(args, settings: Settings) -> tuple[list[str], str]:
    """Seed IDs for a run and a label for its folder. Unclear inputs stop here instead of being dropped."""
    seeds, labels, others = [], [], []
    for value in args.seeds:
        papers = read_seeds_file(Path(value))
        if papers is not None:
            seeds += [paper["seed"] for paper in papers]
            labels += [paper["title"] for paper in papers]
        elif is_identifier(value):
            seeds.append(value)
            labels.append(value)
        else:
            others.append(value)
    if others:
        result = resolve_inputs(others, settings, note, args.fresh)
        unclear = result["ambiguous"] + result["unresolved"]
        if unclear:
            raise UsageError(
                f"{len(unclear)} of the seeds are unclear. Run `citation-grapher resolve` and choose the papers first.",
                ambiguous=result["ambiguous"], unresolved=result["unresolved"],
            )
        seeds += [paper["seed"] for paper in result["papers"]]
        labels += [paper["title"] for paper in result["papers"]]
    if not seeds:
        raise UsageError("No seed papers given")
    return seeds, labels[0]


def read_own_papers(values: list[str]) -> tuple[list[dict], list[str]]:
    entries, not_read = known.read_known(values, note)
    if not_read:
        note(f"Not read, because only PDFs are read from a folder: {count(len(not_read), 'file')}, such as {not_read[0]}")
    return entries, not_read


def _allowance(cost: estimate.Cost, settings: Settings, spent: estimate.Cost | None = None) -> dict:
    """The estimate beside what is left of today's allowance."""
    left = key.check(settings).get("left_today_usd")
    to_come = max(0.0, round(cost.dollars - (spent.dollars if spent else 0), 4))
    return {**cost.as_dict(), "still_to_pay_usd": to_come, "left_today_usd": left,
            "fits_today": None if left is None else to_come <= left}


def estimate_text(result: dict) -> str:
    cost = result["estimate"]
    text = f"{'At most' if result['upper_limit'] else 'About'} {cost['requests']} lookups for level {result['level']}, ${cost['usd']:.4f} of the OpenAlex allowance"
    if cost["left_today_usd"] is not None:
        text += f" (${cost['left_today_usd']:.4f} left today{'' if cost['fits_today'] else ', which is not enough'})"
    lines = [text + "."]
    lines += [f"  {item['title']}: cited by {item['citing_papers']} papers of these years, {item['match_the_keywords']} of them match the keywords"
              for item in result.get("long_lists", [])]
    return "\n".join([*lines, result["note"]])


def estimate_run(args, settings: Settings, payload: RunCreate) -> int:
    """`run --estimate`: ask the first questions of the search, and start nothing."""
    resolver = InputResolver(settings, fresh=args.fresh)
    try:
        together = resolver.client.resolve_many(payload.seeds, resolver._consume) if len(payload.seeds) >= BATCH_FROM else {}
        works = [work for seed in payload.seeds if (work := together.get(seed) or resolver.by_identifier(seed)[0])]
        cost, spent = estimate.first_level(resolver.client, works, parse_expression(payload.keyword_expression),
                                           (payload.min_year, payload.max_year), payload.direction, settings)
    except (httpx.HTTPError, ProviderRateLimited) as exc:
        raise UsageError("OpenAlex does not answer now, or today's allowance is used up, so no estimate is possible "
                         f"({type(exc).__name__})") from exc
    finally:
        resolver.close()
    note_text = "The answers to these questions are reused if you start the search within a day."
    if payload.depth > 1:
        note_text += (f" Only level 1 can be estimated now. Run it alone first, then `expand --level {payload.depth} --estimate` "
                      "shows the rest.")
    result = {"estimate": _allowance(cost, settings, spent), "level": 1, "upper_limit": False, "seeds": len(works),
              "long_lists": cost.long_lists, "note": note_text}
    emit(args, result, estimate_text(result))
    return 0


def cmd_run(args) -> int:
    settings = online_settings(args)
    seeds, label = collect_seeds(args, settings)
    try:
        payload = RunCreate(
            seeds=seeds, keyword_expression=args.keywords, min_year=args.year_from, max_year=args.year_to,
            direction=args.direction, depth=args.level,
            include_unchecked=args.include_unchecked,
            pause_at=settings.default_pause_at if args.pause_at is None else args.pause_at,
            max_papers=settings.default_max_papers if args.max_papers is None else args.max_papers,
        )
    except ValidationError as exc:
        raise UsageError("; ".join(
            item["msg"].removeprefix("Value error, ") if item["type"] == "value_error"
            else f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in exc.errors()
        )) from exc
    if args.estimate:
        return estimate_run(args, settings, payload)
    own_list = read_own_papers(args.known)[0] if args.known else None
    workspace = Workspace(settings.runs_dir)
    store = workspace.new_run(label, args.name)
    if own_list is not None:
        known.save(store.run_dir, own_list)
    with store.exclusive():
        with store.sessions() as session:
            runs.create_run(session, store.run_id, payload, settings, fresh=args.fresh)
        workspace.mark_latest(store)
        note(f"Run {store.run_id} started in {store.run_dir.resolve()}")
        return execute(args, store, settings)


def cmd_resume(args) -> int:
    def check(_session, run):
        if run.phase == "awaiting_continue":
            raise runs.RunStateError("Run is paused at its paper limit. Ask the user, then use `continue` or `stop`.")
        if run.phase in runs.FINISHED_PHASES:
            raise runs.RunStateError("Run has already finished")
    return change_and_execute(args, check)


def cmd_continue(args) -> int:
    return change_and_execute(args, lambda session, run: runs.continue_run(session, run, args.pause_at))


def cmd_expand(args) -> int:
    if args.estimate:
        settings = online_settings(args)
        store = Workspace(settings.runs_dir).open(args.run)
        with store.sessions() as session:
            works, config = runs.next_frontier(session, store.run(session), args.level)
        expression = parse_expression(config["keyword_expression"]) if config.get("keyword_expression") else None
        cost = estimate.next_level(works, expression, config["direction"], settings)
        level = config["depth"] + 1
        result = {"estimate": _allowance(cost, settings), "level": level, "upper_limit": True, "papers_to_follow": len(works),
                  "note": f"{len(works)} papers would be followed. The real number is usually lower, because the known totals "
                          "include papers of other years."
                          + (f" Level {args.level} can be estimated after level {level}." if args.level > level else "")}
        emit(args, result, estimate_text(result))
        return 0
    return change_and_execute(args, lambda session, run: runs.expand_run(session, run, args.level))


def cmd_stop(args) -> int:
    settings = settings_for(args)
    store = Workspace(settings.runs_dir).open(args.run)
    with store.sessions() as session:
        runs.stop_run(session, store.run(session))
    try:
        # Nothing is working on the run (it was paused or interrupted), so finish it here.
        with store.exclusive():
            return execute(args, store, settings)
    except RunBusy:
        payload = {"run": store.run_id, "state": "stopping",
                   "next": f"citation-grapher status --run {store.run_id}"}
        emit(args, payload, f"Run {store.run_id} will stop after its current lookup and save its results.")
        return 0


OTHER_FOLDER = "Runs are saved where they were started. To use another folder: --out-dir PATH/citation-grapher-out"


def cmd_status(args) -> int:
    workspace = Workspace(settings_for(args).runs_dir)
    if args.all:
        items = [describe(workspace.open(name)) for name in workspace.names()]
        folder = str(workspace.root.resolve())
        emit(args, {"runs": items, "looked_in": folder, **({} if items else {"hint": OTHER_FOLDER})},
             "\n".join(status_text(item) for item in items) or f"No saved runs in {folder}. {OTHER_FOLDER}")
        return 0
    status = describe(workspace.open(args.run))
    emit(args, status, status_text(status))
    return 0


# --- questions ----------------------------------------------------------------------------


def open_graph(args) -> dict:
    return query.load_graph(run_folder(args))


def run_folder(args) -> Path:
    return Workspace(settings_for(args).runs_dir).open(args.run).run_dir


def paper_line(paper: dict) -> str:
    author = paper["authors"][0] + (" et al." if len(paper["authors"]) > 1 else "") if paper["authors"] else "unknown"
    mark = " [seed]" if paper["seed"] else " [unchecked]" if paper["status"] == "unchecked" else ""
    return (f"{paper['title']} ({author}, {paper['year']}){mark} "
            f"cited {paper['cited_in_graph']}x here, "
            f"{'unknown' if paper['cited_total'] is None else str(paper['cited_total']) + 'x'} overall, "
            f"linked to {count(paper['seed_links'], 'seed')}\n    {paper['id']}"
            + (", preprint" if paper["publication"] == "preprint" else f", {paper['published_in']}" if paper["published_in"] else ""))


def left_out_line(paper: dict) -> str:
    total = "unknown" if paper["cited_total"] is None else f"{paper['cited_total']}x"
    author = f"{paper['authors'][0]}, " if paper["authors"] else ""
    return (f"{paper['title'] or 'Title not saved by this older run'} ({author}{paper['year'] or 'year unknown'}) "
            f"linked to {count(paper['seed_links'], 'seed')}, cited {total} overall"
            + (f"\n    lacks {' and '.join(paper['missing_groups'])}" if paper["missing_groups"] else "")
            + f"\n    {paper['id']}" + (f"\n    {paper['abstract']}" if paper.get("abstract") else ""))


def cmd_papers(args) -> int:
    if (args.rejected or args.unchecked) and (args.filter or args.save):
        raise UsageError("--filter and --save work on the papers in the graph. The left-out papers are in rejected.csv and unchecked.csv")
    if args.title_only and not args.filter:
        raise UsageError("--title-only belongs to --filter")
    if args.rejected:
        if args.keyword or args.seed or args.level is not None or args.unchecked is not None or args.sort or args.new or args.no_preprints:
            raise UsageError("--rejected works only with --text, --from, --to, --abstracts and --limit")
        abstracts = query.load_rejected_abstracts(run_folder(args)) if args.abstracts else None
        result = query.left_out(open_graph(args), text=args.text, year_from=args.year_from,
                                year_to=args.year_to, limit=args.limit, abstracts=abstracts)
        emit(args, result, "\n".join([
            f"{result['total']} papers left out by the keywords, {result['shown']} shown "
            f"({result['left_out_by_year']} more left out by year)",
            *[f"- {left_out_line(paper)}" for paper in result["papers"]]]))
        return 0
    if args.abstracts:
        raise UsageError("--abstracts works only with --rejected; `show` gives the abstract of one paper")
    graph = open_graph(args)
    if args.unchecked and not graph["run"]["unchecked_are_in_the_graph"]:
        if args.keyword or args.seed or args.level is not None or args.sort or args.new or args.no_preprints:
            raise UsageError("--unchecked works only with --text, --from, --to and --limit")
        result = query.left_out(graph, "unchecked", text=args.text, year_from=args.year_from,
                                year_to=args.year_to, limit=args.limit)
        emit(args, result, "\n".join([f"{result['total']} papers without an abstract, not in the graph, {result['shown']} shown",
                                      *[f"- {left_out_line(paper)}" for paper in result["papers"]]]))
        return 0
    result = query.papers(
        graph, text=args.text, keywords=args.keyword or (), year_from=args.year_from,
        year_to=args.year_to, level=args.level, seed=args.seed, unchecked=args.unchecked, new=args.new,
        preprints=not args.no_preprints,
        sort=args.sort or query.DEFAULT_SORT, limit=args.limit,
        narrow=args.filter, title_only=args.title_only, save=Path(args.save) if args.save else None,
    )
    emit(args, result, "\n".join([f"{result['total']} papers, {result['shown']} shown",
                                  *([f"All of them are saved in {result['saved']}"] if args.save else []),
                                  *[f"- {paper_line(paper)}" for paper in result["papers"]]]))
    return 0


def cmd_show(args) -> int:
    graph = open_graph(args)
    try:
        paper = query.show(graph, args.paper, args.limit)
    except query.QueryError as exc:
        paper = None if exc.details else query.show_left_out(graph, args.paper, query.load_rejected_abstracts(run_folder(args)))
        if paper is None:
            raise
        why = "could not be checked" if paper["reason"] == "no abstract" else f"was left out by: {paper['reason']}"
        emit(args, paper, f"Not in the graph: it {why}\n{left_out_line(paper)}")
        return 0
    lines = [paper_line(paper), f"  Keywords: {', '.join(paper['keywords']) or 'none'}", f"  {paper['url'] or 'No link'}",
             "", paper["abstract"] or "No abstract."]
    for title, side in (("Cites", paper["cites"]), ("Cited by", paper["cited_by"])):
        lines += ["", f"{title} ({side['total']}):", *[f"- {item['title']} ({item['year']})" for item in side["papers"]]]
    emit(args, paper, "\n".join(lines))
    return 0


def cmd_path(args) -> int:
    result = query.path(open_graph(args), args.start, args.end)
    lines = [f"{step['title']} ({step['year']})" + (f"\n  {step['then']}" if "then" in step else "") for step in result["steps"]]
    emit(args, result, "\n".join(lines) or "These papers are not connected in this graph.")
    return 0


def grid_text(result: dict) -> str:
    columns = result["columns"] or [None]
    cells = {(cell["row"], cell["column"]): cell for cell in result["cells"]}

    def cell_text(cell):
        rejected = f" (+{cell['rejected_by_title']} rejected)" if cell["rejected_by_title"] else ""
        return f"{cell['papers'] or 'none found'}{rejected}"

    lines = ["| |" + "".join(f" {md(column or 'Papers')} |" for column in columns), "|---|" + "---|" * len(columns)]
    lines += [f"| **{md(row)}** |" + "".join(f" {cell_text(cells[row, column])} |" for column in columns) for row in result["rows"]]
    lines += ["", f"{result['papers']} papers compared; {result['in_no_cell']} are in no cell. A paper can be in several cells.",
              "\"Rejected\" papers did not match the search filter, but their titles fit the cell."]
    if result["rejected_without_title"]:
        lines.append(f"{count(result['rejected_without_title'], 'rejected paper')} could not be compared: "
                     "this older run did not save titles.")
    if result["judged_by_title_only"]:
        lines.append(f"{count(result['judged_by_title_only'], 'paper')} without an abstract judged by title only.")
    if result["seeds_not_fully_searched"]:
        lines.append(f"The citing papers of {result['seeds_not_fully_searched']} of {count(result['seeds'], 'seed')} were not "
                     "fully collected, so \"none found\" does not show that nothing exists (see REPORT.md).")
    return "\n".join(lines)


def links_text(result: dict) -> list[str]:
    """How strongly the rows, and the columns, are linked by citations."""
    pairs = sorted([*result["links"]["rows"], *result["links"]["columns"]], key=lambda pair: pair["result"] != "weak")
    if not pairs:
        return []
    lines = ["", "Links between your categories. Citations are counted between papers that are in only one of the two:", "",
             "| Categories | Papers in both | Citations | Expected | Result |", "|---|---|---|---|---|",
             *[f"| {md(pair['first'])} and {md(pair['second'])} | {pair['papers_in_both']} | {pair['citations']} | "
               f"{pair['expected_citations']} | {'**weak**' if pair['result'] == 'weak' else pair['result']} |" for pair in pairs],
             "", "\"Expected\" is how many there would be if papers cited each other without regard to these categories. "
             "Starting papers are left out."]
    for pair in pairs:
        if pair["result"] != "weak":
            continue
        lines += ["", f"{md(pair['first'])} and {md(pair['second'])} cite each other less than expected in this graph. "
                  "Why is for you to find out. "]
        by = pair["connected_by"]
        lines[-1] += "Connected by:" if by["papers_in_both"] or by["citations"] else "Nothing here connects them."
        lines += [f"- {md(paper['title'])} ({paper['year']}), in both" for paper in by["papers_in_both"]]
        lines += [f"- {md(item['citing'])}, which cites {md(item['cited'])}" for item in by["citations"]]
    return lines


def cmd_grid(args) -> int:
    result = query.grid(open_graph(args), args.row, args.column or [], args.limit)
    emit(args, result, "\n".join([grid_text(result), *links_text(result)]))
    return 0


def open_finished(args) -> tuple[RunStore, dict]:
    store = Workspace(settings_for(args).runs_dir).open(args.run)
    status = describe(store)
    if status["state"] not in {"completed", "partial"}:
        raise UsageError(f"Run {store.run_id} is {status['state']}; there is nothing to render yet")
    return store, status


def cmd_known(args) -> int:
    if bool(args.lists) == args.clear:
        raise UsageError("Give one or more lists, PDFs or folders of your papers, or --clear")
    store, status = open_finished(args)
    if args.clear:
        known.save(store.run_dir, None)
    else:
        entries, not_read = read_own_papers(args.lists)
        known.save(store.run_dir, entries)
    account = known.short_account(render_run(store, status)["your_list"], store.run_dir)
    if account is None:
        emit(args, {"run": store.run_id, "your_list": None}, "Your list was removed from this run.")
        return 0
    lines = [f"New to you: {account['new']}. Already yours: {account['already_yours']}, "
             f"and {count(account['seeds_in_list'], 'seed')}. In your list but not in this graph: {account['not_in_graph']}, "
             f"of which {account['found_but_left_out']} were found but left out by the filter."]
    if account["not_in_graph_file"]:
        lines.append(f"  Their titles: {account['not_in_graph_file']}")
    lines += [f"  Not compared: {item['entry']} ({item['reason']})" for item in account["unclear"]]
    emit(args, {"run": store.run_id, "your_list": account, "files_not_read": not_read}, "\n".join(lines))
    return 0


def cmd_render(args) -> int:
    store, status = open_finished(args)
    render_run(store, status)
    status = describe(store)
    emit(args, {"run": store.run_id, "files": status["files"]}, f"Graph: {status['files']['graph.html']}")
    return 0


def cmd_key(args) -> int:
    if args.forget:
        key.forget()
    elif args.none:
        key.decline()
    elif args.source:
        source = key.parse_source(args.source, args.name)
        settings = settings_for(args)
        settings.openalex_api_key = SecretStr(key.read_key(source))
        key.check(settings)  # a key that OpenAlex rejects is not saved
        key.remember(source)
    choice = key.saved_choice()
    if choice.get("source"):
        status = {"key": "in use", "kept_in": key.describe_source(choice["source"])}
        text = f"Using the OpenAlex key from {status['kept_in']}"
    elif choice.get("declined"):
        status, text = {"key": "none"}, "Working without an OpenAlex key"
    else:
        status, text = {"key": "not asked"}, "The user has not been asked for an OpenAlex key yet"
    settings = settings_for(args)
    status.update(key.check(key.apply_key(settings)))
    if status.get("daily_allowance_usd") is not None:
        text += f"\nAllowance today: ${status['left_today_usd']} of ${status['daily_allowance_usd']} left"
    emit(args, status, text)
    return 0


def cmd_cache(args) -> int:
    if args.clear:
        cache.clear()
    settings = settings_for(args)
    saved = cache.AnswerCache(settings.cache_hours, settings.cache_max_mb)
    status = saved.describe()
    saved.close()
    text = (f"{count(status['answers'], 'saved answer')}, {status['megabytes']} MB, reused for up to {status['hours']:g} hours"
            f"\n{status['file']}" if status["usable"] else f"No answers are saved or reused ({status['file']})")
    emit(args, status, text)
    return 0


def cmd_install(args) -> int:
    target = install.install(args.platform, args.project)
    emit(args, {"installed": [str(target)]}, f"Skill installed in {target}\nStart a new agent session to use it.")
    return 0


def cmd_uninstall(args) -> int:
    target = install.uninstall(args.platform, args.project)
    emit(args, {"removed": [str(target)] if target else []}, f"Removed {target}" if target else "The skill was not installed.")
    return 0


def cmd_validate(args) -> int:
    try:
        expression = parse_expression(args.expression)
    except KeywordExpressionError as exc:
        emit(args, {"valid": False, "error": exc.message, "position": exc.position},
             f"Not valid: {exc}")
        return BAD_INPUT
    result = {"valid": True, "expression": expression.source, "terms": expression.terms, "explanation": expression.explain(),
              "other_names": [{"group": item["group"], "names": item["names"]} for item in other_names(expression)]}
    if args.papers:
        result["test"] = test_filter(args, expression)
    emit(args, result, "\n".join([f"Valid: {expression.explain()}",
                                 *[f"Other names to consider for {item['group']}: {', '.join(item['names'])}" for item in result["other_names"]],
                                 *filter_test_text(result.get("test"))]))
    return 0


def test_filter(args, expression) -> dict:
    """Try the filter on the starting papers, or on papers that the user knows to be relevant."""
    settings = settings_for(args)
    sets, online, left = [], None, args.look_up
    for value in args.papers:
        papers = read_seeds_file(Path(value))
        entry = {"input": value, "not_found": 0, "not_looked_up": 0}
        if papers is None:
            online = online or online_settings(args)
            found = resolve_inputs([value], online, note, title_searches=left)
            papers = found["papers"]
            entry["not_found"] = len(found["ambiguous"]) + len(found["unresolved"])
            entry["not_looked_up"] = found["not_looked_up"]
            left -= found["titles_searched"]
        sets.append((entry, papers))
    lacking = [paper for _, papers in sets for paper in papers
               if not usable_abstract(paper.get("abstract"), settings.keyword_min_abstract_words)]
    if lacking:
        add_abstracts(lacking, online or online_settings(args))
    every = {paper["canonical_id"]: paper for _, papers in sets for paper in papers}
    result = try_filter(expression, list(every.values()), settings.keyword_min_abstract_words)
    for entry, papers in sets:
        own = try_filter(expression, papers, settings.keyword_min_abstract_words)
        entry.update({"tested": own["tested"], "pass": own["pass"], "no_abstract": own["no_abstract"]})
    return {**result, "by_input": [entry for entry, _ in sets]}


def filter_test_text(test: dict | None) -> list[str]:
    if test is None:
        return []
    lines = ["", f"{test['pass']} of {count(test['tested'], 'tested paper')} pass."]
    if len(test["by_input"]) > 1:
        lines += [f"  {entry['input']}: {entry['pass']} of {entry['tested']}" for entry in test["by_input"]]
    if test["fail"]:
        lines += ["", "What stops the others:",
                  *[f"  {group['group']}: {group['stops']}, {group['stops_alone']} of them only because of this group"
                    for group in test["groups"] if group["stops"]],
                  "", *[f"  Fails: {paper['title']} (lacks {' and '.join(paper['missing'])})" for paper in test["failed"]]]
    for number, why in ((test["no_abstract"], "have no abstract"),
                        (sum(entry["not_found"] for entry in test["by_input"]), "were not found, or not clearly"),
                        (sum(entry["not_looked_up"] for entry in test["by_input"]),
                         "have only a title and were not looked up (--look-up raises the limit)")):
        if number:
            lines.append(f"Not tested: {number} {why}")
    return lines


# --- command line --------------------------------------------------------------------------


def _limit(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return number


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print one JSON object")
    common.add_argument("--out-dir", help="folder that holds the runs (default: ./citation-grapher-out)")
    one_run = argparse.ArgumentParser(add_help=False)
    one_run.add_argument("--run", help="run name or folder (default: the latest run)")

    parser = argparse.ArgumentParser(
        prog="citation-grapher",
        description="Build a keyword-restricted citation graph from seed papers.",
        epilog="Exit codes: 0 done, 1 failed or interrupted, 2 bad input, 3 waiting for an answer "
               "(paused at the paper limit, or unclear papers), "
               "4 finished but incomplete.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def command(name, function, summary, *parents):
        sub = commands.add_parser(name, help=summary, description=summary, parents=[common, *parents])
        sub.set_defaults(function=function)
        return sub

    sub = command("validate", cmd_validate, "check a keyword filter and explain it")
    sub.add_argument("expression")
    sub.add_argument("--papers", nargs="+", metavar="LIST",
                     help="papers that should pass: a seeds file, or anything `resolve` accepts. Shows which part of the filter stops them")
    sub.add_argument("--look-up", type=_limit, default=50, metavar="N",
                     help="most titles without an ID to search for (default 50), because each costs a search")

    sub = command("resolve", cmd_resolve, "find the papers behind names, IDs, URLs, lists and PDFs")
    sub.add_argument("inputs", nargs="+", metavar="INPUT",
                     help="paper title, DOI, arXiv ID, paper URL, .csv/.tsv/.json/.txt/.md/.bib list, PDF, or folder of PDFs")
    sub.add_argument("--out", metavar="FILE", help="save the found papers as a seeds file for `run`")
    sub.add_argument("--append", action="store_true", help="add to the seeds file instead of replacing it")
    sub.add_argument("--fresh", action="store_true", help=FRESH)

    sub = command("suggest", cmd_suggest, "suggest starting papers for a topic; nothing is started")
    sub.add_argument("topic", metavar="FILTER", help="the topic as a keyword filter, e.g. '(self-correct*) AND (llm)'")
    sub.add_argument("--from", dest="year_from", type=int, default=date.today().year - 1, metavar="YEAR",
                     help="years that count as recent (default: last year and this year)")
    sub.add_argument("--to", dest="year_to", type=int, default=date.today().year, metavar="YEAR")
    sub.add_argument("--fresh", action="store_true", help=FRESH)

    sub = command("run", cmd_run, "start a run and work on it until it ends or pauses")
    sub.add_argument("--seeds", nargs="+", required=True, metavar="SEED",
                     help="seeds file from `resolve --out`, or anything `resolve` accepts")
    sub.add_argument("--keywords", required=True, help="keyword filter, e.g. '(unlearning) AND (llm, language model)'")
    sub.add_argument("--from", dest="year_from", type=int, required=True, metavar="YEAR",
                     help="earliest year of the papers to find; seeds can be from any year")
    sub.add_argument("--to", dest="year_to", type=int, default=date.today().year, metavar="YEAR",
                     help="latest year of the papers to find (default: this year)")
    sub.add_argument("--level", type=int, choices=(1, 2, 3), default=1, help="citation steps from the seeds")
    sub.add_argument("--direction", choices=("both", "forward", "backward"), default="both",
                     help="forward = papers that cite the seeds, backward = papers the seeds cite")
    sub.add_argument("--pause-at", type=_limit, metavar="N",
                     help="pause and ask at N relevant papers (default 500, 0 = never)")
    sub.add_argument("--max-papers", type=_limit, metavar="N", help="end at N relevant papers (default 1000)")
    sub.add_argument("--known", nargs="+", metavar="LIST", help="papers you already have, to mark what is new: lists, PDFs or folders of PDFs")
    sub.add_argument("--include-unchecked", action="store_true",
                     help="keep papers without an abstract in the graph, and follow their citations")
    sub.add_argument("--name", help="folder name for the run")
    sub.add_argument("--estimate", action="store_true", help="only say what level 1 will cost, and start nothing")
    sub.add_argument("--fresh", action="store_true", help=FRESH)

    sub = command("status", cmd_status, "show where a run stands", one_run)
    sub.add_argument("--all", action="store_true", help="show every saved run")
    command("resume", cmd_resume, "carry on with an interrupted run", one_run)
    sub = command("continue", cmd_continue, "carry on after the pause at the paper limit", one_run)
    sub.add_argument("--pause-at", type=_limit, metavar="N", help="pause again at N papers (default: do not pause again)")
    sub = command("expand", cmd_expand, "follow citations one or more levels further", one_run)
    sub.add_argument("--level", type=int, choices=(2, 3), required=True)
    sub.add_argument("--estimate", action="store_true", help="only say what the next level would cost at most")
    command("stop", cmd_stop, "end a run and keep what it found", one_run)

    sub = command("papers", cmd_papers, "list papers of a finished run", one_run)
    sub.add_argument("--text", help="words in the title, authors or abstract")
    sub.add_argument("--keyword", action="append", help="only papers with this keyword; repeat to require several")
    sub.add_argument("--filter", metavar="EXPRESSION", help="narrow the result with a second keyword filter, without a new search")
    sub.add_argument("--title-only", action="store_true", help="with --filter: look at titles only")
    sub.add_argument("--save", metavar="FILE.csv", help="save all papers of this list, with the columns of papers.csv")
    sub.add_argument("--from", dest="year_from", type=int, metavar="YEAR")
    sub.add_argument("--to", dest="year_to", type=int, metavar="YEAR")
    sub.add_argument("--level", type=int, choices=(0, 1, 2, 3), help="0 = seeds")
    sub.add_argument("--seed", metavar="PAPER", help="only papers reached from this seed")
    sub.add_argument("--unchecked", action=argparse.BooleanOptionalAction, default=None,
                     help="papers without a usable abstract, which the keywords could not check")
    sub.add_argument("--sort", choices=sorted(query.SORT_KEYS),
                     help="default: seed-links, the papers linked to most seeds first")
    sub.add_argument("--new", action="store_true", help="only papers that are not in your own list (see `known`)")
    sub.add_argument("--rejected", action="store_true",
                     help="list papers that the keywords left out and why, those that lack only one keyword group first")
    sub.add_argument("--no-preprints", action="store_true", help="without papers that are only known as preprints")
    sub.add_argument("--abstracts", action="store_true", help="with --rejected: show the abstracts, too")
    sub.add_argument("--limit", type=_limit, default=20, metavar="N", help="default 20, 0 = all")
    sub = command("show", cmd_show, "show one paper, its abstract and its citations", one_run)
    sub.add_argument("paper", help="ID, URL, title or a distinctive part of the title")
    sub.add_argument("--limit", type=_limit, default=20, metavar="N", help="citations listed per direction, 0 = all")
    sub = command("path", cmd_path, "show how two papers are connected by citations", one_run)
    sub.add_argument("start", metavar="PAPER")
    sub.add_argument("end", metavar="PAPER")
    sub = command("grid", cmd_grid, "count papers per pair of your own categories", one_run)
    sub.add_argument("--row", action="append", required=True, metavar="NAME=FILTER",
                     help="a category and its keyword filter; repeat for more rows")
    sub.add_argument("--column", action="append", metavar="NAME=FILTER", help="the same for columns")
    sub.add_argument("--limit", type=_limit, default=5, metavar="N", help="papers named per cell in --json, 0 = all")
    sub = command("known", cmd_known, "mark the papers you already have, from lists, PDFs or folders of PDFs", one_run)
    sub.add_argument("lists", nargs="*", metavar="LIST", help=".bib, .csv, .tsv, .json, .txt, .md, .pdf or a folder of PDFs; replaces an earlier list")
    sub.add_argument("--clear", action="store_true", help="forget the list")
    command("render", cmd_render, "rebuild graph.html, graph.json and REPORT.md", one_run)

    sub = command("key", cmd_key, "show or set where the optional OpenAlex API key is kept")
    choice = sub.add_mutually_exclusive_group()
    choice.add_argument("--from", dest="source", metavar="PLACE",
                        help="file or environment variable that holds the key; never the key itself")
    choice.add_argument("--none", action="store_true", help="work without a key, and do not ask again")
    choice.add_argument("--forget", action="store_true", help="forget the choice, so it is asked again")
    sub.add_argument("--name", help="name of the key inside a file of NAME=value lines")

    sub = command("cache", cmd_cache, "show the saved answers of the paper databases")
    sub.add_argument("--clear", action="store_true", help="remove them")

    for name, function, summary in (("install", cmd_install, "add the skill to an agent"),
                                    ("uninstall", cmd_uninstall, "remove the skill from an agent")):
        sub = command(name, function, summary)
        sub.add_argument("--platform", choices=sorted(install.PLATFORMS), default="claude")
        sub.add_argument("--project", action="store_true", help="use this folder's project skills, not the user's")
    return parser


def _terminate(_signum, _frame):
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        signal.signal(signal.SIGTERM, _terminate)
    except ValueError:  # not in the main thread
        pass
    try:
        return args.function(args)
    except (UsageError, StoreError, query.QueryError, known.KnownListError, install.InstallError, key.KeyProblem, runs.RunStateError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc), **getattr(exc, "details", {})}, ensure_ascii=False, indent=2))
        note(f"Error: {exc}")
        return BAD_INPUT
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
