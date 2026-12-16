import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from citation_grapher.core import runs
from citation_grapher.core.config import Settings
from citation_grapher.models import Base, RunRecord
from citation_grapher.schemas import RunCreate


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as opened:
        yield opened


def add_run(session, phase, checkpoint=None, config=None, **fields):
    run = RunRecord(
        id="run", phase=phase, config_json=json.dumps(config or {"seeds": ["one"], "depth": 1}),
        counters_json="{}", warnings_json="[]", exclusions_json="[]", coverage_json="{}",
        checkpoint_json=json.dumps(checkpoint or {}), **fields,
    )
    session.add(run)
    session.commit()
    return run


LEVEL_ONE_DONE = {"depth": 1, "highest_completed_level": 1, "stage": "collecting", "frontier": ["paper-a"]}


def test_create_run_normalizes_config_and_starts_empty(session, tmp_path):
    payload = RunCreate(seeds=["10.1/abc"], keyword_expression="unlearning  AND (llm, vlm)",
                        min_year=2020, max_year=2026)
    run = runs.create_run(session, "my-run", payload, Settings(runs_dir=tmp_path))
    summary = runs.summarize(run)
    assert (summary.id, summary.phase) == ("my-run", "created")
    assert summary.config["keyword_expression"] == "unlearning AND (llm, vlm)"
    assert summary.config["collection_budgets"]["provider_requests_per_run"] == 1500
    assert summary.counters == {"provider_requests": 0}
    assert summary.coverage["literature_coverage_complete"] is False


@pytest.mark.parametrize("stage,phase", [("collecting", "collecting_frontier"), ("scheduling", "scheduling_frontier")])
def test_continue_run_acknowledges_the_pause(session, stage, phase):
    run = runs.continue_run(session, add_run(session, "awaiting_continue", {"stage": stage}))
    assert run.phase == phase
    assert json.loads(run.checkpoint_json)["warning_acknowledged"] is True


def test_continue_run_is_refused_unless_paused(session):
    with pytest.raises(runs.RunStateError, match="not waiting"):
        runs.continue_run(session, add_run(session, "collecting_frontier"))


def test_expand_run_reopens_a_completed_level(session):
    run = runs.expand_run(session, add_run(session, "completed_partial", LEVEL_ONE_DONE, outcome="x"), 2)
    assert (run.phase, run.outcome, run.stop_requested) == ("collecting_frontier", None, False)
    assert json.loads(run.config_json)["depth"] == 2


@pytest.mark.parametrize("phase,checkpoint,config,target,message", [
    ("collecting_frontier", LEVEL_ONE_DONE, None, 2, "must finish"),
    ("completed", LEVEL_ONE_DONE, None, 4, "between 2 and 3"),
    ("completed", {**LEVEL_ONE_DONE, "highest_completed_level": 2}, None, 2, "already complete"),
    ("completed_partial", {**LEVEL_ONE_DONE, "force_finalize": "user_stopped"}, None, 2, "level boundary"),
    ("completed_partial", {**LEVEL_ONE_DONE, "stage": "scheduling"}, None, 2, "level boundary"),
    ("completed", {**LEVEL_ONE_DONE, "frontier": []}, None, 2, "no papers"),
])
def test_expand_run_refusals(session, phase, checkpoint, config, target, message):
    run = add_run(session, phase, checkpoint, config)
    with pytest.raises(runs.RunStateError, match=message):
        runs.expand_run(session, run, target)
    assert run.phase == phase


def test_stop_run_flags_active_runs_and_releases_a_pause(session):
    run = runs.stop_run(session, add_run(session, "awaiting_continue"))
    assert (run.phase, run.stop_requested) == ("scheduling_frontier", True)


@pytest.mark.parametrize("phase", ["completed", "completed_partial", "failed"])
def test_stop_run_is_refused_after_the_run_finished(session, phase):
    with pytest.raises(runs.RunStateError, match="already finished"):
        runs.stop_run(session, add_run(session, phase))
