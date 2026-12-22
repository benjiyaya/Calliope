"""Canvas v2.1 — project/sandbox graph storage (Phase 1: entities only).

Scope model (addendum §1): one durable canvas per project (the story bible,
shared across its sessions); one sandbox canvas per unlinked agent session.
Entity auto-seed is idempotent on (entity_type, entity_id) and never
resurrects nodes the user deleted.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator, model_validator

from calliope.canvas_layout import compute_compact_auto_layout
from calliope.comfyui.parser import parse_dynamic_inputs
from calliope.config import settings
from calliope.db import get_db, row_to_dict
from calliope.events.bus import event_bus
from calliope.queue.manager import queue_manager
from calliope.routers.playground import PLAYGROUND_STATUS, ensure_playground_project
from calliope.stage.defaults import blank_stage

router = APIRouter()

ENTITY_COLUMNS = {
    "character": 80,
    "location": 400,
    "item": 720,
    # Between items (720) and scenes (1280): the cast sits on the left,
    # each clip card on the right of that gap, scenes keep their column.
    "clip": 1000,
    "scene": 1280,
    # Director Desk cards (entity_type='stage', never auto-seeded) sit left of
    # the crafted cast columns.
    "stage": -260,
}
# Entity cards are ~190px tall (header + 132px media). 120px rows made them
# stack on top of each other (the "nodes stacking on one another" bug).
ENTITY_ROW_HEIGHT = 280
# Artifacts live in a GRID to the right of the scene column, not a single
# vertical strip at x=1000 (which collided with item/scene columns and grew
# 9000px tall with 30 outputs).
ARTIFACT_GRID_X = 1640
ARTIFACT_COL_WIDTH = 260
ARTIFACT_GRID_COLS = 3
ARTIFACT_ROW_HEIGHT = 240
# Legacy single-column constant kept for back-compat reads; new placements
# use the grid above.
ARTIFACT_COLUMN_X = ARTIFACT_GRID_X

# Same mention token as video_agent._clip_label: "#3.2 · Heading".
# A blank heading falls back to "Scene N" so the card is still mentionable.
_CLIP_LABEL_SQL = """
SELECT c.id,
       printf(
           '#%d.%d · %s',
           s.order_index,
           c.order_index,
           COALESCE(NULLIF(TRIM(s.heading), ''), 'Scene ' || s.order_index)
       ) AS label
