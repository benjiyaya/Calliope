# Ported from nexu-io/opentv shared/canvas-graph.ts (computeCompactAutoLayout) — Apache-2.0, see THIRD_PARTY_NOTICES.md
"""Layered compact auto-layout for canvas graphs.

Calliope: the TS implementation operates on React-Flow nodes with string ids
and nested position/data fields; this port works on ``canvas_node`` dicts
(integer DB ids, top-level ``x``/``y``) and returns an ``id -> (x, y)`` map so
the router can write positions straight back to SQLite. Constants, level
assignment, barycenter ordering and tie-breaks mirror the TS algorithm exactly;
edges ignore their ``kind`` (all edges drive levels in opentv).
"""
from __future__ import annotations

import math
from typing import Any

LAYOUT_START_X = 80
LAYOUT_START_Y = 80
LAYOUT_COLUMN_GAP = 96
LAYOUT_ROW_GAP = 48

# getDefaultNodeDimensions media art sizes.
_MEDIA_DIMENSIONS: dict[str, tuple[float, float]] = {
    "9:16": (312.0, 555.0),
    "2:3": (336.0, 504.0),
    "3:4": (356.0, 475.0),
    "1:1": (420.0, 420.0),
    "4:3": (460.0, 345.0),
    "3:2": (480.0, 320.0),
    "16:9": (520.0, 293.0),
    "21:9": (540.0, 232.0),
    "auto": (500.0, 282.0),
}
_MEDIA_NODE_TYPES = ("image", "video", "editor")


def get_default_node_dimensions(
    node_type: str, aspect_ratio: str | None = None
) -> tuple[float, float]:
    """Port of getDefaultNodeDimensions -> (width, height)."""
    if node_type in _MEDIA_NODE_TYPES:
        return _MEDIA_DIMENSIONS.get(aspect_ratio or "", (500.0, 282.0))
    if node_type == "director":
        width = 480.0
    elif node_type == "script":
        width = 440.0
    elif node_type == "stage3d":
        width = 424.0
    elif node_type == "audio":
        width = 400.0
    else:
        width = 380.0
    return width, 248.0


def _positive_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _aspect_ratio(node: dict[str, Any]) -> str | None:
    ratio = node.get("aspectRatio") or node.get("aspect_ratio")
    if ratio is None:
        data = node.get("data")
        if isinstance(data, dict):
            ratio = data.get("aspectRatio")
    return str(ratio) if ratio is not None else None


def get_node_dimensions(
    node: dict[str, Any],
    measured: dict[Any, dict[str, Any]] | None = None,
) -> tuple[float, float]:
    """Port of getNodeDimensions: measured size > node width/height > defaults."""
    m = (measured or {}).get(node.get("id")) or {}
    fallback_w, fallback_h = get_default_node_dimensions(
        str(node.get("type") or ""), _aspect_ratio(node)
    )
    if _positive_number(m.get("width")):
        width = float(m["width"])
    elif _positive_number(node.get("width")):
        width = float(node["width"])
    else:
        width = fallback_w
    if _positive_number(m.get("height")):
        height = float(m["height"])
    elif _positive_number(node.get("height")):
        height = float(node["height"])
    else:
        height = fallback_h
    return width, height


def _node_xy(node: dict[str, Any]) -> tuple[float, float]:
    return float(node.get("x") or 0), float(node.get("y") or 0)


def compute_compact_auto_layout(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    measured: dict[Any, dict[str, Any]] | None = None,
) -> dict[int, tuple[float, float]]:
    """Port of computeCompactAutoLayout.

    Returns ``{node_id: (x, y)}`` for every input node. Edges with unknown
    endpoints or self-loops are ignored; duplicate ``source -> target`` pairs
    count once. Edge ``kind`` is ignored, matching the TS implementation.
    """
    if not nodes:
        return {}

    node_map: dict[int, dict[str, Any]] = {int(n["id"]): n for n in nodes}
    in_degree: dict[int, int] = {}
    outgoing: dict[int, list[int]] = {}
    incoming: dict[int, list[int]] = {}
    seen_pairs: set[tuple[int, int]] = set()

    for node in nodes:
        nid = int(node["id"])
        in_degree[nid] = 0
        outgoing[nid] = []
        incoming[nid] = []

    for edge in edges:
        src = int(edge["source"])
        dst = int(edge["target"])
        if src == dst or src not in node_map or dst not in node_map:
            continue
        pair = (src, dst)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        outgoing[src].append(dst)
        incoming[dst].append(src)
        in_degree[dst] = in_degree.get(dst, 0) + 1

    queue = sorted(
        (nid for nid in node_map if in_degree.get(nid, 0) == 0),
        key=lambda nid: (_node_xy(node_map[nid])[1], _node_xy(node_map[nid])[0], nid),
    )
    level_map: dict[int, int] = {nid: 0 for nid in queue}
    processed: set[int] = set()
    head = 0
    while head < len(queue):
        current_id = queue[head]
        head += 1
        processed.add(current_id)
        current_level = level_map.get(current_id, 0)
        for target_id in outgoing.get(current_id, []):
            next_level = max(level_map.get(target_id, 0), current_level + 1)
            level_map[target_id] = next_level
            next_deg = in_degree.get(target_id, 1) - 1
            in_degree[target_id] = next_deg
            if next_deg == 0:
                queue.append(target_id)

    # Cycle-safe fallback: any unvisited node drops into level 0.
    for node in nodes:
        nid = int(node["id"])
        if nid not in processed:
            level_map[nid] = 0

    columns: dict[int, list[int]] = {}
    max_level = 0
    for node in nodes:
        nid = int(node["id"])
        level = level_map.get(nid, 0)
        if level > max_level:
            max_level = level
        columns.setdefault(level, []).append(nid)

    placed_y: dict[int, float] = {}
    new_positions: dict[int, tuple[float, float]] = {}
    cursor_x = float(LAYOUT_START_X)

    for level in range(max_level + 1):
        col_nodes = columns.get(level)
        if not col_nodes:
            continue

        barycenter: dict[int, float] = {}
        for nid in col_nodes:
            parent_ys = [
                placed_y[parent_id]
                for parent_id in incoming.get(nid, [])
                if parent_id in placed_y
            ]
            if parent_ys:
                barycenter[nid] = sum(parent_ys) / len(parent_ys)
            else:
                barycenter[nid] = _node_xy(node_map[nid])[1]

        def _sort_key(nid: int) -> tuple[float, float, float, int]:
            x, y = _node_xy(node_map[nid])
            return (barycenter.get(nid, y), y, x, nid)

        sorted_col = sorted(col_nodes, key=_sort_key)
        cursor_y = float(LAYOUT_START_Y)
        max_col_width = 0.0

        for nid in sorted_col:
            width, height = get_node_dimensions(node_map[nid], measured)
            new_positions[nid] = (cursor_x, cursor_y)
            placed_y[nid] = cursor_y + height / 2
            cursor_y += height + LAYOUT_ROW_GAP
            if width > max_col_width:
                max_col_width = width

        cursor_x += max_col_width + LAYOUT_COLUMN_GAP

    return new_positions
