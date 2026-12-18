from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date

from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError

from .config import Settings
from ..discovery.combine import citing, citing_from_both
from ..discovery.scheduler import Candidate, in_order
from ..discovery.versions import KnownPapers, merge_version
from ..exports import export_run
from ..models import CitationRecord, PaperRecord, RejectedAbstract, RunRecord
from ..providers import OpenAlexClient, ProviderBudgetExceeded, ProviderRateLimited, Work
from ..providers.arxiv import arxiv_work, resolve_arxiv
from ..providers.cache import AnswerCache
from ..providers.openalex import SEMANTIC_SCHOLAR_BATCH, normalized_text
from ..providers.publication import is_preprint_doi, publication
from ..topics import KeywordExpression, parse_expression
from ..topics.keywords import usable_abstract

BATCH_FROM = 5  # single ID lookups are free at OpenAlex, so a batch only pays off in time


class RunFailure(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def loads(value: str, default):
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def work_from_paper(paper: PaperRecord) -> Work:
    raw = loads(paper.raw_json, {})
    return Work(
        canonical_id=paper.canonical_id,
        openalex_id=paper.openalex_id,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        title=paper.title,
        authors=loads(paper.authors_json, []),
        year=paper.year,
        venue=paper.venue,
        abstract=paper.abstract,
        url=paper.url,
        citation_count=paper.provider_citation_count,
        referenced_works=[item.rsplit("/", 1)[-1] for item in raw.get("referenced_works", [])],
        raw=raw,
    )


class DiscoveryRunner:
    """Carries out one run. The caller holds the run's lock (see store.RunStore.exclusive)."""

    def __init__(self, settings: Settings, sessions, on_progress: Callable[[RunRecord], None] | None = None):
        self.settings = settings
        self.sessions = sessions
        self.on_progress = on_progress or (lambda _run: None)
        self.cache: AnswerCache | None = None

    def _limits(self, config: dict) -> tuple[int, int]:
        """The run's own pause and maximum, both in retained papers. A pause of 0 means never."""
        return (
            int(config.get("pause_at", self.settings.default_pause_at)),
            int(config.get("max_papers", self.settings.default_max_papers)),
        )

    @staticmethod
    def _keyword_expression(config: dict) -> KeywordExpression | None:
        # Runs created before keyword filtering have no expression and run unfiltered.
        text = config.get("keyword_expression")
        return parse_expression(text) if text else None

    @staticmethod
    def _keyword_coverage(coverage: dict, expression: KeywordExpression) -> dict:
        return coverage.setdefault("keyword_filter", {
            "expression": expression.source,
            "explanation": expression.explain(),
            "terms": expression.terms,
            "fields": "title+abstract",
            "levels": [],
        })

    def _record_keyword_level(self, run: RunRecord, expression: KeywordExpression, level: int, delta: dict) -> None:
        coverage = loads(run.coverage_json, {})
        summary = self._keyword_coverage(coverage, expression)
        entry = next((item for item in summary["levels"] if item.get("level") == level), None)
        if entry is None:
            entry = {"level": level, "checked": 0, "matched": 0, "rejected": 0, "unchecked": 0, "found_again": 0,
                     "versions_merged": 0}
            summary["levels"].append(entry)
        for key, value in delta.items():
            entry[key] = int(entry.get(key) or 0) + value
        run.coverage_json = dumps(coverage)

    def execute(self, run_id: str) -> None:
        """Work on the run until it finishes, pauses or fails. Failures are saved, not raised."""
        try:
            self._execute(run_id)
        except Exception as exc:
            with self.sessions() as session:
                run = session.get(RunRecord, run_id)
                if run:
                    run.error = str(exc) if isinstance(exc, RunFailure) else f"{type(exc).__name__}: {exc}"
                    retained = session.scalar(
                        select(func.count(PaperRecord.id)).where(PaperRecord.run_id == run_id)
                    ) or 0
                    if not isinstance(exc, RunFailure) and retained:
                        coverage = loads(run.coverage_json, {})
                        coverage["retrieval_complete"] = False
                        coverage.setdefault("limitations", []).append({
                            "reason": "level_processing_error",
                            "level": loads(run.checkpoint_json, {}).get("depth", 0) + 1,
                            "error_type": type(exc).__name__,
                        })
                        run.coverage_json = dumps(coverage)
                        counters = loads(run.counters_json, {})
                        counters["papers"] = retained
                        counters["citations"] = session.scalar(
                            select(func.count(CitationRecord.id)).where(CitationRecord.run_id == run_id)
                        ) or 0
                        counters["discovered_papers"] = session.scalar(
                            select(func.count(PaperRecord.id)).where(
                                PaperRecord.run_id == run_id, PaperRecord.is_seed.is_(False)
                            )
                        ) or 0
                        run.counters_json = dumps(counters)
                        run.phase = "completed_partial"
                        run.outcome = "level_processing_error"
                        session.commit()
                        try:
                            export_run(session, run, self.settings.runs_dir)
                        except Exception as export_exc:
                            run.error += f"; partial export failed: {type(export_exc).__name__}: {export_exc}"
                            session.commit()
                    else:
                        run.phase = "failed"
                        run.outcome = exc.code if isinstance(exc, RunFailure) else "failed"
                        session.commit()

    def _consume_request(self, session, run: RunRecord) -> None:
        counters = loads(run.counters_json, {})
        used = counters.get("provider_requests", 0)
        if used >= self.settings.max_provider_requests_per_run:
            raise ProviderBudgetExceeded("Run-wide provider request budget reached")
        counters["provider_requests"] = used + 1
        run.counters_json = dumps(counters)
        session.commit()  # request budget is durable before network activity

    @staticmethod
    def _count_reused(session, run: RunRecord, saved_at: float) -> None:
        counters = loads(run.counters_json, {})
        counters["answers_reused"] = counters.get("answers_reused", 0) + 1
        counters["oldest_answer"] = min(saved_at, counters.get("oldest_answer", saved_at))
        run.counters_json = dumps(counters)
        session.commit()

    @staticmethod
    def _set_level_progress(run: RunRecord, level: int, done: int, total: int) -> None:
        """Record how many lookups of the current level are done, for the time estimate."""
        counters = loads(run.counters_json, {})
        counters["level_progress"] = {"level": level, "done": done, "total": total}
        run.counters_json = dumps(counters)

    @staticmethod
    def _add_warning(run: RunRecord, code: str, message: str, **details) -> None:
        warnings = loads(run.warnings_json, [])
        warnings.append({"code": code, "message": message, **details})
        run.warnings_json = dumps(warnings)

    @staticmethod
    def _add_exclusion(run: RunRecord, reason: str, value: str, **details) -> None:
        exclusions = loads(run.exclusions_json, [])
        exclusions.append({"reason": reason, "value": value, **details})
        run.exclusions_json = dumps(exclusions)

    @staticmethod
    def _exclude(excluded: dict, reason: str, work: Work, level: int, parent: str, direction: str,
                 missing: list[int] | None = None) -> None:
        """Remember a paper that was left out, and every paper that led to it, so that people can review it."""
        entry = excluded.setdefault((reason, work.canonical_id), {
            "reason": reason, "value": work.canonical_id, "level": level, "title": work.title,
            "authors": work.authors[:5], "year": work.year, "url": work.url,
            "citation_count": work.citation_count, "links": [],
        })
        if missing is not None:
            entry["missing"] = missing  # numbers of the keyword groups, see KeywordExpression.missing_groups
        link = [parent, direction]
        if link not in entry.setdefault("links", []):
            entry["links"].append(link)

    @staticmethod
    def _save_rejected_abstracts(session, works: list[Work]) -> None:
        rows = {work.canonical_id: work.abstract for work in works if work.abstract}
        if rows:
            session.execute(insert(RejectedAbstract).prefix_with("OR IGNORE"),
                            [{"canonical_id": key, "abstract": abstract} for key, abstract in rows.items()])

    def _mark_incomplete(self, run: RunRecord, reason: str, **details) -> None:
        coverage = loads(run.coverage_json, {})
        coverage["retrieval_complete"] = False
        coverage.setdefault("limitations", []).append({"reason": reason, **details})
        run.coverage_json = dumps(coverage)

    @staticmethod
    def _record_retrieval(run: RunRecord, report: dict) -> None:
        coverage = loads(run.coverage_json, {})
        coverage.setdefault("retrieval_attempts", []).append(report)
        counts = coverage.setdefault("candidate_counts", {"forward": 0, "backward": 0})
        direction = report.get("direction")
        if direction in counts:
            counts[direction] += int(report.get("retrieved") or 0)
        run.coverage_json = dumps(coverage)

    @staticmethod
    def _publish_seed_diagnostics(run: RunRecord, seed_results: list[dict]) -> None:
        coverage = loads(run.coverage_json, {})
        coverage["seed_diagnostics"] = seed_results
        run.coverage_json = dumps(coverage)

    def _store_paper(
        self,
        session,
        run_id: str,
        work: Work,
        *,
        is_seed: bool,
        depth: int,
        provenance: dict,
    ) -> PaperRecord:
        existing = session.scalar(
            select(PaperRecord).where(
                PaperRecord.run_id == run_id, PaperRecord.canonical_id == work.canonical_id
            )
        )
        if existing:
            current = loads(existing.provenance_json, {})
            current_frontiers = set(current.get("frontiers", []))
            current_frontiers.update(provenance.get("frontiers", []))
            current["frontiers"] = sorted(current_frontiers)
            current.setdefault("directions", [])
            current["directions"] = sorted(
                set(current["directions"]) | set(provenance.get("directions", []))
            )
            existing.provenance_json = dumps(current)
            existing.is_seed = existing.is_seed or is_seed
            existing.depth = min(existing.depth, depth)
            return existing
        compact_raw = {
            "referenced_works": work.referenced_works,
            **{
                key: work.raw[key]
                for key in (
                    "bibliography_evidence", "seed_source", "provider", "anthology_id",
                    "resolution_status", "merged_versions", "publication",
                )
                if key in work.raw
            },
        }
        paper = PaperRecord(
            run_id=run_id,
            canonical_id=work.canonical_id,
            openalex_id=work.openalex_id,
            doi=work.doi,
            arxiv_id=work.arxiv_id,
            title=work.title,
            authors_json=dumps(work.authors),
            year=work.year,
            venue=work.venue,
            abstract=work.abstract,
            url=work.url,
            is_seed=is_seed,
            depth=depth,
            provider_citation_count=work.citation_count,
            provenance_json=dumps(provenance),
            raw_json=dumps(compact_raw),
        )
        session.add(paper)
        session.flush()
        return paper

    @staticmethod
    def _include_unchecked(config: dict) -> bool:
        # Runs of older versions have no such choice and kept these papers.
        return bool(config.get("include_unchecked", True))

    @staticmethod
    def _add_version(paper: PaperRecord, other: Work) -> None:
        """Merge another version into a paper that is already in the graph."""
        work = work_from_paper(paper)
        if not merge_version(work, other):
            return
        paper.openalex_id, paper.doi, paper.arxiv_id = work.openalex_id, work.doi, work.arxiv_id
        paper.url, paper.venue, paper.provider_citation_count = work.url, work.venue, work.citation_count
        paper.raw_json = dumps({**work.raw, "referenced_works": work.referenced_works})

    @staticmethod
    def _stored_papers(session, run_id: str) -> dict[str, PaperRecord]:
        return {paper.canonical_id: paper for paper in session.scalars(
            select(PaperRecord).where(PaperRecord.run_id == run_id).order_by(PaperRecord.id))}

    def _resolve_seeds(self, session, run: RunRecord, provider: OpenAlexClient) -> dict:
        config = loads(run.config_json, {})
        checkpoint = loads(run.checkpoint_json, {})
        seed_results = checkpoint.setdefault("seed_results", [])
        start_index = checkpoint.get("seed_index", 0)
        run.phase = "resolving"
        session.commit()
        waiting = config["seeds"][start_index:]
        together = (provider.resolve_many(waiting, lambda: self._consume_request(session, run))
                    if len(waiting) >= BATCH_FROM else {})
        for index in range(start_index, len(config["seeds"])):
            seed = config["seeds"][index]
            work = None
            error = None
            try:
                work = together.get(seed) or provider.resolve(seed, lambda: self._consume_request(session, run))
            except ProviderBudgetExceeded:
                raise
            except ProviderRateLimited as exc:
                reason = "provider_daily_budget" if exc.daily_budget_exhausted else "provider_rate_limited"
                error = str(exc)
                self._mark_incomplete(
                    run, reason, seed=seed, retry_after_seconds=exc.retry_after_seconds,
                )
                self._add_warning(
                    run, reason,
                    "The provider's keyless request allowance is temporarily unavailable; retained results remain valid.",
                    seed=seed, retry_after_seconds=exc.retry_after_seconds,
                )
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            if work is None:
                try:
                    fallback = resolve_arxiv(seed, lambda: self._consume_request(session, run), cache=self.cache)
                    if fallback:
                        work = arxiv_work(fallback, "provider_identifier:arxiv_api")
                        error = None
                except ProviderBudgetExceeded:
                    raise
                except Exception as exc:
                    prefix = f"{error}; " if error else ""
                    error = f"{prefix}arXiv fallback: {type(exc).__name__}: {exc}"
            result = {
                "input": seed, "resolved": False, "status": "seed_resolution_failure",
                "canonical_id": None, "resolution_method": None, "publication_year": None,
                "reference_count": None, "citing_paper_count": None,
                "candidates_retrieved": 0, "excluded_by_year": 0, "error": error,
            }
            if work is None:
                self._add_exclusion(run, "seed_resolution_failure", seed, error=error)
            elif work.year is None:
                self._add_exclusion(run, "missing_year", seed, title=work.title)
                result.update({
                    "status": "missing_publication_year", "canonical_id": work.canonical_id,
                    "resolution_method": work.resolution_method,
                    "reference_count": len(work.referenced_works),
                    "citing_paper_count": work.citation_count,
                })
            else:  # the years limit the papers that are found, not the seeds
                provider_name = (
                    "openalex" if work.openalex_id else
                    "acl_anthology" if work.canonical_id.startswith("acl:") else
                    "arxiv"
                )
                stored, known = self._stored_papers(session, run.id), KnownPapers()
                for paper in stored.values():
                    known.add(work_from_paper(paper))
                same = known.find(work)
                if same and same != work.canonical_id:  # two versions of one paper were given as seeds
                    self._add_version(stored[same], work)
                    work.canonical_id = same
                self._store_paper(
                    session, run.id, work, is_seed=True, depth=0,
                    provenance={"providers": [provider_name],
                                "frontiers": [work.canonical_id], "directions": ["seed"],
                                "seed_input": seed},
                )
                result.update({
                    "resolved": True, "status": "resolved", "canonical_id": work.canonical_id,
                    "resolution_method": work.resolution_method or (
                        "provider_identifier:openalex" if work.openalex_id else "provider_identifier"
                    ),
                    "publication_year": work.year,
                    "reference_count": len(work.referenced_works),
                    "citing_paper_count": work.citation_count, "error": None,
                })
            seed_results.append(result)
            checkpoint["seed_index"] = index + 1
            checkpoint["seed_results"] = seed_results
            run.checkpoint_json = dumps(checkpoint)
            self._publish_seed_diagnostics(run, seed_results)
            session.commit()
            self.on_progress(run)
        resolved = [item["canonical_id"] for item in seed_results if item.get("resolved")]
        if len(set(resolved)) < 1:
            raise RunFailure(
                "insufficient_resolved_seeds",
                "None of the seeds could be found with a publication year.",
            )
        checkpoint.update({
            "seed_order": list(dict.fromkeys(resolved)),
            "depth": 0,
            "frontier": list(dict.fromkeys(resolved)),
            "parent_index": 0,
            "direction_index": 0,
            "operation_index": 0,
            # The starting papers' references come first, so that the maximum cannot cut them off.
            "retrieval_order": "cited_first",
            "candidates": {},
            "retrievals": [],
            "stage": "collecting",
        })
        run.checkpoint_json = dumps(checkpoint)
        counters = loads(run.counters_json, {})
        counters.update({"input_seeds": len(config["seeds"]), "resolved_seeds": len(set(resolved)),
                         "papers_by_depth": {"0": len(set(resolved))}})
        run.counters_json = dumps(counters)
        session.commit()
        return checkpoint

    def _candidate_from_work(self, work: Work, parent: PaperRecord, direction: str) -> Candidate:
        provenance = loads(parent.provenance_json, {})
        databases = set(work.raw.get("reported_by") or [
            work.raw.get("provider") or ("openalex" if work.openalex_id else "unknown")])
        return Candidate(
            work=work,
            parents={parent.canonical_id},
            directions={direction},
            links={(parent.canonical_id, direction)},
            frontiers=set(provenance.get("frontiers", [])),
            providers=databases,
            sources={(parent.canonical_id, direction): set(databases)},
        )

    def _take_abstract(self, expression, work: Work, other: Work, waiting: set[str], counts: dict) -> int:
        """A paper without a usable abstract takes the one of another version, if that one matches.

        Returns 1 if the paper is a relevant one because of that, otherwise 0.
        """
        if work.canonical_id not in waiting or not self._usable(other) or expression.match(
                other.title, other.abstract, self.settings.keyword_min_abstract_words).status != "matched":
            return 0
        work.abstract = other.abstract
        waiting.discard(work.canonical_id)
        counts["unchecked"] -= 1
        counts["matched"] += 1
        return 1

    def _usable(self, work: Work) -> bool:
        return usable_abstract(work.abstract, self.settings.keyword_min_abstract_words)

    def _look_up_abstracts(self, session, run: RunRecord, provider, checkpoint: dict, candidates: dict[str, Candidate]) -> None:
        """Ask arXiv, then Semantic Scholar, for the abstracts that are missing. Saved after every answer."""
        level = checkpoint["depth"] + 1
        batch_sizes = {"arxiv": 100, "semantic_scholar": SEMANTIC_SCHOLAR_BATCH}
        progress = checkpoint.setdefault("abstracts", {"source": "arxiv", "asked": [], "unanswered": []})
        while progress["source"]:
            source = progress["source"]
            asked = set(progress["asked"])
            todo = {}
            for key in checkpoint["waiting"]:
                work = candidates[key].work
                identifier = work.arxiv_id and (work.arxiv_id.lower() if source == "arxiv" else f"ARXIV:{work.arxiv_id}")
                if source == "semantic_scholar" and not identifier and work.doi:
                    identifier = f"DOI:{work.doi}"
                if identifier and key not in asked and not self._usable(work):
                    todo[key] = identifier
            session.refresh(run)
            if run.stop_requested:
                return
            if not todo:
                progress.update({"source": "semantic_scholar" if source == "arxiv" else None, "asked": []})
                continue
            batch = dict(list(todo.items())[:batch_sizes[source]])
            ask = provider.arxiv_papers if source == "arxiv" else provider.semantic_scholar_papers
            try:
                found = ask(list(batch.values()), lambda: self._consume_request(session, run))
                unanswered = set(progress["unanswered"]) - set(batch)
            except Exception:  # whatever went wrong, the search can do without these abstracts, and says so
                found, unanswered = {}, set(progress["unanswered"]) | set(batch)
            for key, identifier in batch.items():
                answer = found.get(identifier) or {}
                if answer.get("abstract") and self._same_title(candidates[key].work.title, answer.get("title")):
                    work = candidates[key].work
                    if len(answer["abstract"]) > len(work.abstract or ""):
                        work.abstract = answer["abstract"]
            progress.update({"asked": [*progress["asked"], *batch], "unanswered": sorted(unanswered)})
            checkpoint["candidates"] = {key: value.to_checkpoint() for key, value in candidates.items()}
            run.checkpoint_json = dumps(checkpoint)
            session.commit()
        left = [key for key in progress["unanswered"] if not self._usable(candidates[key].work)]
        if left:
            self._mark_incomplete(run, "abstracts_not_looked_up", level=level, papers=len(left))

    @staticmethod
    def _same_title(own: str, other: str | None) -> bool:
        """A wrong ID must not bring the abstract of another paper. Titles may differ a little."""
        first, second = (set(normalized_text(title or "").split()) for title in (own, other))
        return bool(first and second) and len(first & second) * 2 >= min(len(first), len(second))

    def _judge_waiting(self, session, run: RunRecord, config: dict, checkpoint: dict, expression, candidates: dict[str, Candidate],
                       excluded: dict) -> None:
        """Decide about the papers that had no usable abstract: by the abstract found, or else by the title."""
        level = checkpoint["depth"] + 1
        delta = {"matched": 0, "rejected": 0, "unchecked": 0}
        rejected: list[Work] = []
        for key in checkpoint.pop("waiting", []):
            candidate = candidates[key]
            work = candidate.work
            status = expression.match(work.title, work.abstract, self.settings.keyword_min_abstract_words).status
            if status == "unchecked" and expression.matches_title(work.title):
                status = "matched"
            if status != "unchecked":
                delta["unchecked"] -= 1
                delta[status] += 1
            if status == "matched" or (status == "unchecked" and self._include_unchecked(config)):
                continue
            missing = expression.missing_groups(work.title, work.abstract) if status == "rejected" else None
            for parent, direction in sorted(candidate.links):
                self._exclude(excluded, "keyword_mismatch" if status == "rejected" else "no_abstract", work, level,
                              parent, direction, missing)
            if status == "rejected":
                rejected.append(work)
            del candidates[key]
        checkpoint.pop("abstracts", None)
        self._save_rejected_abstracts(session, rejected)
        self._record_keyword_level(run, expression, level, delta)
        counters = loads(run.counters_json, {})
        counters["keyword_excluded"] = int(counters.get("keyword_excluded") or 0) + delta["rejected"]
        run.counters_json = dumps(counters)
        run.exclusions_json = dumps(list(excluded.values()))

    def _collect_frontier(self, session, run: RunRecord, provider: OpenAlexClient, checkpoint: dict) -> dict:
        config = loads(run.config_json, {})
        _pause_at, max_papers = self._limits(config)
        depth = checkpoint["depth"]
        frontier = checkpoint["frontier"]
        # Beyond level 1, run cheap forward lookups across the whole frontier before expensive
        # bibliography resolution so backward work cannot starve every forward query.
        directions = ["forward", "backward"] if config["direction"] == "both" else [config["direction"]]
        candidates = {
            key: Candidate.from_checkpoint(value)
            for key, value in checkpoint.get("candidates", {}).items()
        }
        # Papers already in the graph (seeds and earlier levels). Finding one again adds citations
        # but no paper, so it is neither checked nor counted toward a limit.
        stored = self._stored_papers(session, run.id)
        known = KnownPapers()
        for work in [*(work_from_paper(paper) for paper in stored.values()),
                     *(candidate.work for key, candidate in candidates.items() if key not in stored)]:
            known.add(work)
        retained_count = len(stored)
        level_candidate_limit = min(
            self.settings.max_pending_candidates_per_depth,
            max(0, max_papers - retained_count),
        )

        waiting = set(checkpoint.get("waiting", []))  # no usable abstract yet; decided at the end of the level
        new_candidates = sum(key not in stored and key not in waiting for key in candidates)
        expression = self._keyword_expression(config)
        keyword_rejected = set(checkpoint.get("keyword_rejected", []))
        excluded = {(item["reason"], item["value"]): item for item in loads(run.exclusions_json, [])}

        def seal_candidates(finalize_after: str | None = None) -> dict:
            if finalize_after:
                checkpoint["finalize_after_schedule"] = finalize_after
                checkpoint.pop("force_finalize", None)
            if waiting:
                if not run.stop_requested:
                    checkpoint.update({
                        "stage": "finding_abstracts", "waiting": sorted(waiting),
                        "candidates": {key: value.to_checkpoint() for key, value in candidates.items()},
                    })
                    run.checkpoint_json = dumps(checkpoint)
                    session.commit()
                    self.on_progress(run)
                    self._look_up_abstracts(session, run, provider, checkpoint, candidates)
                self._judge_waiting(session, run, config, checkpoint, expression, candidates, excluded)
                waiting.clear()
            ordered = in_order(list(candidates.values()), [work_from_paper(paper) for paper in stored.values()])
            # Papers already in the graph come first: they only add citations, which a limit must not cut off.
            ordered.sort(key=lambda item: item.work.canonical_id not in stored)
            checkpoint.update({
                "stage": "scheduling",
                "ordered_candidates": [item.to_checkpoint() for item in ordered],
                "schedule_index": checkpoint.get("schedule_index", 0),
                "next_frontier": checkpoint.get("next_frontier", []),
            })
            # Once collection is sealed, ordered_candidates is the durable
            # queue. Keeping candidates too would duplicate the whole level.
            checkpoint.pop("candidates", None)
            run.phase = "scheduling_frontier"
            run.checkpoint_json = dumps(checkpoint)
            session.commit()
            return checkpoint

        run.phase = "collecting_frontier"
        session.commit()
        if "retrieval_order" not in checkpoint:
            has_legacy_progress = bool(
                checkpoint.get("parent_index", 0) or checkpoint.get("direction_index", 0)
            )
            checkpoint["retrieval_order"] = "parent_first_legacy" if has_legacy_progress else "direction_first"
        if checkpoint["retrieval_order"] in {"cited_first", "direction_first"}:
            if checkpoint["retrieval_order"] == "cited_first":
                directions = sorted(directions)  # backward, forward
            operations = [(pi, direction) for direction in directions for pi in range(len(frontier))]
            start_operation = checkpoint.get("operation_index", 0)
        else:
            legacy_directions = ["backward", "forward"] if config["direction"] == "both" else directions
            operations = [(pi, direction) for pi in range(len(frontier)) for direction in legacy_directions]
            start_operation = (
                checkpoint.get("parent_index", 0) * len(legacy_directions)
                + checkpoint.get("direction_index", 0)
            )
        if checkpoint.get("stage") == "finding_abstracts":  # interrupted after the last lookup of citations
            start_operation = len(operations)
        self._set_level_progress(run, checkpoint["depth"] + 1, start_operation, len(operations))
        session.commit()
        for operation_index in range(start_operation, len(operations)):
            pi, direction = operations[operation_index]
            # A stop request is written by another process, so read it again each time.
            session.refresh(run)
            if run.stop_requested:
                checkpoint["force_finalize"] = "user_stopped"
                break
            parent = session.scalar(select(PaperRecord).where(
                PaperRecord.run_id == run.id, PaperRecord.canonical_id == frontier[pi]
            ))
            if parent is None:
                continue
            work = work_from_paper(parent)
            try:
                if direction == "backward":
                    found, report = provider.backward(
                        work, self.settings.max_candidates_per_parent_direction,
                        lambda: self._consume_request(session, run),
                    )
                else:
                    question = (
                        work, config["min_year"], config["max_year"],
                        self.settings.max_pages_per_query,
                        self.settings.max_candidates_per_parent_direction,
                        lambda: self._consume_request(session, run),
                    )
                    # Seeds matter most, so both databases are asked about them. Elsewhere the second
                    # one, which is slow without a key, is only the backup.
                    found, report = (citing_from_both(provider, *question, expression, self.settings.matching_pages_per_seed)
                                     if parent.is_seed else
                                     citing(provider, *question, expression, self.settings.matching_pages_per_paper))
            except ProviderBudgetExceeded:
                self._mark_incomplete(run, "run_request_budget", parent=parent.canonical_id,
                                      direction=direction)
                self._add_warning(run, "collection_budget", "Provider request budget reached; finalizing retrieved candidates.")
                checkpoint["force_finalize"] = "collection_budget_reached"
                checkpoint["operation_index"] = operation_index
                return seal_candidates("collection_budget_reached")
            except ProviderRateLimited as exc:
                report = {
                    "retrieved": 0, "failed": True,
                    "reason": "provider_daily_budget" if exc.daily_budget_exhausted else "provider_rate_limited",
                    "message": str(exc), "retry_after_seconds": exc.retry_after_seconds,
                }
                found = []
                self._mark_incomplete(run, report["reason"], parent=parent.canonical_id,
                                      direction=direction, retry_after_seconds=exc.retry_after_seconds)
                self._add_warning(
                    run, report["reason"],
                    "The provider's keyless request allowance is temporarily unavailable; retained results remain valid.",
                    parent=parent.canonical_id, direction=direction,
                    retry_after_seconds=exc.retry_after_seconds,
                )
            except Exception as exc:
                report = {"retrieved": 0, "failed": True, "reason": type(exc).__name__, "message": str(exc)}
                found = []
                self._mark_incomplete(run, "provider_failure", parent=parent.canonical_id,
                                      direction=direction, error=str(exc))
            report.update({"parent": parent.canonical_id, "direction": direction, "depth": depth})
            checkpoint.setdefault("retrievals", []).append(report)
            self._record_retrieval(run, report)
            limitation_details = {key: value for key, value in report.items() if key != "reason"}
            limitation_details["provider_reason"] = report.get("reason")
            if report.get("capped"):
                self._mark_incomplete(run, "application_collection_budget", **limitation_details)
            if report.get("failed"):
                self._mark_incomplete(run, "provider_retrieval_failure", **limitation_details)
            elif report.get("fallback_from") and report["provider_attempts"][0].get("failed"):
                self._mark_incomplete(run, "provider_fallback", **limitation_details)
            if report.get("second_source_incomplete"):
                self._mark_incomplete(run, "second_source_incomplete", parent=parent.canonical_id,
                                      provider_reason=report["second_source_incomplete"])
            if report.get("unresolved"):
                self._mark_incomplete(run, "bibliography_resolution_incomplete", **limitation_details)
                self._add_warning(
                    run, "unresolved_bibliography_entries",
                    "Some bibliography entries could not be resolved conservatively and were not added.",
                    parent=parent.canonical_id, count=report["unresolved"],
                )
            if report.get("unsupported"):
                self._mark_incomplete(run, "provider_retrieval_unsupported", **limitation_details)
                self._add_warning(
                    run, "provider_retrieval_incomplete",
                    "A resolved seed has no provider citation identifier; its available metadata was preserved.",
                    parent=parent.canonical_id, direction=direction,
                )
            excluded_by_year = 0
            excluded_by_keyword = 0
            keyword_delta = {"checked": 0, "matched": 0, "rejected": 0, "unchecked": 0, "found_again": 0,
                             "versions_merged": 0}
            rejected_now: list[Work] = []
            for found_work in found:
                same = known.find(found_work)
                if same and same != found_work.canonical_id:
                    in_years = found_work.year is not None and config["min_year"] <= found_work.year <= config["max_year"]
                    if in_years or (same in stored and stored[same].is_seed):
                        if same in stored:
                            self._add_version(stored[same], found_work)
                        elif merge_version(candidates[same].work, found_work):
                            keyword_delta["versions_merged"] += 1
                            new_candidates += self._take_abstract(
                                expression, candidates[same].work, found_work, waiting, keyword_delta)
                        found_work.canonical_id = same
                if found_work.canonical_id in stored:
                    candidate = self._candidate_from_work(found_work, parent, direction)
                    if found_work.canonical_id in candidates:
                        candidates[found_work.canonical_id].merge(candidate)
                    else:
                        candidates[found_work.canonical_id] = candidate
                        keyword_delta["found_again"] += 1
                    continue
                if found_work.year is None:
                    self._exclude(excluded, "missing_year", found_work, depth + 1, parent.canonical_id, direction)
                    continue
                if not config["min_year"] <= found_work.year <= config["max_year"]:
                    self._exclude(excluded, "outside_year_range", found_work, depth + 1,
                                  parent.canonical_id, direction)
                    excluded_by_year += 1
                    continue
                existing = candidates.get(found_work.canonical_id)
                # Keyword check happens before a candidate is admitted, so papers that do
                # not match never use level capacity or count toward the paper limits.
                # A paper already admitted (or already rejected) at this level is not re-checked.
                if expression is not None and existing is None:
                    if found_work.canonical_id in keyword_rejected:
                        self._exclude(excluded, "keyword_mismatch", found_work, depth + 1,
                                      parent.canonical_id, direction)
                        continue
                    if ("no_abstract", found_work.canonical_id) in excluded and not self._usable(found_work):
                        self._exclude(excluded, "no_abstract", found_work, depth + 1, parent.canonical_id, direction)
                        continue
                    match = expression.match(
                        found_work.title, found_work.abstract, self.settings.keyword_min_abstract_words,
                    )
                    keyword_delta["checked"] += 1
                    keyword_delta[match.status] += 1
                    if match.status == "rejected":
                        keyword_rejected.add(found_work.canonical_id)
                        excluded_by_keyword += 1
                        self._exclude(excluded, "keyword_mismatch", found_work, depth + 1, parent.canonical_id, direction,
                                      expression.missing_groups(found_work.title, found_work.abstract))
                        rejected_now.append(found_work)
                        continue
                    if match.status == "unchecked":
                        waiting.add(found_work.canonical_id)
                    excluded.pop(("no_abstract", found_work.canonical_id), None)  # an abstract has turned up
                candidate = self._candidate_from_work(found_work, parent, direction)
                if existing:
                    existing.merge(candidate)
                    if expression is not None:
                        new_candidates += self._take_abstract(expression, existing.work, found_work, waiting, keyword_delta)
                else:
                    candidates[found_work.canonical_id] = candidate
                    known.add(found_work)
                    new_candidates += found_work.canonical_id not in waiting
            # Enough papers for the limit: make no further lookups. The whole answer is used, because the
            # best papers are chosen from everything that was found.
            not_done = operations[operation_index + 1:]
            if new_candidates > level_candidate_limit or (not_done and new_candidates >= level_candidate_limit):
                self._mark_incomplete(
                    run, "level_paper_capacity", level=depth + 1, limit=level_candidate_limit,
                    papers_not_searched=len({index for index, _direction in not_done}), papers_to_search=len(frontier),
                )
                checkpoint["force_finalize"] = (
                    "partial_limit_reached" if level_candidate_limit == max_papers - retained_count
                    else "collection_budget_reached"
                )
            run.exclusions_json = dumps(list(excluded.values()))
            self._save_rejected_abstracts(session, rejected_now)
            if parent.is_seed:
                for seed_result in checkpoint.get("seed_results", []):
                    if seed_result.get("canonical_id") == parent.canonical_id:
                        if report.get("bibliography_total") is not None:
                            seed_result["reference_count"] = report["bibliography_total"]
                        seed_result["candidates_retrieved"] = int(
                            seed_result.get("candidates_retrieved") or 0
                        ) + len(found)
                        seed_result["excluded_by_year"] = int(
                            seed_result.get("excluded_by_year") or 0
                        ) + excluded_by_year
                        by_direction = seed_result.setdefault("candidates_by_direction", {})
                        by_direction[direction] = int(by_direction.get(direction) or 0) + len(found)
                        excluded_by_direction = seed_result.setdefault("excluded_by_year_by_direction", {})
                        excluded_by_direction[direction] = int(excluded_by_direction.get(direction) or 0) + excluded_by_year
                        if expression is not None:
                            seed_result["excluded_by_keyword"] = int(
                                seed_result.get("excluded_by_keyword") or 0
                            ) + excluded_by_keyword
                self._publish_seed_diagnostics(run, checkpoint.get("seed_results", []))
            if expression is not None:
                self._record_keyword_level(run, expression, depth + 1, keyword_delta)
                if excluded_by_keyword:
                    counters = loads(run.counters_json, {})
                    counters["keyword_excluded"] = int(counters.get("keyword_excluded") or 0) + excluded_by_keyword
                    run.counters_json = dumps(counters)
                checkpoint["keyword_rejected"] = sorted(keyword_rejected)
            checkpoint["waiting"] = sorted(waiting)
            checkpoint["candidates"] = {key: value.to_checkpoint() for key, value in candidates.items()}
            checkpoint["operation_index"] = operation_index + 1
            self._set_level_progress(run, checkpoint["depth"] + 1, operation_index + 1, len(operations))
            run.checkpoint_json = dumps(checkpoint)
            session.commit()
            self.on_progress(run)
            if checkpoint.get("force_finalize"):
                return seal_candidates(checkpoint["force_finalize"])
        return seal_candidates()

    def _add_edge(self, session, run_id: str, citing: str, cited: str, provenance: dict) -> None:
        if citing == cited:
            return
        existing = session.scalar(select(CitationRecord).where(
            CitationRecord.run_id == run_id,
            CitationRecord.citing_paper_id == citing,
            CitationRecord.cited_paper_id == cited,
        ))
        if existing:  # another lookup reports the same citation
            own = loads(existing.provenance_json, {})
            databases = sorted({*own.get("providers", []), *provenance["providers"]})
            if databases != own.get("providers"):
                existing.provenance_json = dumps({**own, "providers": databases})
        else:
            session.add(CitationRecord(
                run_id=run_id, citing_paper_id=citing, cited_paper_id=cited,
                provenance_json=dumps(provenance), retrieval_date=date.today().isoformat(),
            ))

    def _schedule_frontier(self, session, run: RunRecord, checkpoint: dict) -> dict:
        ordered = [Candidate.from_checkpoint(item) for item in checkpoint.get("ordered_candidates", [])]
        next_frontier = checkpoint.get("next_frontier", [])
        start = checkpoint.get("schedule_index", 0)
        depth = checkpoint["depth"] + 1
        pause_at, max_papers = self._limits(loads(run.config_json, {}))
        run.phase = "scheduling_frontier"
        session.commit()
        for index in range(start, len(ordered)):
            session.refresh(run)
            if run.stop_requested:
                checkpoint["force_finalize"] = "user_stopped"
                break
            candidate = ordered[index]
            paper_count = session.scalar(select(func.count(PaperRecord.id)).where(PaperRecord.run_id == run.id)) or 0
            existing = session.scalar(select(PaperRecord).where(
                PaperRecord.run_id == run.id,
                PaperRecord.canonical_id == candidate.work.canonical_id,
            ))
            if not existing and paper_count >= max_papers:
                checkpoint["force_finalize"] = "partial_limit_reached"
                break
            # Asking before adding the next paper keeps the pause exact, and also covers
            # runs that start with more seeds than the limit.
            if (not existing and pause_at and paper_count >= pause_at
                    and not checkpoint.get("warning_acknowledged")):
                run.phase = "awaiting_continue"
                self._add_warning(
                    run, "paper_pause",
                    f"Paused at {paper_count} relevant papers. Continuing may add up to the run's "
                    f"maximum of {max_papers}.",
                )
                run.checkpoint_json = dumps(checkpoint)
                session.commit()
                return checkpoint
            paper_provenance = {
                "providers": sorted(candidate.providers),
                "frontiers": sorted(candidate.frontiers),
                "directions": sorted(candidate.directions),
                "parents": sorted(candidate.parents),
                "links": sorted(candidate.links),
            }
            if candidate.work.raw.get("resolution_status"):
                paper_provenance["resolution_status"] = candidate.work.raw["resolution_status"]
            if candidate.work.raw.get("bibliography_evidence"):
                paper_provenance["bibliography_evidence"] = candidate.work.raw["bibliography_evidence"]
            paper = self._store_paper(
                session, run.id, candidate.work, is_seed=False, depth=depth,
                provenance=paper_provenance,
            )
            if not existing:
                next_frontier.append(paper.canonical_id)
                counters = loads(run.counters_json, {})
                contributions = counters.setdefault("seed_frontier_contributions", {})
                for frontier in candidate.frontiers:
                    contributions[frontier] = contributions.get(frontier, 0) + 1
                run.counters_json = dumps(counters)
            for parent_id, direction in sorted(candidate.links):
                databases = sorted(candidate.sources.get((parent_id, direction), candidate.providers))
                if direction == "backward":
                    self._add_edge(session, run.id, parent_id, paper.canonical_id,
                                   {"providers": databases, "stage": "discovery",
                                    "evidence": "source_bibliography"})
                else:
                    self._add_edge(session, run.id, paper.canonical_id, parent_id,
                                   {"providers": databases, "stage": "discovery"})
            checkpoint["schedule_index"] = index + 1
            checkpoint["next_frontier"] = next_frontier
            run.checkpoint_json = dumps(checkpoint)
            session.commit()
            paper_count = session.scalar(select(func.count(PaperRecord.id)).where(PaperRecord.run_id == run.id)) or 0
            if paper_count >= max_papers:
                checkpoint["force_finalize"] = "partial_limit_reached"
                break
        counters = loads(run.counters_json, {})
        counters.setdefault("papers_by_depth", {})[str(depth)] = len(next_frontier)
        run.counters_json = dumps(counters)
        if checkpoint.get("finalize_after_schedule"):
            checkpoint["force_finalize"] = checkpoint.pop("finalize_after_schedule")
        if checkpoint.get("force_finalize"):
            not_added = max(0, len(ordered) - checkpoint.get("schedule_index", 0))
            coverage = loads(run.coverage_json, {})
            already = any(item.get("reason") == "level_paper_capacity" and item.get("level") == depth
                          for item in coverage.get("limitations", []))
            if checkpoint["force_finalize"] == "partial_limit_reached" and not_added and not already:
                # The lookups were all made, but more papers matched than the maximum leaves room for,
                # for example after missing abstracts were found.
                self._mark_incomplete(run, "level_paper_capacity", level=depth, limit=max_papers, papers_not_added=not_added)
                coverage = loads(run.coverage_json, {})
            coverage["unprocessed_candidates"] = not_added
            run.coverage_json = dumps(coverage)
            run.checkpoint_json = dumps(checkpoint)
            session.commit()
            return checkpoint
        coverage = loads(run.coverage_json, {})
        completed_levels = coverage.setdefault("completed_levels", [])
        if not any(item.get("level") == depth for item in completed_levels):
            completed_levels.append({
                "level": depth,
                "retained_papers": len(next_frontier),
                "status": "checkpointed",
            })
        coverage["highest_completed_level"] = depth
        run.coverage_json = dumps(coverage)
        checkpoint.update({
            "depth": depth, "frontier": next_frontier, "parent_index": 0,
            "direction_index": 0, "operation_index": 0,
            "retrieval_order": "direction_first", "candidates": {}, "retrievals": [],
            "stage": "collecting", "ordered_candidates": [], "schedule_index": 0,
            "next_frontier": [],
            "highest_completed_level": depth,
        })
        run.checkpoint_json = dumps(checkpoint)
        run.phase = "collecting_frontier"
        session.commit()
        return checkpoint

    def _complete_edges(self, session, run: RunRecord) -> None:
        run.phase = "completing_edges"
        session.commit()
        papers = session.scalars(select(PaperRecord).where(PaperRecord.run_id == run.id)).all()
        by_openalex = {identifier: paper.canonical_id for paper in papers
                       for identifier in work_from_paper(paper).openalex_ids}
        paper_ids = {paper.canonical_id for paper in papers}
        for paper in papers:
            raw = loads(paper.raw_json, {})
            references = raw.get("referenced_works", []) or []
            # A paper may cite several versions of one paper, which is still one citation.
            for target in dict.fromkeys(by_openalex.get(ref.rsplit("/", 1)[-1]) for ref in references):
                if target in paper_ids:
                    self._add_edge(session, run.id, paper.canonical_id, target,
                                   {"providers": ["openalex"], "stage": "edge_completion"})
        session.commit()
        edges = session.scalars(select(CitationRecord).where(CitationRecord.run_id == run.id)).all()
        incoming: dict[str, int] = {}
        outgoing: dict[str, int] = {}
        for edge in edges:
            outgoing[edge.citing_paper_id] = outgoing.get(edge.citing_paper_id, 0) + 1
            incoming[edge.cited_paper_id] = incoming.get(edge.cited_paper_id, 0) + 1
        for paper in papers:
            paper.internal_in_count = incoming.get(paper.canonical_id, 0)
            paper.internal_out_count = outgoing.get(paper.canonical_id, 0)
        coverage = loads(run.coverage_json, {})
        coverage["edge_completion"] = {
            "status": "complete_for_retained_reference_lists",
            "papers_checked": len(papers),
            "does_not_guarantee_real_world_completeness": True,
        }
        run.coverage_json = dumps(coverage)
        session.commit()

    def _look_up_venues(self, session, run: RunRecord, provider) -> None:
        """Ask Semantic Scholar where the papers without a named venue were published. OpenAlex often doesn't know."""
        waiting: dict[str, tuple[PaperRecord, dict]] = {}
        for paper in session.scalars(select(PaperRecord).where(PaperRecord.run_id == run.id)):
            raw = loads(paper.raw_json, {})
            saved = raw.get("publication") or ({"venue": None} if is_preprint_doi(paper.doi) else None)
            if saved and not saved["venue"] and not raw.get("venue_looked_up") and (paper.arxiv_id or paper.doi):
                waiting[f"ARXIV:{paper.arxiv_id}" if paper.arxiv_id else f"DOI:{paper.doi}"] = (paper, raw)
        unanswered = 0
        for start in range(0, len(waiting), SEMANTIC_SCHOLAR_BATCH):
            batch = dict(list(waiting.items())[start:start + SEMANTIC_SCHOLAR_BATCH])
            try:
                found = provider.semantic_scholar_papers(list(batch), lambda: self._consume_request(session, run))
            except Exception:  # the result is complete without it; the report says what is not known
                unanswered += sum(raw.get("publication", {}).get("kind") != "published" for _paper, raw in batch.values())
                continue
            for identifier, (paper, raw) in batch.items():
                answer = found.get(identifier) or {}
                later = publication(None, answer.get("venue"))
                if later["kind"] == "published" and self._same_title(paper.title, answer.get("title")):
                    raw["publication"] = later
                paper.raw_json = dumps({**raw, "venue_looked_up": True})
        coverage = loads(run.coverage_json, {})
        coverage["preprints_not_looked_up"] = unanswered
        run.coverage_json = dumps(coverage)
        session.commit()

    def _annotate(self, session, run: RunRecord) -> None:
        """Tag every retained paper with the keyword terms it mentions."""
        run.phase = "annotating"
        session.commit()
        expression = self._keyword_expression(loads(run.config_json, {}))
        papers = session.scalars(select(PaperRecord).where(PaperRecord.run_id == run.id)).all()
        retained = {"matched": 0, "unchecked": 0, "seed": 0, "rejected": 0}
        for paper in papers:
            if expression is None:
                paper.topics_json, paper.relevance_scores_json = "[]", "{}"
                paper.classification_status = "unfiltered"
                continue
            match = expression.match(paper.title, paper.abstract, self.settings.keyword_min_abstract_words)
            status = match.status
            if status == "unchecked" and expression.matches_title(paper.title):
                status = "matched"
            paper.topics_json = dumps(match.matched_terms)
            paper.relevance_scores_json = dumps({
                term: 1.0 if term in match.fields else 0.0 for term in expression.terms
            })
            paper.classification_status = "seed" if paper.is_seed else status
            retained[paper.classification_status] += 1
        if expression is not None:
            coverage = loads(run.coverage_json, {})
            self._keyword_coverage(coverage, expression)["retained_by_status"] = retained
            run.coverage_json = dumps(coverage)
        session.commit()

    def _finalize(self, session, run: RunRecord, provider, reason: str | None) -> None:
        self._complete_edges(session, run)
        self._look_up_venues(session, run, provider)
        self._annotate(session, run)
        run.phase = "exporting"
        session.commit()
        counts = loads(run.counters_json, {})
        counts["papers"] = session.scalar(select(func.count(PaperRecord.id)).where(PaperRecord.run_id == run.id)) or 0
        counts["discovered_papers"] = session.scalar(select(func.count(PaperRecord.id)).where(
            PaperRecord.run_id == run.id, PaperRecord.is_seed.is_(False))) or 0
        counts["citations"] = session.scalar(select(func.count(CitationRecord.id)).where(CitationRecord.run_id == run.id)) or 0
        run.counters_json = dumps(counts)
        coverage = loads(run.coverage_json, {})
        retrieval_incomplete = not coverage.get("retrieval_complete", True)
        partial = reason is not None or retrieval_incomplete
        candidate_counts = coverage.get("candidate_counts", {})
        candidate_total = sum(int(value or 0) for value in candidate_counts.values())
        if reason is not None:
            run.outcome = reason
        elif retrieval_incomplete:
            run.outcome = "provider_retrieval_incomplete"
        elif counts["discovered_papers"] == 0 and candidate_total == 0:
            run.outcome = "no_citation_candidates"
        else:
            run.outcome = "fully_processed_attempted_traversal"
        run.phase = "completed_partial" if partial else "completed"
        session.commit()
        export_run(session, run, self.settings.runs_dir)

    def _execute(self, run_id: str) -> None:
        with self.sessions() as session:
            run = session.get(RunRecord, run_id)
            if not run or run.phase in {"awaiting_continue", "completed", "completed_partial", "failed"}:
                return
            self.cache = AnswerCache(
                self.settings.cache_hours, self.settings.cache_max_mb,
                since=loads(run.config_json, {}).get("answers_since", 0.0),
                on_reuse=lambda saved_at: self._count_reused(session, run, saved_at),
            )
            provider = OpenAlexClient(
                self.settings.openalex_base_url,
                self.settings.request_timeout_seconds,
                max_retries=self.settings.provider_max_retries,
                retry_base_seconds=self.settings.provider_retry_base_seconds,
                retry_max_seconds=self.settings.provider_retry_max_seconds,
                api_key=self.settings.openalex_api_key, cache=self.cache,
            )
            try:
                checkpoint = loads(run.checkpoint_json, {})
                if not checkpoint.get("seed_results") or len(checkpoint.get("seed_results", [])) < len(loads(run.config_json, {})["seeds"]):
                    checkpoint = self._resolve_seeds(session, run, provider)
                while True:
                    session.refresh(run)
                    if run.phase == "awaiting_continue":
                        return
                    if run.stop_requested:
                        checkpoint["force_finalize"] = "user_stopped"
                    config = loads(run.config_json, {})
                    if checkpoint.get("force_finalize"):
                        self._finalize(session, run, provider, checkpoint["force_finalize"])
                        return
                    if checkpoint["depth"] >= config["depth"] or not checkpoint["frontier"]:
                        self._finalize(session, run, provider, None)
                        return
                    if checkpoint.get("stage") in {"collecting", "finding_abstracts"}:
                        checkpoint = self._collect_frontier(session, run, provider, checkpoint)
                    if checkpoint.get("stage") == "scheduling":
                        checkpoint = self._schedule_frontier(session, run, checkpoint)
            finally:
                provider.close()
                self.cache.close()

