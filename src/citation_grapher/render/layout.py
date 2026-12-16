"""Citation-layer layout: older cited work to the left of the seeds, newer citing work to the right."""

from __future__ import annotations

from collections import deque


ROWS_PER_COLUMN = 24
ROW_GAP = 46
COLUMN_GAP = 46
LAYER_GAP = 190


def _distances(starts: list[str], neighbors: dict[str, list[str]]) -> dict[str, int]:
    distances = {start: 0 for start in starts}
    queue = deque(starts)
    while queue:
        current = queue.popleft()
        for neighbor in neighbors.get(current, ()):
            if neighbor not in distances:
                distances[neighbor] = distances[current] + 1
                queue.append(neighbor)
    return distances


def assign_layers(papers: list[dict], citations: list[dict]) -> dict[str, int]:
    """0 for seeds, negative for work the seeds build on, positive for work that cites them."""
    cites: dict[str, list[str]] = {}
    cited_by: dict[str, list[str]] = {}
    for edge in citations:
        cites.setdefault(edge["source"], []).append(edge["target"])
        cited_by.setdefault(edge["target"], []).append(edge["source"])
    seeds = [paper["id"] for paper in papers if paper["seed"]]
    back, ahead = _distances(seeds, cites), _distances(seeds, cited_by)
    layers = {}
    for paper in papers:
        if paper["seed"]:
            layers[paper["id"]] = 0
            continue
        level = max(1, paper["level"])
        directions = set(paper["directions"])
        if directions == {"backward"}:
            sign = -1
        elif directions == {"forward"}:
            sign = 1
        else:
            behind, before = back.get(paper["id"]), ahead.get(paper["id"])
            sign = -1 if behind is not None and (before is None or behind <= before) else 1
        layers[paper["id"]] = sign * level
    return layers


def place(papers: list[dict], layers: dict[str, int]) -> tuple[dict[str, tuple[int, int]], list[dict]]:
    """Positions per paper, plus one heading per layer. Long layers wrap into several columns."""
    grouped: dict[int, list[dict]] = {}
    for paper in papers:
        grouped.setdefault(layers[paper["id"]], []).append(paper)
    positions: dict[str, tuple[int, int]] = {}
    headings = []
    edge = {-1: 0, 1: 0}  # how far each side already reaches
    for layer in sorted(grouped, key=lambda value: (abs(value), value)):
        members = sorted(grouped[layer], key=lambda paper: (
            -paper["cited_in_graph"], -(paper["year"] or 0), paper["title"], paper["id"]))
        columns = [members[start:start + ROWS_PER_COLUMN] for start in range(0, len(members), ROWS_PER_COLUMN)]
        width = (len(columns) - 1) * COLUMN_GAP
        if layer == 0:
            start, sign = -width // 2, 1
            edge = {-1: width // 2 + LAYER_GAP, 1: width // 2 + LAYER_GAP}
        else:
            sign = 1 if layer > 0 else -1
            start = sign * edge[sign]
            edge[sign] += width + LAYER_GAP
        for index, column in enumerate(columns):
            for row, paper in enumerate(column):
                positions[paper["id"]] = (
                    start + sign * index * COLUMN_GAP, round((row - (len(column) - 1) / 2) * ROW_GAP))
        tallest = max(len(column) for column in columns)
        headings.append({
            "layer": layer, "papers": len(members), "x": start + sign * width // 2,
            "y": round(-(tallest - 1) / 2 * ROW_GAP) - 48,
        })
    return positions, sorted(headings, key=lambda item: item["layer"])