FROM clips c
JOIN scenes s ON s.id = c.scene_id
WHERE c.project_id = ?
ORDER BY s.order_index, c.order_index, c.id
"""

_ENTITY_QUERIES = [
    (
        "character",
        "SELECT id, name AS label FROM characters WHERE project_id = ? ORDER BY id",
    ),
    (
        "location",
        "SELECT id, name AS label FROM locations WHERE project_id = ? ORDER BY id",
    ),
    (
        "item",
        "SELECT id, name AS label FROM items WHERE project_id = ? ORDER BY id",
    ),
    (
        "scene",
        "SELECT id, heading AS label FROM scenes WHERE project_id = ? ORDER BY order_index, id",
    ),
    ("clip", _CLIP_LABEL_SQL),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CanvasCreate(BaseModel):
    project_id: int | None = None
    agent_session_id: int | None = None
    # None → derived from the project/session title (trimmed); explicit values win.
    title: str | None = None

    @field_validator("title")
    @classmethod
    def _bound_title(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 300:
            raise ValueError("Title too long (max 300 characters)")
        return v


def _derive_canvas_title(conn: sqlite3.Connection, payload: CanvasCreate) -> str:
    """Name a new canvas after what it shows: the project, or the session."""
    title = (payload.title or "").strip()
    if title:
        return title
    row = None
    if payload.project_id is not None:
        row = conn.execute(
            "SELECT title FROM projects WHERE id = ?", (payload.project_id,)
        ).fetchone()
    elif payload.agent_session_id is not None:
        row = conn.execute(
            "SELECT title FROM agent_sessions WHERE id = ?", (payload.agent_session_id,)
        ).fetchone()
    name = (row["title"] if row else "").strip()
    return name[:60] or "Canvas"


class CanvasPatch(BaseModel):
    title: str | None = None
    viewport_json: str | None = None

    @field_validator("title")
    @classmethod
    def _bound_title(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 300:
            raise ValueError("Title too long (max 300 characters)")
        return v


class NodePatch(BaseModel):
    x: float | None = None
    y: float | None = None
    title: str | None = None
    input_values_json: str | None = None
    status: str | None = None
    artifact_path: str | None = None


class NodeCreate(BaseModel):
    type: str  # 'workflow' | artifact ('image'/'video') | 'entity' (stage only)
    title: str | None = None
    # Omit x/y to let the backend place the node (artifact gallery slot).
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    workflow_id: int | None = None
    artifact_path: str | None = None
    job_id: int | None = None
    status: str = "idle"
    input_values_json: str = "{}"
    # A "3D Stage" card: type='entity', entity_type='stage'; the backend binds
    # (or creates) the canvas's stage composition and stamps entity_id.
    entity_type: str | None = None
    entity_id: int | None = None

    @field_validator("type")
    @classmethod
    def _type_allowed(cls, v: str) -> str:
        # 'image'/'video' = artifact nodes (generated media); entity nodes are
        # auto-seeded, except the Director Desk 'stage' card. Matches the
        # canvas_node CHECK constraint.
        if v not in ("workflow", "image", "video", "entity"):
            raise ValueError("type must be 'workflow', 'image', 'video', or 'entity'")
        return v

    @model_validator(mode="after")
    def _entity_scope(self) -> NodeCreate:
        if self.type == "entity" and self.entity_type != "stage":
            raise ValueError("entity nodes can only be created for entity_type 'stage'")
        if self.entity_type == "stage" and self.type != "entity":
            raise ValueError("entity_type 'stage' requires type 'entity'")
        return self

    @field_validator("title")
    @classmethod
    def _bound_title(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 300:
            raise ValueError("Title too long (max 300 characters)")
        return v

    @field_validator("input_values_json")
    @classmethod
    def _iv_is_json(cls, v: str) -> str:
        try:
            json.loads(v)
        except json.JSONDecodeError as exc:
            raise ValueError("input_values_json must be valid JSON") from exc
        return v


class NodeDuplicate(BaseModel):
    node_id: int


class EdgeCreate(BaseModel):
    src_node_id: int
    dst_node_id: int
    kind: str  # 'data' | 'link'
    label: str | None = None
    dst_role: str | None = None
    dst_comfy_node_id: str | None = None

    @field_validator("kind")
    @classmethod
    def _kind_allowed(cls, v: str) -> str:
        if v not in ("data", "link"):
            raise ValueError("kind must be 'data' or 'link'")
        return v


class EdgePatch(BaseModel):
    label: str | None = None


def _canvas_out(conn, row) -> dict[str, Any]:
    out = row_to_dict(row)
    if out.get("project_id"):
        proj = conn.execute(
            "SELECT id, title FROM projects WHERE id = ?", (out["project_id"],)
        ).fetchone()
        out["project"] = {"id": proj["id"], "title": proj["title"]} if proj else None
    else:
        out["project"] = None
    return out


def _load_graph(conn, canvas_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM canvas WHERE id = ?", (canvas_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Canvas not found")
    nodes = [
        row_to_dict(r)
        for r in conn.execute(
            "SELECT * FROM canvas_node WHERE canvas_id = ? AND deleted = 0 ORDER BY id",
            (canvas_id,),
        ).fetchall()
    ]
    edges = [
        row_to_dict(r)
        for r in conn.execute(
            """
            SELECT * FROM canvas_edge WHERE canvas_id = ?
              AND src_node_id IN (SELECT id FROM canvas_node WHERE canvas_id = ? AND deleted = 0)
              AND dst_node_id IN (SELECT id FROM canvas_node WHERE canvas_id = ? AND deleted = 0)
            ORDER BY id
            """,
            (canvas_id, canvas_id, canvas_id),
        ).fetchall()
    ]
    return {"canvas": _canvas_out(conn, row), "nodes": nodes, "edges": edges}


def _refresh_clip_nodes(conn, canvas_id: int, project_id: int) -> int:
    """Keep clip-card titles on the #N.M mention and hide cards whose clip is gone.

    Does not move x/y. A tombstoned card (deleted = 1) stays hidden so a clip
    card the user removed does not come back while the clip still exists.
    Returns the number of rows changed.
    """
    live = {
        int(r["id"]): r["label"]
        for r in conn.execute(_CLIP_LABEL_SQL, (project_id,)).fetchall()
    }
    rows = conn.execute(
        """
        SELECT id, entity_id, title FROM canvas_node
        WHERE canvas_id = ? AND entity_type = 'clip' AND deleted = 0
        """,
        (canvas_id,),
    ).fetchall()
    changed = 0
    now = _now()
    for row in rows:
        clip_id = row["entity_id"]
        if clip_id not in live:
            conn.execute(
                "UPDATE canvas_node SET deleted = 1, updated_at = ? WHERE id = ?",
                (now, row["id"]),
            )
            changed += 1
            continue
        label = live[clip_id]
        if row["title"] != label:
            conn.execute(
                "UPDATE canvas_node SET title = ?, updated_at = ? WHERE id = ?",
                (label, now, row["id"]),
            )
            changed += 1
    return changed


def seed_entities(conn, canvas_id: int, project_id: int) -> int:
    """Insert entity nodes for characters/locations/items/scenes/clips not yet
    on the canvas. Idempotent on (entity_type, entity_id). Also refreshes clip
    titles and hides clip cards whose clip row is gone. Returns the number of
    inserts plus clip-card updates."""
    existing = {
        (r["entity_type"], r["entity_id"])
        for r in conn.execute(
            "SELECT entity_type, entity_id FROM canvas_node WHERE canvas_id = ?",
            (canvas_id,),
        ).fetchall()
    }
    # Tombstoned entity nodes (user deleted the card) must not resurrect.
    existing |= {
        (r["entity_type"], r["entity_id"])
        for r in conn.execute(
            """
            SELECT entity_type, entity_id FROM canvas_node
            WHERE canvas_id = ? AND deleted = 1
            """,
            (canvas_id,),
        ).fetchall()
    }
    inserted = 0
    for entity_type, query in _ENTITY_QUERIES:
        rows = conn.execute(query, (project_id,)).fetchall()
        # Start BELOW the lowest live entity card in this column so new
        # entities never land on top of existing ones (the stacking bug).
        col_x = ENTITY_COLUMNS[entity_type]
        lowest = conn.execute(
            """
            SELECT MAX(y) AS max_y FROM canvas_node
            WHERE canvas_id = ? AND deleted = 0 AND type = 'entity'
              AND entity_type = ?
            """,
            (canvas_id, entity_type),
        ).fetchone()
        y = (
            float(lowest["max_y"]) + ENTITY_ROW_HEIGHT
            if lowest and lowest["max_y"] is not None
            else 80.0
        )
        for r in rows:
            key = (entity_type, r["id"])
            if key in existing:
                continue
            conn.execute(
                """
                INSERT INTO canvas_node
                    (canvas_id, type, title, x, y, entity_type, entity_id,
                     created_at, updated_at)
                VALUES (?, 'entity', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    canvas_id,
                    r["label"],
                    col_x,
                    y,
                    entity_type,
                    r["id"],
                    _now(),
                    _now(),
                ),
            )
            existing.add(key)
            inserted += 1
            y += ENTITY_ROW_HEIGHT
    return inserted + _refresh_clip_nodes(conn, canvas_id, project_id)


def next_artifact_slot(conn, canvas_id: int) -> tuple[float, float]:
    """Next free cell in the artifact GRID (row-major, 3 columns).

    Scans grid cells in order and returns the first one with no live
    artifact node near it (within half a cell), so user-moved cards keep
    their spot and new outputs fill the gaps instead of stacking.
    """
    rows = conn.execute(
        """
        SELECT x, y FROM canvas_node
        WHERE canvas_id = ? AND deleted = 0 AND type IN ('image', 'video')
        """,
        (canvas_id,),
    ).fetchall()
    taken: list[tuple[float, float]] = [(r["x"], r["y"]) for r in rows]
    tol_x = ARTIFACT_COL_WIDTH / 2
    tol_y = ARTIFACT_ROW_HEIGHT / 2
    index = 0
    while True:
        col = index % ARTIFACT_GRID_COLS
        row = index // ARTIFACT_GRID_COLS
        x = ARTIFACT_GRID_X + col * ARTIFACT_COL_WIDTH
        y = 80.0 + row * ARTIFACT_ROW_HEIGHT
        if not any(abs(tx - x) < tol_x and abs(ty - y) < tol_y for tx, ty in taken):
            return float(x), float(y)
        index += 1


