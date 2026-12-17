"""Turn a finished run into files people and agents can read."""

from __future__ import annotations

import json

from ..core.store import RunStore
from ..exports.writer import write_atomic
from .graph_json import build_graph, rejected_abstracts
from .html import build_html
from .report import build_report
from .tables import write_tables


def render_run(store: RunStore, status: dict) -> dict:
    abstracts = rejected_abstracts(store)
    graph = build_graph(store, status, abstracts)
    # A file of its own: these texts are larger than the whole graph, and rarely needed.
    write_atomic(store.run_dir / "rejected_abstracts.json", json.dumps(abstracts, ensure_ascii=False))
    write_atomic(store.run_dir / "graph.json", json.dumps(graph, ensure_ascii=False, indent=1))
    write_atomic(store.run_dir / "graph.html", build_html(graph))
    write_atomic(store.run_dir / "REPORT.md", build_report(graph))
    write_tables(store.run_dir, graph)
    return graph


__all__ = ["render_run"]
