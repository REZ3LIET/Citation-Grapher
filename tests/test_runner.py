import csv
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import citation_grapher.core.runner as runner_module
from citation_grapher.core import runs
from citation_grapher.core.config import Settings
from citation_grapher.core.runner import DiscoveryRunner
from citation_grapher.core.store import RunStore
from citation_grapher.models import Base, CitationRecord, PaperRecord, RunRecord
from citation_grapher.providers import ProviderRateLimited, Work


def make_work(identifier: str, year: int = 2024) -> Work:
    return Work(
        canonical_id=f"openalex:{identifier}", openalex_id=identifier, doi=None, arxiv_id=None,
        title=f"Paper {identifier}", authors=["Researcher"], year=year, venue="Venue",
        abstract="citation connected literature discovery", url=f"https://openalex.org/{identifier}",
        citation_count=1, referenced_works=[], raw={"id": f"https://openalex.org/{identifier}", "referenced_works": []},
    )


class FakeProvider:
    def __init__(self, *_args, **_kwargs):
        pass

    def close(self):
        pass

    def resolve(self, value, consume):
        consume()
        return make_work("S1" if value == "seed one" else "S2")

    def backward(self, work, _limit, consume):
        consume()
        child = make_work("C1" if work.openalex_id == "S1" else "C2", 2025)
        return [child], {"retrieved": 1, "known_total": 1, "capped": False, "reason": None}

    def forward(self, *_args, **_kwargs):
        raise AssertionError("forward should not be called")


class DisconnectedRegressionProvider:
    def __init__(self, *_args, **_kwargs):
        pass

    def close(self):
        pass

    def resolve(self, value, consume):
        consume()
        if value == "https://aclanthology.org/2025.semeval-1.308/":
            work = make_work("W4417091017", 2025)
            work.canonical_id = "doi:10.48550/arxiv.2504.12996"
            work.doi = "10.48550/arxiv.2504.12996"
            work.title = "SHA256 at SemEval-2025 Task 4: Selective Amnesia -- Constrained Unlearning for Large Language Models via Knowledge Isolation"
            work.authors = ["Saransh Agrawal", "Kuan-Hao Huang"]
            work.citation_count = 0
            work.resolution_method = "conservative_title_author_match:acl_to_openalex"
            return work
        work = make_work("W7154940247", 2026)
        work.canonical_id = "doi:10.48550/arxiv.2604.15847"
        work.doi = "10.48550/arxiv.2604.15847"
        work.title = "CiPO: Counterfactual Unlearning for Large Reasoning Models through Iterative Preference Optimization"
        work.authors = ["Junyi Li", "Yongqiang Chen", "Ningning Ding"]
        work.citation_count = 0
        work.resolution_method = "provider_identifier:arxiv_doi"
        return work

    def backward(self, _work, _limit, _consume):
        return [], {"retrieved": 0, "known_total": 0, "capped": False, "reason": None}

    def forward(self, _work, _min_year, _max_year, _max_pages, _candidate_limit, consume):
        consume()
        return [], {"retrieved": 0, "known_total": 0, "pages": 1, "capped": False, "reason": None}


class IncompleteCitationProvider(DisconnectedRegressionProvider):
    def forward(self, _work, _min_year, _max_year, _max_pages, _candidate_limit, consume):
        consume()
        raise RuntimeError("provider temporarily unavailable")


class PartlyUnresolvedProvider:
    def __init__(self, *_args, **_kwargs):
        pass

    def close(self):
        pass

    def resolve(self, value, consume):
        consume()
        return make_work("ONLY", 2025) if value == "valid seed" else None


class LevelProvider(FakeProvider):
    def backward(self, work, _limit, consume):
        consume()
        children = {"S1": "A1", "S2": "A2", "A1": "B1", "A2": "B2"}
        identifier = children.get(work.openalex_id)
        found = [make_work(identifier, 2025)] if identifier else []
        return found, {
            "retrieved": len(found), "known_total": len(found),
            "capped": False, "reason": None,
        }


class OrderingProvider(FakeProvider):
    calls = []

    def forward(self, work, _min_year, _max_year, _max_pages, _candidate_limit, consume):
        consume()
        self.calls.append(f"forward:{work.openalex_id}")
        return [], {"retrieved": 0, "known_total": 0, "capped": False, "reason": None}

    def backward(self, work, _limit, consume):
        consume()
        self.calls.append(f"backward:{work.openalex_id}")
        return [], {"retrieved": 0, "known_total": 0, "capped": False, "reason": None}


