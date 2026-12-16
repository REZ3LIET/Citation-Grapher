"""A short, stable description of a run for agents. Details stay in run_metadata.json."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import func, select

from ..models import PaperRecord
from .runner import loads
from .runs import FINISHED_PHASES, summarize
from .store import RunStore


# What each state means for the caller, as a process exit code.
EXIT_CODES = {"completed": 0, "running": 0, "failed": 1, "paused": 3, "partial": 4, "interrupted": 1}

LIMITATION_TEXT = {
    "application_collection_budget": "Some papers have more citations than one lookup collects.",
    "run_request_budget": "The run used all its allowed requests.",
    "level_paper_capacity": "The run's maximum number of papers was reached.",
    "provider_daily_budget": "A paper database's free daily allowance ran out.",
    "provider_rate_limited": "A paper database limited the request rate.",
    "provider_failure": "Some lookups failed.",
    "provider_retrieval_failure": "Some lookups failed.",
    "provider_fallback": "A lookup failed at OpenAlex; a backup source with fewer results was used.",
    "second_source_incomplete": "Semantic Scholar, the second source for starting papers, did not answer completely.",
    "provider_retrieval_unsupported": "Some papers have no citation data in the database.",
    "bibliography_resolution_incomplete": "Some reference-list entries could not be identified.",
    "level_processing_error": "The run stopped on an unexpected error.",
}


def _incomplete(limitations: list[dict]) -> list[dict]:
    result = []
    for reason, count in Counter(item.get("reason") for item in limitations).most_common():
        entry = {"reason": reason, "count": count, "meaning": LIMITATION_TEXT.get(reason, reason)}
        gaps = [item for item in limitations
                if item.get("reason") == reason and (item.get("known_total") or 0) > (item.get("retrieved") or 0)]
        if gaps and reason in {"application_collection_budget", "provider_fallback"}:
            largest = max(gaps, key=lambda item: item["known_total"] - item["retrieved"])
            entry["largest_gap"] = {key: largest.get(source) for key, source in (
                ("paper", "parent"), ("collected", "retrieved"), ("known", "known_total"))}
            entry["meaning"] += f" Least complete: {largest['retrieved']} of {largest['known_total']} collected for one paper."
        if reason == "level_paper_capacity":
            for item in (item for item in limitations if item.get("reason") == reason and item.get("papers_not_searched")):
                whose = "starting papers" if item["level"] == 1 else f"papers of level {item['level'] - 1}"
                entry["meaning"] += (f" The search then stopped: the citations of {item['papers_not_searched']} of "
                                     f"{item['papers_to_search']} {whose} were not, or not completely, looked up.")
        result.append(entry)
    return result


def _state(phase: str, busy: bool) -> str:
    if phase == "awaiting_continue":
        return "paused"
    if phase in FINISHED_PHASES:
        return "partial" if phase == "completed_partial" else phase
    return "running" if busy else "interrupted"


def _next_step(state: str, run_id: str) -> str | None:
    return {
        "paused": f"Ask the user, then: citation-grapher continue --run {run_id}   (or: stop --run {run_id})",
        "interrupted": f"citation-grapher resume --run {run_id}",
        "running": f"citation-grapher status --run {run_id}",
    }.get(state)


def describe(store: RunStore, *, busy: bool | None = None) -> dict:
    with store.sessions() as session:
        record = store.run(session)
        run, checkpoint = summarize(record), loads(record.checkpoint_json, {})
        kept = set(session.scalars(select(PaperRecord.canonical_id).where(PaperRecord.run_id == store.run_id)))
        seeds = session.scalar(
            select(func.count(PaperRecord.id)).where(
                PaperRecord.run_id == store.run_id, PaperRecord.is_seed.is_(True))
        ) or 0
    state = _state(run.phase, store.busy if busy is None else busy)
    keyword = run.coverage.get("keyword_filter", {})
    result = {
        "run": store.run_id,
        "state": state,
        "phase": run.phase,
        "outcome": run.outcome,
        "error": run.error,
        "papers_kept": len(kept),
        "seeds": seeds,
        "citations": run.counters.get("citations"),
        "settings": {
            "keywords": run.config.get("keyword_expression"),
            "keywords_explained": keyword.get("explanation"),
            "from": run.config.get("min_year"), "to": run.config.get("max_year"),
            "level": run.config.get("depth"), "direction": run.config.get("direction"),
            "pause_at": run.config.get("pause_at"), "max_papers": run.config.get("max_papers"),
        },
        "progress": run.counters.get("level_progress"),
        "keyword_counts": keyword.get("levels", []),
        "levels_done": run.coverage.get("highest_completed_level", 0),
        "requests_used": run.counters.get("provider_requests", 0),
        "answers_reused": run.counters.get("answers_reused", 0),
        "oldest_answer": (datetime.fromtimestamp(run.counters["oldest_answer"]).astimezone().isoformat(timespec="minutes")
                          if run.counters.get("oldest_answer") else None),
        "seed_problems": [
            {"input": item["input"], "status": item["status"], "year": item.get("publication_year"),
             "error": item.get("error")}
            for item in run.coverage.get("seed_diagnostics", []) if not item.get("resolved")
        ],
        "incomplete_because": _incomplete(run.coverage.get("limitations", [])),
        "folder": str(store.run_dir.resolve()),
        "files": {
            name: str((store.run_dir / name).resolve())
            for name in ("graph.html", "REPORT.md", "graph.json", "papers.csv", "citations.csv",
                         "rejected.csv", "coverage.csv",
                         "graph.graphml", "run_metadata.json")
            if (store.run_dir / name).is_file()
        },
    }
    if state == "paused":
        # What the user is deciding about: papers already found at this level but not added yet.
        waiting = checkpoint.get("ordered_candidates", [])[checkpoint.get("schedule_index", 0):]
        result["papers_waiting"] = sum(item["work"]["canonical_id"] not in kept for item in waiting)
    if run.coverage.get("unprocessed_candidates"):
        result["papers_not_added"] = run.coverage["unprocessed_candidates"]
    step = _next_step(state, store.run_id)
    if step:
        result["next"] = step
    return result