@router.get("")
async def list_canvas() -> list[dict[str, Any]]:
    conn = get_db(settings.db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, title, project_id, agent_session_id, updated_at
            FROM canvas ORDER BY updated_at DESC
            """
        ).fetchall()
        return [row_to_dict(r) for r in rows]
    finally:
        conn.close()


@router.post("")
async def create_canvas(payload: CanvasCreate) -> dict[str, Any]:
    if (payload.project_id is None) == (payload.agent_session_id is None):
        raise HTTPException(
            status_code=422, detail="Exactly one of project_id or agent_session_id is required"
        )
    conn = get_db(settings.db_path)
    try:
        canvas_id: int
        if payload.project_id is not None:
            pid = payload.project_id
            if not conn.execute("SELECT id FROM projects WHERE id = ?", (pid,)).fetchone():
                raise HTTPException(status_code=404, detail="Project not found")
            row = conn.execute(
                "SELECT id FROM canvas WHERE project_id = ? ORDER BY id LIMIT 1", (pid,)
            ).fetchone()
            if row:
                canvas_id = int(row["id"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO canvas (project_id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (pid, _derive_canvas_title(conn, payload), _now(), _now()),
                )
                canvas_id = int(cur.lastrowid)
            seed_entities(conn, canvas_id, pid)
        else:
            sid = payload.agent_session_id
            session = conn.execute(
                "SELECT id, project_id FROM agent_sessions WHERE id = ?", (sid,)
            ).fetchone()
            if not session:
                raise HTTPException(status_code=404, detail="Session not found")
            if session["project_id"] is not None:
                raise HTTPException(
                    status_code=422,
                    detail="Session is project-linked; create the project canvas instead",
                )
            row = conn.execute(
                "SELECT id FROM canvas WHERE agent_session_id = ? ORDER BY id LIMIT 1", (sid,)
            ).fetchone()
            if row:
                canvas_id = int(row["id"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO canvas (agent_session_id, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (sid, _derive_canvas_title(conn, payload), _now(), _now()),
                )
                canvas_id = int(cur.lastrowid)

        conn.commit()
        graph = _load_graph(conn, canvas_id)
    finally:
        conn.close()
    await event_bus.publish(
        "canvas.updated",
        {"canvas_id": canvas_id, "reason": "created"},
    )
    return graph


@router.get("/{canvas_id}")
async def get_canvas(canvas_id: int) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        # Auto-seed: entity cards for content created AFTER the canvas was
        # opened (agent drafted characters/locations/scenes/clips mid-session)
        # must appear on refetch, not only on ensure/re-open. The same pass
        # refreshes clip mention titles and hides cards whose clip was
        # deleted. Idempotent and tombstone-respecting — deleted cards never
        # resurrect. Only project canvases seed (sandbox boards have no
        # entities to seed).
        row = conn.execute("SELECT * FROM canvas WHERE id = ?", (canvas_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Canvas not found")
        if row["project_id"] is not None:
            if seed_entities(conn, canvas_id, int(row["project_id"])) > 0:
                conn.execute(
                    "UPDATE canvas SET updated_at = ? WHERE id = ?", (_now(), canvas_id)
                )
                conn.commit()
                await event_bus.publish(
                    "canvas.updated",
                    {"canvas_id": canvas_id, "reason": "entities_seeded"},
                )
        return _load_graph(conn, canvas_id)
    finally:
        conn.close()


@router.patch("/{canvas_id}")
async def patch_canvas(canvas_id: int, payload: CanvasPatch) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM canvas WHERE id = ?", (canvas_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Canvas not found")
        if payload.title is not None:
            conn.execute(
                "UPDATE canvas SET title = ?, updated_at = ? WHERE id = ?",
                (payload.title, _now(), canvas_id),
            )
        if payload.viewport_json is not None:
            try:
                json.loads(payload.viewport_json)
            except json.JSONDecodeError as exc:
                raise HTTPException(
                    status_code=422, detail="viewport_json must be valid JSON"
                ) from exc
            conn.execute(
                "UPDATE canvas SET viewport_json = ?, updated_at = ? WHERE id = ?",
                (payload.viewport_json, _now(), canvas_id),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM canvas WHERE id = ?", (canvas_id,)).fetchone()
        out = _canvas_out(conn, row)
    finally:
        conn.close()
    await event_bus.publish(
        "canvas.updated",
        {"canvas_id": canvas_id, "reason": "patched"},
    )
    return out


@router.delete("/{canvas_id}")
async def delete_canvas(canvas_id: int) -> dict[str, bool]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM canvas WHERE id = ?", (canvas_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Canvas not found")
        conn.execute("DELETE FROM canvas WHERE id = ?", (canvas_id,))
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish(
        "canvas.updated",
        {"canvas_id": canvas_id, "reason": "deleted"},
    )
    return {"ok": True}


@router.patch("/{canvas_id}/nodes/{node_id}")
async def patch_node(canvas_id: int, node_id: int, payload: NodePatch) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT id FROM canvas_node WHERE id = ? AND canvas_id = ?",
            (node_id, canvas_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Node not found")
        if payload.x is not None:
            conn.execute(
                "UPDATE canvas_node SET x = ?, updated_at = ? WHERE id = ?",
                (payload.x, _now(), node_id),
            )
        if payload.y is not None:
            conn.execute(
                "UPDATE canvas_node SET y = ?, updated_at = ? WHERE id = ?",
                (payload.y, _now(), node_id),
            )
        if payload.title is not None:
            conn.execute(
                "UPDATE canvas_node SET title = ?, updated_at = ? WHERE id = ?",
                (payload.title, _now(), node_id),
            )
        if payload.input_values_json is not None:
            try:
                json.loads(payload.input_values_json)
            except json.JSONDecodeError as exc:
                raise HTTPException(
                    status_code=422, detail="input_values_json must be valid JSON"
                ) from exc
            conn.execute(
                "UPDATE canvas_node SET input_values_json = ?, updated_at = ? WHERE id = ?",
                (payload.input_values_json, _now(), node_id),
            )
        if payload.status is not None:
            conn.execute(
                "UPDATE canvas_node SET status = ?, updated_at = ? WHERE id = ?",
                (payload.status, _now(), node_id),
            )
        if payload.artifact_path is not None:
            conn.execute(
                "UPDATE canvas_node SET artifact_path = ?, updated_at = ? WHERE id = ?",
                (payload.artifact_path, _now(), node_id),
            )
        conn.commit()
        out = row_to_dict(
            conn.execute("SELECT * FROM canvas_node WHERE id = ?", (node_id,)).fetchone()
        )
    finally:
        conn.close()
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "node_patched"})
    return out


class RunCard(BaseModel):
    """Optional body for POST /run: an edited prompt from the param dock."""

    prompt: str | None = None


class RegenerateCard(BaseModel):
    prompt: str

    @field_validator("prompt")
    @classmethod
    def _prompt_present(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("Prompt is empty")
        if len(text) > 20_000:
            raise ValueError("Prompt is too long")
        return text


def _object_json(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _prompt_node_id(workflow_json: str, input_schema: Any = None) -> str | None:
    """Prompt slot of a workflow — canonical (Input:prompt) role first, then the
    legacy/odd-tag fallbacks shared with the canvas agent tools."""
    from calliope.comfyui.input_map import prompt_node_id, workflow_inputs

    return prompt_node_id(workflow_inputs(workflow_json, input_schema))


@router.post("/{canvas_id}/nodes/{node_id}/regenerate")
async def regenerate_node(
    canvas_id: int, node_id: int, payload: RegenerateCard
) -> dict[str, Any]:
    """Queue a new render of this card. The finished file arrives as a new card."""
    conn = get_db(settings.db_path)
    try:
        canvas = conn.execute(
            "SELECT id, project_id FROM canvas WHERE id = ?", (canvas_id,)
        ).fetchone()
        if not canvas:
            raise HTTPException(status_code=404, detail="Canvas not found")
        node = conn.execute(
            "SELECT * FROM canvas_node WHERE id = ? AND canvas_id = ? AND deleted = 0",
            (node_id, canvas_id),
        ).fetchone()
        if not node:
            raise HTTPException(status_code=404, detail="Node not found")
        node = row_to_dict(node)
        workflow_id = node.get("workflow_id")
        values = _object_json(node.get("input_values_json"))
        job = None
        if node.get("job_id"):
            job = conn.execute(
                "SELECT workflow_id, payload_json FROM jobs WHERE id = ?",
                (node["job_id"],),
            ).fetchone()
            if job is not None:
                job = row_to_dict(job)
                if workflow_id is None:
                    workflow_id = job.get("workflow_id")
                if not values:
                    values = _object_json(job.get("payload_json")).get("input_values") or {}
                    if not isinstance(values, dict):
                        values = {}
        if workflow_id is None and node.get("entity_type") == "clip" and node.get("entity_id"):
            clip = conn.execute(
                "SELECT workflow_id, video_settings_json FROM clips WHERE id = ?",
                (node["entity_id"],),
            ).fetchone()
            if clip is not None:
                workflow_id = clip["workflow_id"]
                if not values:
                    settings_json = _object_json(clip["video_settings_json"])
                    raw_values = settings_json.get("input_values") or {}
                    values = raw_values if isinstance(raw_values, dict) else {}
        if workflow_id is None:
            raise HTTPException(status_code=422, detail="This card has no workflow to run")
        workflow = conn.execute(
            "SELECT id, kind, is_enabled, workflow_json, input_schema FROM workflows "
            "WHERE id = ?",
            (workflow_id,),
        ).fetchone()
        if not workflow or not workflow["is_enabled"]:
            raise HTTPException(status_code=422, detail="Workflow is missing or disabled")
        from calliope.comfyui.input_map import prompt_node_id, resolve_input_values
        from calliope.comfyui.input_map import workflow_inputs, workflow_node_ids

        inputs = workflow_inputs(workflow["workflow_json"], workflow["input_schema"])
        prompt_node = prompt_node_id(inputs)
        if prompt_node is None:
            raise HTTPException(status_code=422, detail="Workflow has no prompt input")
        values = resolve_input_values(
            inputs, values, workflow_node_ids(workflow["workflow_json"])
        )
        values[prompt_node] = payload.prompt
        project_id = canvas["project_id"]
        if project_id is None:
            project_id = ensure_playground_project(conn)
        kind = workflow["kind"]
    finally:
        conn.close()

    job_row = queue_manager.enqueue(
        project_id=int(project_id),
        kind=kind,
        workflow_id=int(workflow_id),
        payload={
            "input_values": values,
            "prompt": payload.prompt,
            "canvas_id": canvas_id,
            "source": "canvas",
        },
    )
    # Regenerating an artifact moves the producing workflow card's tracking to
    # the new job, so the workflow → output wire follows the newer image.
    old_job_id = node.get("job_id") if node.get("type") in ("image", "video") else None
    if old_job_id is not None:
        conn = get_db(settings.db_path)
        try:
            conn.execute(
                "UPDATE canvas_node SET status = 'pending', job_id = ?, "
                "updated_at = CURRENT_TIMESTAMP "
                "WHERE canvas_id = ? AND type = 'workflow' AND job_id = ? AND deleted = 0",
                (int(job_row["id"]), canvas_id, int(old_job_id)),
            )
            conn.commit()
        finally:
            conn.close()
    await event_bus.publish(
        "job.created",
        {
            "job_id": job_row["id"],
            "kind": kind,
            "project_id": int(project_id),
            "canvas_id": canvas_id,
            "source": "canvas",
        },
    )
    await event_bus.publish(
        "canvas.updated", {"canvas_id": canvas_id, "reason": "node_running"}
    )
    return {"ok": True, "job": {"id": job_row["id"]}}


@router.post("/{canvas_id}/nodes/{node_id}/run")
async def run_workflow_node(
    canvas_id: int, node_id: int, payload: RunCard | None = None
) -> dict[str, Any]:
    """Run a workflow node — the manual UI queue path.

    Data edges resolve their source's media onto the workflow's role slots
    (merged over the node's stored input_values), then the job queues through
    the same pipeline as Playground. This is NOT the agent review gate: the
    button is the user's own Generate. The node tracks job_id + status; the
    finished file materializes as an artifact card wired back to the node.
    """
    conn = get_db(settings.db_path)
    try:
        canvas = conn.execute(
            "SELECT id, project_id FROM canvas WHERE id = ?", (canvas_id,)
        ).fetchone()
        if not canvas:
            raise HTTPException(status_code=404, detail="Canvas not found")
        node = conn.execute(
            "SELECT * FROM canvas_node WHERE id = ? AND canvas_id = ? AND deleted = 0",
            (node_id, canvas_id),
        ).fetchone()
        if not node:
            raise HTTPException(status_code=404, detail="Node not found")
        node = row_to_dict(node)
        if node.get("type") != "workflow" or node.get("workflow_id") is None:
            raise HTTPException(status_code=422, detail="This node is not a workflow node")
        workflow = conn.execute(
            "SELECT id, kind, is_enabled, workflow_json, input_schema FROM workflows "
            "WHERE id = ?",
            (node["workflow_id"],),
        ).fetchone()
        if not workflow or not workflow["is_enabled"]:
            raise HTTPException(status_code=422, detail="Workflow is missing or disabled")

        # Role slots: each incoming data edge feeds its role the source's
        # media. Explicit dst_comfy_node_id wins; otherwise resolve the role
        # from the workflow's (Input:role) title tags.
        from calliope.comfyui.input_map import resolve_input_values, workflow_inputs
        from calliope.comfyui.input_map import workflow_node_ids

        schema_inputs = workflow_inputs(workflow["workflow_json"], workflow["input_schema"])
        inputs = parse_dynamic_inputs(json.loads(workflow["workflow_json"]))
        role_to_node = {
            str(item.get("role")): str(item["nodeId"])
            for item in inputs
            if item.get("role")
        }
        values = resolve_input_values(
            schema_inputs,
            _object_json(node.get("input_values_json")),
            workflow_node_ids(workflow["workflow_json"]),
        )
        # An edit from the param dock wins over the stored prompt, and is kept
        # on the card so the dock shows it again next time.
        prompt_node = _prompt_node_id(workflow["workflow_json"], workflow["input_schema"])
        edited_prompt = (payload.prompt or "").strip() if payload is not None else ""
        saved_values: str | None = None
        if edited_prompt and prompt_node is not None:
            values[prompt_node] = edited_prompt
            saved_values = json.dumps(values)
        problems: list[str] = []
        edges = conn.execute(
            """
            SELECT * FROM canvas_edge
            WHERE canvas_id = ? AND dst_node_id = ? AND kind = 'data'
            ORDER BY id
            """,
            (canvas_id, node_id),
        ).fetchall()
        for edge in edges:
            role = (edge["dst_role"] or "").strip()
            comfy_id = (edge["dst_comfy_node_id"] or "").strip() or role_to_node.get(role)
            src_path = _edge_source_media(conn, canvas_id, edge["src_node_id"])
            if comfy_id is None:
                problems.append(f"role '{role or '?'}' has no input node in this workflow")
                continue
            if src_path is None:
                problems.append(f"source node {edge['src_node_id']} has no media to feed '{role}'")
                continue
            values[str(comfy_id)] = src_path
        if problems:
            raise HTTPException(status_code=422, detail="; ".join(problems))

        prompt = str(values.get(prompt_node) or "") if prompt_node is not None else ""
        project_id = canvas["project_id"]
        if project_id is None:
            project_id = ensure_playground_project(conn)
        kind = workflow["kind"]
        if saved_values is not None:
            conn.execute(
                "UPDATE canvas_node SET status = 'pending', job_id = NULL, "
                "input_values_json = ? WHERE id = ?",
                (saved_values, node_id),
            )
        else:
            conn.execute(
                "UPDATE canvas_node SET status = 'pending', job_id = NULL WHERE id = ?",
                (node_id,),
            )
        conn.commit()
    finally:
        conn.close()

    job_row = queue_manager.enqueue(
        project_id=int(project_id),
        kind=kind,
        workflow_id=int(workflow["id"]),
        payload={
            "input_values": values,
            "prompt": prompt,
            "canvas_id": canvas_id,
            "source": "canvas",
        },
    )
    conn = get_db(settings.db_path)
    try:
        conn.execute(
            "UPDATE canvas_node SET job_id = ? WHERE id = ?", (int(job_row["id"]), node_id)
        )
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish(
        "job.created",
        {
            "job_id": job_row["id"],
            "kind": kind,
            "project_id": int(project_id),
            "canvas_id": canvas_id,
            "source": "canvas",
        },
    )
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "node_running"})
    return {"ok": True, "job": {"id": job_row["id"]}}


def _edge_source_media(conn: sqlite3.Connection, canvas_id: int, src_node_id: int) -> str | None:
    """The media path a data-edge source feeds: artifact path, or the entity's
    reference image (characters sheet/portrait, locations/items reference)."""
    node = conn.execute(
        """
        SELECT id, type, entity_type, entity_id, artifact_path
        FROM canvas_node WHERE id = ? AND canvas_id = ? AND deleted = 0
        """,
        (src_node_id, canvas_id),
    ).fetchone()
    if node is None:
        return None
    if node["artifact_path"]:
        return str(node["artifact_path"])
    if node["type"] != "entity" or node["entity_id"] is None:
        return None
    entity_type = node["entity_type"]
    if entity_type == "stage":
        # A Director Desk stage card feeds its latest captured snapshot.
        comp = conn.execute(
            "SELECT scene_json FROM shot_composition WHERE id = ?", (int(node["entity_id"]),)
        ).fetchone()
        if comp is None:
            return None
        try:
            scene = json.loads(comp["scene_json"] or "{}")
        except json.JSONDecodeError:
            return None
        snaps = scene.get("snapshots") if isinstance(scene, dict) else None
        if isinstance(snaps, list) and snaps and isinstance(snaps[0], dict):
            path = snaps[0].get("assetPath")
            return str(path) if path else None
        return None
    table = {
        "character": "characters",
        "location": "locations",
        "item": "items",
        "scene": "scenes",
    }.get(entity_type)
    if table is None:
        return None
    columns = {
        "character": "COALESCE(sheet_path, portrait_path)",
        "location": "reference_image_path",
        "item": "reference_image_path",
        "scene": "env_image_path",
    }[entity_type]
    row = conn.execute(
        f"SELECT {columns} AS media FROM {table} WHERE id = ?", (int(node["entity_id"]),)
    ).fetchone()
    if row is None or not row["media"]:
        return None
    return str(row["media"])


@router.post("/{canvas_id}/tidy")
async def tidy_canvas(canvas_id: int) -> dict[str, Any]:
    """Re-layout every live node with opentv's compact auto-layout (layered
    columns by dependency level, barycenter-ordered within each column).
    User-moved positions are reset — that is the point of Tidy."""
    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM canvas WHERE id = ?", (canvas_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Canvas not found")
        nodes = [
            row_to_dict(r)
            for r in conn.execute(
                "SELECT * FROM canvas_node WHERE canvas_id = ? AND deleted = 0 ORDER BY id",
                (canvas_id,),
            ).fetchall()
        ]
        live_ids = {int(n["id"]) for n in nodes}
        edges = [
            {"source": int(r["src_node_id"]), "target": int(r["dst_node_id"])}
            for r in conn.execute(
                "SELECT src_node_id, dst_node_id FROM canvas_edge WHERE canvas_id = ? ORDER BY id",
                (canvas_id,),
            ).fetchall()
            if int(r["src_node_id"]) in live_ids and int(r["dst_node_id"]) in live_ids
        ]
        layout = compute_compact_auto_layout(nodes, edges)
        now = _now()
        moved = 0
        for node in nodes:
            pos = layout.get(int(node["id"]))
            if pos is None:
                continue
            conn.execute(
                "UPDATE canvas_node SET x = ?, y = ?, updated_at = ? WHERE id = ?",
                (pos[0], pos[1], now, int(node["id"])),
            )
            moved += 1
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "tidied"})
    return {"ok": True, "moved": moved}


@router.post("/{canvas_id}/nodes/duplicate")
async def duplicate_node(canvas_id: int, payload: NodeDuplicate) -> dict[str, Any]:
    """Copy an artifact or workflow node beside its source (offset +36,+36).

    The copy never inherits job_id (the artifact-per-job unique index would
    collide) or entity refs, and a duplicated workflow node starts idle.
    """
    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM canvas WHERE id = ?", (canvas_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Canvas not found")
        source = conn.execute(
            "SELECT * FROM canvas_node WHERE id = ? AND canvas_id = ? AND deleted = 0",
            (payload.node_id, canvas_id),
        ).fetchone()
        if not source:
            raise HTTPException(status_code=404, detail="Node not found in this canvas")
        if source["type"] not in ("image", "video", "workflow"):
            raise HTTPException(
                status_code=422, detail="Only artifact or workflow nodes can be duplicated"
            )
        status = "idle" if source["type"] == "workflow" else source["status"]
        now = _now()
        cur = conn.execute(
            """
            INSERT INTO canvas_node
                (canvas_id, type, title, x, y, width, height, workflow_id,
                 artifact_path, job_id, status, input_values_json,
                 entity_type, entity_id, deleted, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, NULL, 0, ?, ?)
            """,
            (
                canvas_id,
                source["type"],
                source["title"],
                float(source["x"] or 0) + 36,
                float(source["y"] or 0) + 36,
                source["width"],
                source["height"],
                source["workflow_id"],
                source["artifact_path"],
                status,
                source["input_values_json"],
                now,
                now,
            ),
        )
        node_id = int(cur.lastrowid)
        conn.commit()
        out = row_to_dict(
            conn.execute("SELECT * FROM canvas_node WHERE id = ?", (node_id,)).fetchone()
        )
    finally:
        conn.close()
    await event_bus.publish(
        "canvas.updated", {"canvas_id": canvas_id, "reason": "node_duplicated"}
    )
    return out


@router.post("/{canvas_id}/nodes")
async def create_node(canvas_id: int, payload: NodeCreate) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM canvas WHERE id = ?", (canvas_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Canvas not found")
        if payload.type == "workflow":
            if payload.workflow_id is None:
                raise HTTPException(
                    status_code=422, detail="workflow nodes require workflow_id"
                )
            wf = conn.execute(
                "SELECT id FROM workflows WHERE id = ?", (payload.workflow_id,)
            ).fetchone()
            if not wf:
                raise HTTPException(status_code=404, detail="Workflow not found")
        if payload.artifact_path is not None:
            # Register the path under the canvas's owning scope so folder-move
            # rebasing catches it (entity/artifact paths may outlive the canvas).
            _register_artifact_path(conn, canvas_id, payload.artifact_path)
        entity_type = payload.entity_type if payload.type == "entity" else None
        entity_id = payload.entity_id
        node_title = payload.title
        if payload.type == "entity" and entity_type == "stage":
            canvas_row = conn.execute(
                "SELECT id, project_id FROM canvas WHERE id = ?", (canvas_id,)
            ).fetchone()
            entity_id = _stage_composition_for_canvas(conn, canvas_row)
            node_title = node_title or "3D Stage"
        x, y = payload.x, payload.y
        if x is None or y is None:
            # No position given: place via the shared artifact-slot layout so
            # every creator (UI SSE, agent tool) stacks cards consistently.
            x, y = next_artifact_slot(conn, canvas_id)
        try:
            cur = conn.execute(
                """
                INSERT INTO canvas_node
                    (canvas_id, type, title, x, y, width, height, workflow_id,
                     artifact_path, job_id, status, input_values_json,
                     entity_type, entity_id,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    canvas_id,
                    payload.type,
                    node_title,
                    x,
                    y,
                    payload.width,
                    payload.height,
                    payload.workflow_id,
                    payload.artifact_path,
                    payload.job_id,
                    payload.status,
                    payload.input_values_json,
                    entity_type,
                    entity_id,
                    _now(),
                    _now(),
                ),
            )
        except sqlite3.IntegrityError:
            # Unique artifact-per-job index (uq_canvas_node_job): another
            # writer (agent tool / SSE materializer) already posted this
            # job's output. Return the winner instead of a 500 — idempotent.
            conn.rollback()
            existing = conn.execute(
                """
                SELECT * FROM canvas_node
                WHERE canvas_id = ? AND job_id = ? AND deleted = 0
                  AND type IN ('image', 'video')
                LIMIT 1
                """,
                (canvas_id, payload.job_id),
            ).fetchone()
            if existing:
                return row_to_dict(existing)
            raise HTTPException(status_code=409, detail="Duplicate artifact node")
        node_id = int(cur.lastrowid)
        conn.commit()
        out = row_to_dict(
            conn.execute("SELECT * FROM canvas_node WHERE id = ?", (node_id,)).fetchone()
        )
    finally:
        conn.close()
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "node_created"})
    return out