class RateLimitedSeedProvider(OrderingProvider):
    def resolve(self, _value, consume):
        consume()
        raise ProviderRateLimited(3600, daily_budget_exhausted=True)


def test_rate_limited_seed_resolution_uses_arxiv_fallback(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", RateLimitedSeedProvider)
    monkeypatch.setattr(runner_module, "resolve_arxiv", lambda _seed, consume: (
        consume() or {"arxiv_id": "2501.12345", "title": "Fallback paper",
                      "authors": ["Ada"], "year": 2025, "abstract": "Abstract",
                      "url": "https://arxiv.org/abs/2501.12345"}
    ))
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {"seeds": ["https://arxiv.org/abs/2501.12345"], "topics": ["unlearning"],
              "min_year": 2022, "max_year": 2026, "direction": "backward", "depth": 1}
    with sessions() as session:
        session.add(RunRecord(
            id="rate-limited-seed", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()
    DiscoveryRunner(settings, sessions)._execute("rate-limited-seed")
    with sessions() as session:
        run = session.get(RunRecord, "rate-limited-seed")
        assert json.loads(run.counters_json)["resolved_seeds"] == 1
        assert any(item["code"] == "provider_daily_budget" for item in json.loads(run.warnings_json))

def test_one_seed_runs_bfs_and_forward_is_scheduled_first(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", OrderingProvider)
    OrderingProvider.calls = []
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {
        "seeds": ["seed one"], "topics": ["unlearning"],
        "min_year": 2022, "max_year": 2026, "direction": "both", "depth": 1,
    }
    with sessions() as session:
        session.add(RunRecord(
            id="one-seed", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()

    DiscoveryRunner(settings, sessions)._execute("one-seed")

    with sessions() as session:
        run = session.get(RunRecord, "one-seed")
        assert run.phase == "completed"
        assert json.loads(run.counters_json)["resolved_seeds"] == 1
    assert OrderingProvider.calls == ["forward:S1", "backward:S1"]


def test_exact_pause_survives_resume_and_hard_limit_finalizes(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", FakeProvider)
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {"seeds": ["seed one", "seed two"], "topics": ["literature discovery"],
              "min_year": 2020, "max_year": 2026, "direction": "backward", "depth": 1,
              "pause_at": 3, "max_papers": 4}
    with sessions() as session:
        session.add(RunRecord(
            id="durable-run", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()

    first_process = DiscoveryRunner(settings, sessions)
    first_process._execute("durable-run")
    with sessions() as session:
        run = session.get(RunRecord, "durable-run")
        assert run.phase == "awaiting_continue"
        assert session.scalar(select(func.count(PaperRecord.id))) == 3
        checkpoint = json.loads(run.checkpoint_json)
        assert checkpoint["schedule_index"] == 1
        checkpoint["warning_acknowledged"] = True
        run.checkpoint_json = json.dumps(checkpoint)
        run.phase = "scheduling_frontier"
        session.commit()

    restarted_process = DiscoveryRunner(settings, sessions)
    restarted_process._execute("durable-run")
    with sessions() as session:
        run = session.get(RunRecord, "durable-run")
        assert run.phase == "completed_partial"
        assert run.outcome == "partial_limit_reached"
        assert session.scalar(select(func.count(PaperRecord.id))) == 4
    assert (tmp_path / "durable-run" / "papers.csv").is_file()
    assert (tmp_path / "durable-run" / "run_metadata.json").is_file()


def test_exact_reported_seeds_succeed_as_disconnected_components(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", DisconnectedRegressionProvider)
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {
        "seeds": [
            "https://aclanthology.org/2025.semeval-1.308/",
            "https://arxiv.org/abs/2604.15847",
        ],
        "topics": ["unlearning", "causal", "counterfactual"],
        "min_year": 2022, "max_year": 2026, "direction": "both", "depth": 1,
    }
    with sessions() as session:
        session.add(RunRecord(
            id="disconnected-seeds", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()

    DiscoveryRunner(settings, sessions)._execute("disconnected-seeds")

    with sessions() as session:
        run = session.get(RunRecord, "disconnected-seeds")
        papers = session.scalars(select(PaperRecord).where(PaperRecord.run_id == run.id)).all()
        diagnostics = json.loads(run.coverage_json)["seed_diagnostics"]
        assert run.phase == "completed"
        assert run.outcome == "no_citation_candidates"
        assert {paper.canonical_id for paper in papers} == {
            "doi:10.48550/arxiv.2504.12996", "doi:10.48550/arxiv.2604.15847",
        }
        assert all(paper.is_seed for paper in papers)
        assert [item["publication_year"] for item in diagnostics] == [2025, 2026]
        assert all(item["candidates_retrieved"] == 0 for item in diagnostics)
        assert all(item["excluded_by_year"] == 0 for item in diagnostics)
        assert json.loads(run.coverage_json)["highest_completed_level"] == 1
    assert (tmp_path / "disconnected-seeds" / "papers.csv").is_file()
    assert (tmp_path / "disconnected-seeds" / "citations.csv").is_file()


def test_provider_retrieval_failure_preserves_resolved_seeds_and_exports(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", IncompleteCitationProvider)
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {
        "seeds": [
            "https://aclanthology.org/2025.semeval-1.308/",
            "https://arxiv.org/abs/2604.15847",
        ],
        "topics": ["unlearning", "causal", "counterfactual"],
        "min_year": 2022, "max_year": 2026, "direction": "forward", "depth": 1,
    }
    with sessions() as session:
        session.add(RunRecord(
            id="incomplete-provider", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()

    DiscoveryRunner(settings, sessions)._execute("incomplete-provider")

    with sessions() as session:
        run = session.get(RunRecord, "incomplete-provider")
        papers = session.scalars(select(PaperRecord).where(PaperRecord.run_id == run.id)).all()
        assert run.phase == "completed_partial"
        assert run.outcome == "provider_retrieval_incomplete"
        assert len(papers) == 2
        assert all(paper.is_seed for paper in papers)
    assert (tmp_path / "incomplete-provider" / "papers.csv").is_file()


def test_seed_resolution_failure_is_distinct_from_insufficient_resolved_seeds(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", PartlyUnresolvedProvider)
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {
        "seeds": ["unresolved seed"], "topics": ["unlearning"],
        "min_year": 2022, "max_year": 2026, "direction": "both", "depth": 1,
    }
    with sessions() as session:
        session.add(RunRecord(
            id="bad-seeds", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()

    DiscoveryRunner(settings, sessions).execute("bad-seeds")

    with sessions() as session:
        run = session.get(RunRecord, "bad-seeds")
        diagnostics = json.loads(run.coverage_json)["seed_diagnostics"]
        exclusions = json.loads(run.exclusions_json)
        assert run.phase == "failed"
        assert run.outcome == "insufficient_resolved_seeds"
        assert diagnostics[0]["status"] == "seed_resolution_failure"
        assert exclusions[0]["reason"] == "seed_resolution_failure"


def test_requested_levels_are_completed_and_checkpointed_sequentially(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", LevelProvider)
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {
        "seeds": ["seed one", "seed two"], "topics": ["unlearning"],
        "min_year": 2022, "max_year": 2026, "direction": "backward", "depth": 2,
    }
    with sessions() as session:
        session.add(RunRecord(
            id="level-run", phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()

    DiscoveryRunner(settings, sessions)._execute("level-run")

    with sessions() as session:
        run = session.get(RunRecord, "level-run")
        papers = session.scalars(
            select(PaperRecord).where(PaperRecord.run_id == run.id)
        ).all()
        coverage = json.loads(run.coverage_json)
        checkpoint = json.loads(run.checkpoint_json)
        assert run.phase == "completed"
        assert coverage["completed_levels"] == [
            {"level": 1, "retained_papers": 2, "status": "checkpointed"},
            {"level": 2, "retained_papers": 2, "status": "checkpointed"},
        ]
        assert checkpoint["highest_completed_level"] == 2
        assert {paper.depth for paper in papers} == {0, 1, 2}


KEYWORDS = "unlearning AND (llm, large language model) NOT (vlm)"
LONG = " ".join(["filler"] * 25)


def keyword_work(identifier: str, abstract: str | None) -> Work:
    work = make_work(identifier, 2025)
    work.title = f"Study {identifier}"
    work.abstract = abstract
    return work


def relevant(identifier: str) -> Work:
    return keyword_work(identifier, f"Machine unlearning for large language models. {LONG}")


def off_topic(identifier: str) -> Work:
    return keyword_work(identifier, f"Protein folding with diffusion models. {LONG}")


class KeywordMixProvider(FakeProvider):
    def backward(self, work, _limit, consume):
        consume()
        if work.openalex_id != "S1":
            return [], {"retrieved": 0, "known_total": 0, "capped": False, "reason": None}
        found = [
            relevant("REL"),
            off_topic("OFF"),
            keyword_work("VLM", f"Unlearning for LLM and VLM agents. {LONG}"),
            keyword_work("UNK", None),
        ]
        return found, {"retrieved": len(found), "known_total": len(found), "capped": False, "reason": None}


def run_keyword_mix(monkeypatch, tmp_path, run_id, provider=KeywordMixProvider, seeds=("seed one",),
                    **config_overrides):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runner_module, "OpenAlexClient", provider)
    settings = Settings(runs_dir=tmp_path, max_provider_requests_per_run=20)
    config = {
        "seeds": list(seeds), "keyword_expression": KEYWORDS,
        "min_year": 2020, "max_year": 2026, "direction": "backward", "depth": 1,
        **config_overrides,
    }
    config = {key: value for key, value in config.items() if value is not None}
    with sessions() as session:
        session.add(RunRecord(
            id=run_id, phase="created", config_json=json.dumps(config),
            counters_json='{"provider_requests":0}', warnings_json="[]", exclusions_json="[]",
            checkpoint_json="{}", coverage_json='{"retrieval_complete":true}',
        ))
        session.commit()
    return sessions, settings


def statuses(session) -> dict[str, str]:
    return {paper.canonical_id: paper.classification_status for paper in session.scalars(select(PaperRecord))}


def test_keyword_filter_drops_mismatches_and_keeps_seeds_and_unchecked(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "keywords")
    DiscoveryRunner(settings, sessions)._execute("keywords")
    with sessions() as session:
        run = session.get(RunRecord, "keywords")
        assert run.phase == "completed"
        # The seed does not mention the keywords but is always kept.
        assert statuses(session) == {
            "openalex:S1": "seed", "openalex:REL": "matched", "openalex:UNK": "unchecked",
        }
        cited = set(session.scalars(select(CitationRecord.cited_paper_id)).all())
        assert cited == {"openalex:REL", "openalex:UNK"}
        exclusions = [item for item in json.loads(run.exclusions_json) if item["reason"] == "keyword_mismatch"]
        assert exclusions == [
            {"reason": "keyword_mismatch", "value": "openalex:OFF", "level": 1},
            {"reason": "keyword_mismatch", "value": "openalex:VLM", "level": 1},
        ]
        assert json.loads(run.counters_json)["keyword_excluded"] == 2
        coverage = json.loads(run.coverage_json)
        summary = coverage["keyword_filter"]
        assert summary["expression"] == KEYWORDS
        assert summary["levels"] == [{"level": 1, "checked": 4, "matched": 1, "rejected": 2, "unchecked": 1}]
        assert summary["retained_by_status"] == {"matched": 1, "unchecked": 1, "seed": 1, "rejected": 0}
        assert coverage["seed_diagnostics"][0]["excluded_by_keyword"] == 2
        rel = session.scalar(select(PaperRecord).where(PaperRecord.canonical_id == "openalex:REL"))
        assert json.loads(rel.topics_json) == ["unlearning", "large language model"]
        assert json.loads(rel.relevance_scores_json) == {"unlearning": 1.0, "llm": 0.0, "large language model": 1.0, "vlm": 0.0}


class CrowdedProvider(FakeProvider):
    """Six off-topic papers arrive before two relevant ones."""

    def backward(self, work, _limit, consume):
        consume()
        if work.openalex_id != "S1":
            return [], {"retrieved": 0, "known_total": 0, "capped": False, "reason": None}
        found = [off_topic(f"OFF{index}") for index in range(6)] + [relevant("REL1"), relevant("REL2")]
        return found, {"retrieved": len(found), "known_total": len(found), "capped": False, "reason": None}


def test_mismatches_do_not_use_level_capacity_or_paper_limits(monkeypatch, tmp_path):
    # Without the filter, 8 candidates would hit the 4-candidate level capacity and the 4-paper pause.
    sessions, settings = run_keyword_mix(
        monkeypatch, tmp_path, "crowded", provider=CrowdedProvider,
        pause_at=4, max_papers=5,
    )
    DiscoveryRunner(settings, sessions)._execute("crowded")
    with sessions() as session:
        run = session.get(RunRecord, "crowded")
        assert run.phase == "completed"
        assert set(statuses(session)) == {"openalex:S1", "openalex:REL1", "openalex:REL2"}
        coverage = json.loads(run.coverage_json)
        assert coverage["retrieval_complete"] is True
        assert not any(item["reason"] == "level_paper_capacity" for item in coverage.get("limitations", []))
        assert json.loads(run.counters_json)["keyword_excluded"] == 6


def test_unfiltered_baseline_would_hit_the_pause(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(
        monkeypatch, tmp_path, "crowded-legacy", provider=CrowdedProvider, keyword_expression=None,
        pause_at=4, max_papers=5,
    )
    DiscoveryRunner(settings, sessions)._execute("crowded-legacy")
    with sessions() as session:
        assert session.get(RunRecord, "crowded-legacy").phase == "awaiting_continue"


def test_legacy_config_without_keywords_runs_unfiltered(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "legacy", keyword_expression=None,
                                         topics=["unlearning"])
    DiscoveryRunner(settings, sessions)._execute("legacy")
    with sessions() as session:
        run = session.get(RunRecord, "legacy")
        assert run.phase == "completed"
        assert set(statuses(session).values()) == {"unfiltered"}
        assert len(statuses(session)) == 5
        assert "keyword_filter" not in json.loads(run.coverage_json)
        assert "keyword_excluded" not in json.loads(run.counters_json)


class ProcessCrash(BaseException):
    """Escapes the runner's provider error handling, like a killed process."""


class SharedOffTopicProvider(FakeProvider):
    """Both seeds cite the same off-topic paper; the second retrieval crashes once."""

    crashed = False

    def backward(self, work, _limit, consume):
        consume()
        if work.openalex_id == "S2" and not SharedOffTopicProvider.crashed:
            SharedOffTopicProvider.crashed = True
            raise ProcessCrash()
        found = [off_topic("SHARED"), relevant(f"REL{work.openalex_id}")]
        return found, {"retrieved": 2, "known_total": 2, "capped": False, "reason": None}


def test_restart_mid_collection_does_not_duplicate_keyword_exclusions(monkeypatch, tmp_path):
    SharedOffTopicProvider.crashed = False
    sessions, settings = run_keyword_mix(
        monkeypatch, tmp_path, "restart", provider=SharedOffTopicProvider, seeds=("seed one", "seed two"),
    )
    try:
        DiscoveryRunner(settings, sessions)._execute("restart")
    except ProcessCrash:
        pass
    else:
        raise AssertionError("the first process should crash during the second retrieval")
    DiscoveryRunner(settings, sessions)._execute("restart")
    with sessions() as session:
        run = session.get(RunRecord, "restart")
        assert run.phase == "completed"
        exclusions = [item for item in json.loads(run.exclusions_json) if item["reason"] == "keyword_mismatch"]
        assert exclusions == [{"reason": "keyword_mismatch", "value": "openalex:SHARED", "level": 1}]
        assert json.loads(run.counters_json)["keyword_excluded"] == 1
        assert set(statuses(session)) == {"openalex:S1", "openalex:S2", "openalex:RELS1", "openalex:RELS2"}
        level = json.loads(run.coverage_json)["keyword_filter"]["levels"][0]
        assert level == {"level": 1, "checked": 3, "matched": 2, "rejected": 1, "unchecked": 0}


def test_keyword_run_exports_keyword_fields(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "export-keywords")
    DiscoveryRunner(settings, sessions)._execute("export-keywords")
    run_dir = tmp_path / "export-keywords"
    metadata = json.loads((run_dir / "run_metadata.json").read_text())
    assert metadata["coverage"]["keyword_filter"]["expression"] == KEYWORDS
    rows = {row["paper_id"]: row for row in csv.DictReader((run_dir / "papers.csv").open())}
    assert rows["openalex:REL"]["classification_status"] == "matched"
    assert json.loads(rows["openalex:REL"]["topics"]) == ["unlearning", "large language model"]
    assert rows["openalex:UNK"]["classification_status"] == "unchecked"


class ManyProvider(FakeProvider):
    """Five relevant papers and three off-topic ones, off-topic first."""

    def backward(self, work, _limit, consume):
        consume()
        if not work.openalex_id.startswith("S"):
            return [], {"retrieved": 0, "known_total": 0, "capped": False, "reason": None}
        found = [off_topic(f"OFF{index}") for index in range(3)] + [relevant(f"REL{index}") for index in range(5)]
        return found, {"retrieved": 8, "known_total": 8, "capped": False, "reason": None}


def paper_count(session) -> int:
    return session.scalar(select(func.count(PaperRecord.id)))


def test_custom_pause_counts_only_retained_papers_and_can_be_set_again(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "pause", provider=ManyProvider, pause_at=3)
    runner = DiscoveryRunner(settings, sessions)
    runner.execute("pause")
    with sessions() as session:
        run = session.get(RunRecord, "pause")
        # One seed and two matches; the three rejected papers were seen first and do not count.
        assert (run.phase, paper_count(session)) == ("awaiting_continue", 3)
        assert "Paused at 3 relevant papers" in json.loads(run.warnings_json)[-1]["message"]
        with pytest.raises(runs.RunStateError, match="already has 3 papers"):
            runs.continue_run(session, run, 3)
        runs.continue_run(session, run, 5)
    runner.execute("pause")
    with sessions() as session:
        run = session.get(RunRecord, "pause")
        assert (run.phase, paper_count(session)) == ("awaiting_continue", 5)
        runs.continue_run(session, run)
    runner.execute("pause")
    with sessions() as session:
        assert (session.get(RunRecord, "pause").phase, paper_count(session)) == ("completed", 6)


def test_pause_zero_never_pauses(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "no-pause", provider=ManyProvider, pause_at=0)
    DiscoveryRunner(settings, sessions).execute("no-pause")
    with sessions() as session:
        assert (session.get(RunRecord, "no-pause").phase, paper_count(session)) == ("completed", 6)


def test_run_that_ends_exactly_at_the_pause_does_not_ask(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "exact", provider=ManyProvider, pause_at=6)
    DiscoveryRunner(settings, sessions).execute("exact")
    with sessions() as session:
        assert session.get(RunRecord, "exact").phase == "completed"


def test_more_seeds_than_the_limit_still_pauses_before_the_first_new_paper(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(
        monkeypatch, tmp_path, "many-seeds", provider=ManyProvider, seeds=("seed one", "seed two"), pause_at=1,
    )
    DiscoveryRunner(settings, sessions).execute("many-seeds")
    with sessions() as session:
        assert (session.get(RunRecord, "many-seeds").phase, paper_count(session)) == ("awaiting_continue", 2)


def test_custom_maximum_ends_the_run_as_partial(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(
        monkeypatch, tmp_path, "max", provider=ManyProvider, pause_at=0, max_papers=4,
    )
    DiscoveryRunner(settings, sessions).execute("max")
    with sessions() as session:
        run = session.get(RunRecord, "max")
        assert (run.phase, run.outcome, paper_count(session)) == ("completed_partial", "partial_limit_reached", 4)


def test_stop_from_another_session_is_noticed_between_lookups(monkeypatch, tmp_path):
    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "stop", seeds=("seed one", "seed two"))
    calls = []

    class StoppedDuringFirstLookup(KeywordMixProvider):
        def backward(self, work, limit, consume):
            calls.append(work.openalex_id)
            result = super().backward(work, limit, consume)
            with other_process() as session:
                runs.stop_run(session, session.get(RunRecord, "stop"))
            return result

    # A file database, so the stop arrives through a second connection as it would from another process.
    store = RunStore(tmp_path / "stop", create=True)
    other_process = RunStore(tmp_path / "stop").sessions
    with sessions() as source, store.sessions() as target:
        run = source.get(RunRecord, "stop")
        target.add(RunRecord(**{
            column.name: getattr(run, column.name) for column in RunRecord.__table__.columns
        }))
        target.commit()
    monkeypatch.setattr(runner_module, "OpenAlexClient", StoppedDuringFirstLookup)
    DiscoveryRunner(settings, store.sessions).execute("stop")
    with store.sessions() as session:
        run = session.get(RunRecord, "stop")
        assert (run.phase, run.outcome) == ("completed_partial", "user_stopped")
    assert calls == ["S1"]


def test_fallback_after_a_failed_lookup_is_reported(monkeypatch, tmp_path):
    class FallbackProvider(KeywordMixProvider):
        def backward(self, work, limit, consume):
            found, report = super().backward(work, limit, consume)
            return found, {**report, "provider": "semantic_scholar", "fallback_from": "openalex",
                           "provider_attempts": [{"provider": "openalex", "failed": True, "reason": "HTTPStatusError"}]}

    sessions, settings = run_keyword_mix(monkeypatch, tmp_path, "fallback", provider=FallbackProvider)
    DiscoveryRunner(settings, sessions).execute("fallback")
    with sessions() as session:
        run = session.get(RunRecord, "fallback")
        assert run.phase == "completed_partial"
        assert json.loads(run.coverage_json)["limitations"][0]["reason"] == "provider_fallback"
