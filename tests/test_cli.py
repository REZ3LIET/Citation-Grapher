import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

import citation_grapher.core.runner as runner_module
from citation_grapher.cli import main
from fakes import World


BASE = ["run", "--json", "--seeds", "W1", "--keywords", "unlearning", "--from", "2020", "--to", "2026"]


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(runner_module, "OpenAlexClient", World)
    monkeypatch.chdir(tmp_path)


def call(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, json.loads(captured.out) if "--json" in argv else captured.out, captured.err


def test_run_reports_counts_files_and_a_clean_exit(capsys, tmp_path):
    code, status, err = call(capsys, *BASE)
    assert (code, status["state"], status["papers_kept"], status["citations"]) == (0, "completed", 4, 3)
    assert (status["papers_matched"], status["papers_unchecked"], status["unchecked_are_in_the_graph"]) == (3, 1, False)
    assert status["keyword_counts"] == [{"level": 1, "checked": 5, "matched": 3, "rejected": 1, "unchecked": 1, "found_again": 0, "versions_merged": 0}]
    assert Path(status["folder"]).parent == tmp_path / "citation-grapher-out"
    assert Path(status["files"]["papers.csv"]).is_file()
    assert "next" not in status
    assert "started in" in err


def test_text_output_is_readable(capsys):
    argv = [item for item in BASE if item != "--json"]
    code, out, _ = call(capsys, *argv)
    assert code == 0
    assert "3 papers match the keywords, besides 1 seed. 1 could not be checked" in out and "3 matched, 1 unchecked, 1 rejected" in out


def test_pause_continue_to_a_second_pause_then_finish(capsys):
    code, status, _ = call(capsys, *BASE, "--pause-at", "2")
    assert (code, status["state"], status["papers_kept"]) == (3, "paused", 2)
    assert status["papers_waiting"] == 2
    assert "continue" in status["next"]
    code, error, _ = call(capsys, "resume", "--json")
    assert code == 2 and "paused" in error["error"]
    code, status, _ = call(capsys, "continue", "--json", "--pause-at", "3")
    assert (code, status["papers_kept"]) == (3, 3)
    code, status, _ = call(capsys, "continue", "--json")
    assert (code, status["state"], status["papers_kept"]) == (0, "completed", 4)


def test_stop_at_a_pause_keeps_the_results(capsys):
    call(capsys, *BASE, "--pause-at", "2")
    code, status, _ = call(capsys, "stop", "--json")
    assert (code, status["state"], status["outcome"], status["papers_kept"]) == (4, "partial", "user_stopped", 2)
    assert "papers.csv" in status["files"]


def test_maximum_gives_the_partial_exit_code(capsys):
    code, status, _ = call(capsys, *BASE, "--max-papers", "3", "--pause-at", "0")
    assert (code, status["outcome"], status["papers_kept"]) == (4, "partial_limit_reached", 3)
    assert any(item["reason"] == "level_paper_capacity" for item in status["incomplete_because"])


def test_expand_adds_the_next_level(capsys):
    call(capsys, *BASE)
    code, status, _ = call(capsys, "expand", "--json", "--level", "2")
    assert (code, status["papers_kept"], status["levels_done"]) == (0, 5, 2)


def test_failed_run_names_the_seed_and_exits_1(capsys):
    argv = [item if item != "W1" else "10.1234/none" for item in BASE]
    code, status, _ = call(capsys, *argv)
    assert (code, status["state"]) == (1, "failed")
    assert status["seed_problems"][0]["input"] == "10.1234/none"


@pytest.mark.parametrize("argv,message", [
    (["run", "--json", "--seeds", "W1", "--keywords", "(a, b", "--from", "2020"], "Missing closing"),
    (["run", "--json", "--seeds", "W1", "--keywords", "a", "--from", "2030", "--to", "2020"], "Minimum year"),
    (["run", "--json", "--seeds", "W1", "--keywords", "a", "--from", "2020", "--max-papers", "0"], "max_papers"),
    (["status", "--json"], "No latest run"),
    (["status", "--json", "--run", "nope"], "No run named"),
])
def test_bad_input_exits_2_and_creates_no_run(capsys, tmp_path, argv, message):
    code, error, _ = call(capsys, *argv)
    assert code == 2 and message in error["error"]
    assert not (tmp_path / "citation-grapher-out").exists()


def test_validate(capsys):
    code, result, _ = call(capsys, "validate", "--json", "(unlearning, attribution) AND (llm NOT vlm)")
    assert code == 0 and result["terms"] == ["unlearning", "attribution", "llm", "vlm"]
    code, result, _ = call(capsys, "validate", "--json", "(a, b AND")
    assert code == 2 and result["position"] == 9


def test_runs_get_separate_folders_and_status_can_list_them(capsys):
    _, first, _ = call(capsys, *BASE)
    _, second, _ = call(capsys, *BASE)
    assert second["run"] == f"{first['run']}-2"
    assert call(capsys, "status", "--json")[1]["run"] == second["run"]
    assert call(capsys, "status", "--json", "--run", first["run"])[1]["run"] == first["run"]
    assert len(call(capsys, "status", "--json", "--all")[1]["runs"]) == 2


SLOW_RUN = """
import sys
import citation_grapher.core.runner as runner_module
from fakes import World
runner_module.OpenAlexClient = World
from citation_grapher.cli import main
sys.exit(main(sys.argv[1:]))
"""


@pytest.mark.parametrize("kill_signal", [signal.SIGKILL, signal.SIGTERM])
def test_killed_run_is_reported_and_resumes(capsys, tmp_path, kill_signal):
    environment = {**os.environ, "FAKE_DELAY": "30", "PYTHONPATH": str(Path(__file__).parent)}
    process = subprocess.Popen(
        [sys.executable, "-c", SLOW_RUN, *BASE], cwd=tmp_path, env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    try:
        assert process.stdout.readline().strip() == "lookup W1"
        status = call(capsys, "status", "--json")[1]
        assert (status["state"], status["seeds"]) == ("running", 1)
        assert call(capsys, "resume", "--json")[0] == 2  # still being worked on
    finally:
        process.send_signal(kill_signal)
        process.wait(timeout=10)
    assert call(capsys, "status", "--json")[1]["state"] == "interrupted"
    code, status, _ = call(capsys, "resume", "--json")
    assert (code, status["state"], status["papers_kept"]) == (0, "completed", 4)
