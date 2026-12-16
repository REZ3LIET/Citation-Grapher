import subprocess
import sys
import textwrap

import pytest
from sqlalchemy import text

from citation_grapher.core import runs
from citation_grapher.core.config import Settings
from citation_grapher.core.store import RunBusy, RunStore, StoreError
from citation_grapher.schemas import RunCreate


def new_run(tmp_path, name):
    store = RunStore(tmp_path / name, create=True)
    with store.sessions() as session:
        runs.create_run(session, name, RunCreate(
            seeds=[name], keyword_expression="graphs", min_year=2020, max_year=2026,
        ), Settings(runs_dir=tmp_path))
    return store


def test_runs_do_not_share_state(tmp_path):
    first, second = new_run(tmp_path, "first"), new_run(tmp_path, "second")
    with first.sessions() as session:
        runs.stop_run(session, first.run(session))
    with RunStore(tmp_path / "second").sessions() as session:
        run = second.run(session)
        assert run.stop_requested is False
        assert runs.summarize(run).config["seeds"] == ["second"]


def test_opening_a_folder_without_a_run_fails_and_creates_nothing(tmp_path):
    with pytest.raises(StoreError, match="No saved run"):
        RunStore(tmp_path / "missing")
    assert not (tmp_path / "missing").exists()


def test_unknown_database_format_is_refused(tmp_path):
    store = new_run(tmp_path, "future")
    with store.engine.begin() as connection:
        connection.execute(text("PRAGMA user_version=99"))
    store.close()
    with pytest.raises(StoreError, match="format 99"):
        RunStore(tmp_path / "future")


def test_second_process_is_refused_until_the_first_one_dies(tmp_path):
    store = new_run(tmp_path, "shared")
    script = textwrap.dedent("""
        import sys, time
        from citation_grapher.core.store import RunStore
        with RunStore(sys.argv[1]).exclusive():
            print("held", flush=True)
            time.sleep(60)
    """)
    holder = subprocess.Popen([sys.executable, "-c", script, str(store.run_dir)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        assert store.busy
        with pytest.raises(RunBusy, match="already being processed"):
            with store.exclusive():
                pass
    finally:
        holder.kill()
        holder.wait()
    assert not store.busy
    with store.exclusive():
        pass
