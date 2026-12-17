"""Create, inspect and control discovery runs."""

from __future__ import annotations

import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import PaperRecord, RunRecord
from ..providers import Work
from ..schemas import RunCreate, RunSummary
from .config import Settings
from .runner import dumps, loads, work_from_paper


MAX_LEVEL = 3
FINISHED_PHASES = {"completed", "completed_partial", "failed"}


class RunStateError(RuntimeError):
    """The run is not in a state that allows the requested change."""


def summarize(run: RunRecord) -> RunSummary:
    return RunSummary(
        id=run.id,
        phase=run.phase,
        outcome=run.outcome,
        config=loads(run.config_json, {}),
        counters=loads(run.counters_json, {}),
        warnings=loads(run.warnings_json, []),
        exclusions=loads(run.exclusions_json, []),
        coverage=loads(run.coverage_json, {}),
        error_code=run.outcome if run.phase == "failed" else None,
        error=run.error,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def create_run(session: Session, run_id: str, payload: RunCreate, settings: Settings, *, fresh: bool = False) -> RunRecord:
    config = payload.model_dump()
    if fresh:
        # A moment, not a switch: a resumed run can still use the answers that it has collected itself.
        config["answers_since"] = time.time()
    config["collection_budgets"] = {
        "pages_per_query": settings.max_pages_per_query,
        "candidates_per_parent_direction": settings.max_candidates_per_parent_direction,
        "pending_candidates_per_depth": settings.max_pending_candidates_per_depth,
        "provider_requests_per_run": settings.max_provider_requests_per_run,
    }
    run = RunRecord(
        id=run_id,
        phase="created",
        config_json=dumps(config),
        counters_json=dumps({"provider_requests": 0}),
        warnings_json="[]",
        exclusions_json="[]",
        checkpoint_json="{}",
        coverage_json=dumps({
            "retrieval_complete": True,
            "literature_coverage_complete": False,
            "collection_budgets": config["collection_budgets"],
        }),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def continue_run(session: Session, run: RunRecord, pause_at: int | None = None) -> RunRecord:
    """Leave a pause. With `pause_at` the run pauses again there; without it, it does not pause again."""
    if run.phase != "awaiting_continue":
        raise RunStateError("Run is not waiting for confirmation")
    checkpoint = loads(run.checkpoint_json, {})
    if pause_at:
        papers = session.scalar(select(func.count(PaperRecord.id)).where(PaperRecord.run_id == run.id)) or 0
        if pause_at <= papers:
            raise RunStateError(f"The run already has {papers} papers; the next pause must be higher")
        config = loads(run.config_json, {})
        config["pause_at"] = pause_at
        run.config_json = dumps(config)
    checkpoint["warning_acknowledged"] = not pause_at
    run.checkpoint_json = dumps(checkpoint)
    run.phase = "collecting_frontier" if checkpoint.get("stage") == "collecting" else "scheduling_frontier"
    session.commit()
    session.refresh(run)
    return run


def _check_expansion(run: RunRecord, target_level: int) -> tuple[dict, dict]:
    if not 2 <= target_level <= MAX_LEVEL:
        raise RunStateError(f"Level must be between 2 and {MAX_LEVEL}")
    if run.phase not in {"completed", "completed_partial"}:
        raise RunStateError("Run must finish its current level before expansion")
    config = loads(run.config_json, {})
    checkpoint = loads(run.checkpoint_json, {})
    completed_level = int(checkpoint.get("highest_completed_level", checkpoint.get("depth", 0)))
    if target_level <= completed_level:
        raise RunStateError(f"Level {completed_level} is already complete")
    if checkpoint.get("stage") != "collecting" or checkpoint.get("force_finalize"):
        raise RunStateError("This partial run stopped before a complete level boundary")
    if not checkpoint.get("frontier"):
        raise RunStateError("The completed level has no papers to expand")
    return config, checkpoint


def next_frontier(session: Session, run: RunRecord, target_level: int) -> tuple[list[Work], dict]:
    """The papers whose citations expand_run() would follow first, and the run's settings. Changes nothing."""
    config, checkpoint = _check_expansion(run, target_level)
    papers = session.scalars(select(PaperRecord).where(
        PaperRecord.run_id == run.id, PaperRecord.canonical_id.in_(checkpoint["frontier"]))).all()
    return [work_from_paper(paper) for paper in papers], config


def expand_run(session: Session, run: RunRecord, target_level: int) -> RunRecord:
    config, _checkpoint = _check_expansion(run, target_level)
    config["depth"] = target_level
    run.config_json = dumps(config)
    run.phase = "collecting_frontier"
    run.outcome = None
    run.error = None
    run.stop_requested = False
    session.commit()
    session.refresh(run)
    return run


def stop_run(session: Session, run: RunRecord) -> RunRecord:
    if run.phase in FINISHED_PHASES:
        raise RunStateError("Run has already finished")
    run.stop_requested = True
    if run.phase == "awaiting_continue":
        run.phase = "scheduling_frontier"
    session.commit()
    session.refresh(run)
    return run
