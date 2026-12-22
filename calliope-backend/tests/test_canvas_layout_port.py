"""Unit tests for the opentv compact auto-layout port (canvas_layout.py)."""
from __future__ import annotations

from calliope.canvas_layout import (
    LAYOUT_COLUMN_GAP,
    LAYOUT_ROW_GAP,
    LAYOUT_START_X,
    LAYOUT_START_Y,
    compute_compact_auto_layout,
    get_default_node_dimensions,
    get_node_dimensions,
)


def _node(nid: int, node_type: str, x: float, y: float, **kw) -> dict:
    node = {"id": nid, "type": node_type, "x": x, "y": y}
    node.update(kw)
    return node


def _assert_no_overlaps(nodes: list[dict], layout: dict[int, tuple[float, float]]) -> None:
    boxes = []
    for node in nodes:
        width, height = get_node_dimensions(node)
        x, y = layout[node["id"]]
        boxes.append((x, y, width, height))
    for i, (ax, ay, aw, ah) in enumerate(boxes):
        for bx, by, bw, bh in boxes[i + 1 :]:
            overlap_x = ax < bx + bw and bx < ax + aw
            overlap_y = ay < by + bh and by < ay + ah
            assert not (overlap_x and overlap_y), f"overlap between {i} and boxes after it"


def test_compact_layout_chain_branch_and_isolated_node():
    """Chain 1->2->3, branch 1->4 (link edge), isolated 5.

    Level columns, barycenter ordering and y/x/id tie-break mirror opentv's
    computeCompactAutoLayout, so coordinates are exact and deterministic.
    """
    nodes = [
        _node(1, "workflow", 300, 300),
        _node(2, "workflow", 10, 10),
        _node(3, "image", 5, 500),
        _node(4, "image", 20, 20),
        _node(5, "workflow", 999, 50),
    ]
    edges = [
        {"source": 1, "target": 2, "kind": "data"},
        {"source": 1, "target": 2, "kind": "link"},  # duplicate pair ignored
        {"source": 2, "target": 3, "kind": "data"},
        {"source": 1, "target": 4, "kind": "link"},  # link edges drive levels too
        {"source": 4, "target": 4, "kind": "data"},  # self-loop ignored
    ]

    layout = compute_compact_auto_layout(nodes, edges)
    assert set(layout) == {1, 2, 3, 4, 5}

    # Level 0 (in-degree 0): node 5 (y=50) above node 1 (y=300).
    assert layout[5] == (LAYOUT_START_X, LAYOUT_START_Y)
    assert layout[1] == (LAYOUT_START_X, LAYOUT_START_Y + 248 + LAYOUT_ROW_GAP)
    # Level 1: same barycenter from parent 1 -> original y tie-break (2 before 4).
    level1_x = LAYOUT_START_X + 380 + LAYOUT_COLUMN_GAP
    assert layout[2] == (level1_x, LAYOUT_START_Y)
    assert layout[4] == (level1_x, LAYOUT_START_Y + 248 + LAYOUT_ROW_GAP)
    # Level 2 column shifts by the widest card of level 1 (image = 500).
    level2_x = level1_x + 500 + LAYOUT_COLUMN_GAP
    assert layout[3] == (level2_x, LAYOUT_START_Y)

    # Deterministic for the same graph.
    assert compute_compact_auto_layout(nodes, edges) == layout
    # No overlaps.
    _assert_no_overlaps(nodes, layout)
    # Downstream sits strictly to the right of its upstream.
    for edge in edges:
        if edge["source"] == edge["target"]:
            continue
        assert layout[edge["target"]][0] > layout[edge["source"]][0]


def test_compact_layout_honors_node_width_and_height():
    nodes = [
        _node(1, "workflow", 0, 0, width=600, height=300),
        _node(2, "workflow", 0, 0),
        _node(3, "workflow", 0, 0),
    ]
    edges = [
        {"source": 1, "target": 2, "kind": "data"},
        {"source": 1, "target": 3, "kind": "data"},
    ]
    layout = compute_compact_auto_layout(nodes, edges)
    assert layout[1] == (LAYOUT_START_X, LAYOUT_START_Y)
    assert layout[2][0] == LAYOUT_START_X + 600 + LAYOUT_COLUMN_GAP
    assert layout[3][1] == LAYOUT_START_Y + 248 + LAYOUT_ROW_GAP
    _assert_no_overlaps(nodes, layout)


def test_compact_layout_cycle_is_deterministic_and_placed():
    nodes = [
        _node(1, "image", 0, 30),
        _node(2, "image", 0, 10),
        _node(3, "workflow", 0, 20),
    ]
    edges = [
        {"source": 1, "target": 2, "kind": "data"},
        {"source": 2, "target": 1, "kind": "data"},
    ]
    layout = compute_compact_auto_layout(nodes, edges)
    assert set(layout) == {1, 2, 3}
    # Cycle nodes fall back to level 0 and sort by original y (2, 3, 1).
    assert layout[2] == (LAYOUT_START_X, LAYOUT_START_Y)
    assert layout[3] == (LAYOUT_START_X, LAYOUT_START_Y + 282 + LAYOUT_ROW_GAP)
    assert layout[1] == (
        LAYOUT_START_X,
        LAYOUT_START_Y + 282 + LAYOUT_ROW_GAP + 248 + LAYOUT_ROW_GAP,
    )
    assert compute_compact_auto_layout(nodes, edges) == layout
    _assert_no_overlaps(nodes, layout)


def test_default_node_dimensions_match_opentv():
    assert get_default_node_dimensions("image") == (500.0, 282.0)
    assert get_default_node_dimensions("video", "9:16") == (312.0, 555.0)
    assert get_default_node_dimensions("video", "16:9") == (520.0, 293.0)
    assert get_default_node_dimensions("workflow") == (380.0, 248.0)
    assert get_default_node_dimensions("entity") == (380.0, 248.0)