def _stage_composition_for_canvas(conn, canvas_row) -> int:
    """The canvas's stage composition id (one per canvas; created on demand)."""
    existing = conn.execute(
        "SELECT id FROM shot_composition WHERE canvas_id = ? ORDER BY id LIMIT 1",
        (canvas_row["id"],),
    ).fetchone()
    if existing:
        return int(existing["id"])
    cur = conn.execute(
        """
        INSERT INTO shot_composition
            (canvas_id, project_id, title, scene_json, created_at, updated_at)
        VALUES (?, ?, '3D Stage', ?, ?, ?)
        """,
        (
            canvas_row["id"],
            canvas_row["project_id"],
            json.dumps(blank_stage()),
            _now(),
            _now(),
        ),
    )
    return int(cur.lastrowid)


def _register_artifact_path(conn, canvas_id: int, path: str) -> None:
    """Artifact paths under a project canvas are project assets; sandbox ones
    live in the scratch. Nothing to do today beyond keeping the column — the
    rebase migration reads _PATH_COLUMNS. Hook kept for symmetry."""
    return None


# ---- edges ---------------------------------------------------------------


def _get_node_or_404(conn, canvas_id: int, node_id: int):
    row = conn.execute(
        """
        SELECT id, type, entity_type, artifact_path FROM canvas_node
        WHERE id = ? AND canvas_id = ?
        """,
        (node_id, canvas_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Node not found in this canvas")
    return row


def _has_image_source(node) -> bool:
    """Nodes that can feed a data edge: artifacts with a path, or entity
    nodes backed by a reference image (characters, locations, items, and a
    Director Desk stage card whose snapshots / synced captures feed the graph)."""
    if node["artifact_path"]:
        return True
    if node["type"] == "entity" and node["entity_type"] in ("character", "location", "item", "stage"):
        return True
    return False


def _data_edge_creates_cycle(conn, canvas_id: int, src: int, dst: int) -> bool:
    """Would adding src→dst close a cycle in the data-edge subgraph?
    True iff src is reachable from dst walking existing data edges forward —
    src→dst would then complete the loop dst→…→src→dst."""
    seen = {dst}
    frontier = [dst]
    while frontier:
        current = frontier.pop()
        if current == src:
            return True
        rows = conn.execute(
            """
            SELECT dst_node_id FROM canvas_edge
            WHERE canvas_id = ? AND kind = 'data' AND src_node_id = ?
            """,
            (canvas_id, current),
        ).fetchall()
        for r in rows:
            nxt = r["dst_node_id"]
            if nxt not in seen:
                seen.add(nxt)
                frontier.append(nxt)
    return False


@router.post("/{canvas_id}/edges")
async def create_edge(canvas_id: int, payload: EdgeCreate) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute("SELECT id FROM canvas WHERE id = ?", (canvas_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Canvas not found")
        src = _get_node_or_404(conn, canvas_id, payload.src_node_id)
        _get_node_or_404(conn, canvas_id, payload.dst_node_id)
        if payload.src_node_id == payload.dst_node_id and payload.kind == "data":
            raise HTTPException(status_code=422, detail="Self-loops are not allowed on data edges")
        if payload.kind == "data":
            if not payload.dst_role:
                raise HTTPException(
                    status_code=422, detail="data edges require dst_role (the workflow input role)"
                )
            if not _has_image_source(src):
                raise HTTPException(
                    status_code=422,
                    detail="Source node has no image/artifact to feed this input",
                )
            if _data_edge_creates_cycle(conn, canvas_id, payload.src_node_id, payload.dst_node_id):
                raise HTTPException(
                    status_code=422, detail="This data edge would create a cycle"
                )
        else:
            if payload.label is None or not payload.label.strip():
                raise HTTPException(status_code=422, detail="link edges require a label")
            if len(payload.label) > 80:
                raise HTTPException(status_code=422, detail="Label too long (max 80 characters)")
            label = payload.label.strip()
        dup = conn.execute(
            """
            SELECT id FROM canvas_edge
            WHERE canvas_id = ? AND src_node_id = ? AND dst_node_id = ? AND kind = ?
            """,
            (canvas_id, payload.src_node_id, payload.dst_node_id, payload.kind),
        ).fetchone()
        if dup:
            raise HTTPException(status_code=422, detail="This edge already exists")
        cur = conn.execute(
            """
            INSERT INTO canvas_edge
                (canvas_id, src_node_id, dst_node_id, kind, label, dst_role,
                 dst_comfy_node_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                canvas_id,
                payload.src_node_id,
                payload.dst_node_id,
                payload.kind,
                label if payload.kind == "link" else None,
                payload.dst_role,
                payload.dst_comfy_node_id,
                _now(),
            ),
        )
        edge_id = int(cur.lastrowid)
        conn.commit()
        out = row_to_dict(
            conn.execute("SELECT * FROM canvas_edge WHERE id = ?", (edge_id,)).fetchone()
        )
    finally:
        conn.close()
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "edge_created"})
    return out


@router.patch("/{canvas_id}/edges/{edge_id}")
async def patch_edge(canvas_id: int, edge_id: int, payload: EdgePatch) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT id, kind FROM canvas_edge WHERE id = ? AND canvas_id = ?",
            (edge_id, canvas_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Edge not found")
        if row["kind"] != "link":
            raise HTTPException(status_code=422, detail="Only link edges have editable labels")
        if payload.label is None or not payload.label.strip():
            raise HTTPException(status_code=422, detail="Label required")
        if len(payload.label) > 80:
            raise HTTPException(status_code=422, detail="Label too long (max 80 characters)")
        conn.execute(
            "UPDATE canvas_edge SET label = ? WHERE id = ?",
            (payload.label.strip(), edge_id),
        )
        conn.commit()
        out = row_to_dict(
            conn.execute("SELECT * FROM canvas_edge WHERE id = ?", (edge_id,)).fetchone()
        )
    finally:
        conn.close()
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "edge_patched"})
    return out


@router.delete("/{canvas_id}/edges/{edge_id}")
async def delete_edge(canvas_id: int, edge_id: int) -> dict[str, bool]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute(
            "SELECT id FROM canvas_edge WHERE id = ? AND canvas_id = ?",
            (edge_id, canvas_id),
        ).fetchone():
            raise HTTPException(status_code=404, detail="Edge not found")
        conn.execute("DELETE FROM canvas_edge WHERE id = ?", (edge_id,))
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish("canvas.updated", {"canvas_id": canvas_id, "reason": "edge_deleted"})
    return {"ok": True}


_PATH_REFERENCE_QUERIES = [
    ("characters", "portrait_path"),
    ("characters", "sheet_path"),
    ("locations", "reference_image_path"),
    ("items", "reference_image_path"),
    ("scenes", "video_path"),
    ("scenes", "env_image_path"),
    ("clips", "clip_path"),
    ("shot_capture", "file_path"),
]


def _norm_media_path(path: str) -> str:
    return path.replace("\\", "/").replace("'", "''")


def _project_path_referenced(conn, path: str) -> bool:
    """True when any project-data row (entity images, scene/clip videos) points at path."""
    norm = _norm_media_path(path)
    for table, column in _PATH_REFERENCE_QUERIES:
        row = conn.execute(
            f"SELECT 1 FROM {table} WHERE replace({column}, '\\', '/') = ? LIMIT 1",
            (norm,),
        ).fetchone()
        if row:
            return True
    return False


def _path_on_canvas(conn, path: str, *, exclude_canvas_node_id: int | None = None) -> bool:
    """True when a live canvas node card points at path."""
    sql = (
        "SELECT 1 FROM canvas_node WHERE deleted = 0 "
        "AND replace(artifact_path, '\\', '/') = ? AND id != ? LIMIT 1"
    )
    row = conn.execute(
        sql, (_norm_media_path(path), exclude_canvas_node_id if exclude_canvas_node_id is not None else -1)
    ).fetchone()
    return row is not None


def _path_is_referenced(conn, path: str, *, exclude_canvas_node_id: int | None = None) -> bool:
    """True when project data OR another live canvas node references path.

    Path comparisons normalize separators (\\ → /) so both spellings match.
    """
    return _project_path_referenced(conn, path) or _path_on_canvas(
        conn, path, exclude_canvas_node_id=exclude_canvas_node_id
    )


def _playground_file_roots(conn) -> list[Path]:
    """Folders whose files are safe to hard-delete: the uploads library and
    the playground scratch project's output folders. Anything else under
    assets_dir is project-owned data."""
    roots = [Path(settings.assets_dir) / "uploads"]
    row = conn.execute(
        "SELECT id FROM projects WHERE status = ? ORDER BY id ASC LIMIT 1",
        (PLAYGROUND_STATUS,),
    ).fetchone()
    if row:
        scratch = Path(settings.assets_dir) / str(row["id"])
        roots.extend([scratch / "image", scratch / "video"])
    return roots


def _file_deletable(conn, path: str, roots: list[Path]) -> tuple[bool, str | None]:
    """Decide whether an artifact file may be unlinked. Returns (allowed, reason)."""
    try:
        target = Path(path).resolve()
        target.relative_to(Path(settings.assets_dir).resolve())
    except (ValueError, OSError):
        return False, "outside_assets"
    if not target.is_file():
        return True, None  # already gone — nothing to do
    resolved_roots = [r.resolve() for r in roots]
    if not any(
        target == root or root in target.parents for root in resolved_roots
    ):
        return False, "project_owned"
    return True, None


@router.delete("/{canvas_id}/nodes/{node_id}")
async def delete_node(canvas_id: int, node_id: int) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    file_deleted = False
    reason: str | None = None
    try:
        row = conn.execute(
            "SELECT id, type, artifact_path, entity_type, entity_id FROM canvas_node "
            "WHERE id = ? AND canvas_id = ?",
            (node_id, canvas_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Node not found")
        if row["entity_type"] is not None and row["entity_id"] is not None:
            # Entity nodes tombstone — hard delete would let auto-seed resurrect
            # the card the user deliberately removed.
            conn.execute(
                "UPDATE canvas_node SET deleted = 1, updated_at = ? WHERE id = ?",
                (_now(), node_id),
            )
        else:
            artifact_path = row["artifact_path"]
            conn.execute("DELETE FROM canvas_node WHERE id = ?", (node_id,))
            if artifact_path:
                norm_path = artifact_path.replace("\\", "/")
                referenced = _path_is_referenced(
                    conn, artifact_path, exclude_canvas_node_id=node_id
                )
                allowed, deny_reason = _file_deletable(
                    conn, artifact_path, _playground_file_roots(conn)
                )
                if referenced:
                    reason = "referenced"
                elif not allowed:
                    reason = deny_reason
                else:
                    target = Path(norm_path)
                    try:
                        target.unlink()
                        file_deleted = True
                    except OSError:
                        # Already gone counts as deleted; a real failure (lock,
                        # permission) leaves the file but still reports the card removal.
                        file_deleted = not target.exists()
                        if not file_deleted:
                            reason = "unlink_failed"
                    except Exception:
                        reason = "unlink_failed"
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish(
        "canvas.updated",
        {"canvas_id": canvas_id, "reason": "node_deleted", "node_id": node_id},
    )
    return {"ok": True, "file_deleted": file_deleted, "reason": reason}
