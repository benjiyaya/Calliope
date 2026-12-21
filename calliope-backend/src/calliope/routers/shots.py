"""Director Desk (3D stage) — composition + capture storage.

One composition per scope: an agent session (Build Scene, keyed by the UNIQUE
``agent_session_id``), a project canvas (the "3D Stage" card, ``canvas_id``),
or a standalone row. ``scene_json`` is a Director Desk ``StageDocument`` (v2 —
see ``calliope.stage.models`` and ``calliope-web/src/lib/stage/types.ts``): the
single source of truth for the stage (cameras, actors, props, lighting, motion
tracks, gates). The Director Desk UI and the agent's stage tools both mutate
it through this router.

Legacy v1 documents (the old mannequin-js ``objects[]`` model) are migrated on
read and on PATCH via ``calliope.stage.migrate.migrate_scene``.

Captures are PNG renders / MP4 recordings posted as data URLs and saved under
<assets_dir>/shots/ (served by /api/file and rebased on folder moves like every
other asset path). A capture taken from a camera pin stamps
``cameras[].lastCapturePath`` + prepends a ``snapshots[]`` entry on the stage.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ValidationError, field_validator

from calliope.config import settings
from calliope.db import get_db, row_to_dict
from calliope.events.bus import event_bus
from calliope.stage.defaults import blank_stage
from calliope.stage.migrate import is_v2, migrate_scene
from calliope.stage.models import MAX_SNAPSHOTS, StageDocument

router = APIRouter()

_MAX_SCENE_JSON_CHARS = 4_000_000
_MAX_IMAGE_BYTES = 20_000_000
_MAX_VIDEO_BYTES = 64_000_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ShotCreate(BaseModel):
    agent_session_id: int | None = None
    canvas_id: int | None = None
    project_id: int | None = None
    title: str | None = None
    scene_json: str | None = None

    @field_validator("title")
    @classmethod
    def _bound_title(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 300:
            raise ValueError("Title too long (max 300 characters)")
        return v


class ShotPatch(BaseModel):
    title: str | None = None
    scene_json: str | None = None
    capture_request_json: str | None = None
    # Optimistic concurrency: reject stale autosaves that would clobber agent writes.
    base_updated_at: str | None = None

    @field_validator("title")
    @classmethod
    def _bound_title(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 300:
            raise ValueError("Title too long (max 300 characters)")
        return v


class CaptureCreate(BaseModel):
    data_url: str
    label: str | None = None
    meta_json: str | None = None
    # The camera pin the capture came from (stamps lastCapturePath + snapshot).
    camera_id: str | None = None

    @field_validator("label")
    @classmethod
    def _bound_label(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 200:
            raise ValueError("Label too long (max 200 characters)")
        return v


def scene_gates(scene: dict[str, Any]) -> dict[str, Any]:
    """Public Brief/Cut gate view from scene_json.gates (Phase 5)."""
    raw = scene.get("gates") if isinstance(scene, dict) else None
    gates = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {"brief": None, "cut": None}
    for name in ("brief", "cut"):
        entry = gates.get(name)
        if isinstance(entry, dict) and entry.get("approved_at"):
            out[name] = {
                "approved_at": entry.get("approved_at"),
                "source": entry.get("source") or "agent",
                "note": entry.get("note"),
            }
    return out


def merge_preserved_gates(incoming: dict[str, Any], existing_raw: str | None) -> dict[str, Any]:
    """If a client omits gates on PATCH, keep the server copy."""
    if "gates" in incoming:
        return incoming
    try:
        existing = json.loads(existing_raw or "{}")
    except json.JSONDecodeError:
        return incoming
    if isinstance(existing, dict) and isinstance(existing.get("gates"), dict):
        incoming = dict(incoming)
        incoming["gates"] = existing["gates"]
    return incoming


def validate_scene_data(raw: Any) -> dict[str, Any]:
    """Validate a stage document dict; legacy v1 is migrated first.

    Returns the normalized v2 document with optional fields ABSENT
    (``exclude_none`` — the web types are ``field?: T`` and the duration
    reconciler tests ``=== undefined``).
    """
    if not isinstance(raw, dict):
        raise HTTPException(status_code=422, detail="scene_json must be a JSON object")
    try:
        scene = migrate_scene(raw)
        doc = StageDocument.model_validate(scene)
    except ValidationError as exc:
        first = exc.errors()[0] if exc.errors() else {"loc": (), "msg": "invalid stage"}
        loc = ".".join(str(part) for part in first.get("loc", ()))
        message = str(first.get("msg") or "invalid stage").removeprefix("Value error, ")
        detail = f"Invalid stage — {loc}: {message}" if loc else f"Invalid stage — {message}"
        raise HTTPException(status_code=422, detail=detail) from exc
    return doc.model_dump(exclude_none=True)


def validate_scene_json(raw: str) -> dict[str, Any]:
    if len(raw) > _MAX_SCENE_JSON_CHARS:
        raise HTTPException(status_code=413, detail="scene_json too large")
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=422, detail=f"scene_json is not valid JSON: {exc}")
    return validate_scene_data(data)


def _parse_scene_row(row: Any) -> tuple[dict[str, Any], bool]:
    """``(scene, needs_persist)`` for a stored ``scene_json``.

    v2 documents validate in place; legacy v1 (or an empty/``{}``) document is
    migrated to a v2 document and reported as needing persistence. A corrupt
    stored document yields a blank stage WITHOUT requesting persistence (never
    overwrite what we could not read).
    """
    raw_text = (row["scene_json"] or "").strip()
    try:
        raw = json.loads(raw_text or "{}")
    except json.JSONDecodeError:
        return blank_stage(), False
    if raw_text and is_v2(raw):
        try:
            return StageDocument.model_validate(raw).model_dump(exclude_none=True), False
        except ValidationError:
            return blank_stage(), False
    if not isinstance(raw, dict) or not raw:
        return blank_stage(), True
    try:
        return migrate_scene(raw), True
    except ValidationError:
        return blank_stage(), False


def _load_scene(conn: Any, row: Any) -> dict[str, Any]:
    """Read (migrating legacy docs) and persist a migrated document.

    Persisting a migration never bumps ``updated_at`` — the optimistic
    concurrency token must not change under a client's feet on a plain read.
    """
    scene, needs_persist = _parse_scene_row(row)
    if needs_persist:
        conn.execute(
            "UPDATE shot_composition SET scene_json = ? WHERE id = ?",
            (json.dumps(scene), row["id"]),
        )
        conn.commit()
    return scene


def _composition_out(row: Any, *, scene: dict[str, Any] | None = None) -> dict[str, Any]:
    keys = row.keys() if hasattr(row, "keys") else []
    out = {
        "id": row["id"],
        "agent_session_id": row["agent_session_id"],
        "canvas_id": row["canvas_id"] if "canvas_id" in keys else None,
        "project_id": row["project_id"] if "project_id" in keys else None,
        "title": row["title"],
        "capture_request_json": row["capture_request_json"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if scene is not None:
        out["scene"] = scene
    else:
        out["has_scene"] = bool(row["scene_json"] and row["scene_json"] not in ("{}", "[]"))
    return out


def _capture_out(row: Any) -> dict[str, Any]:
    meta = None
    raw_meta = row["meta_json"] if "meta_json" in row.keys() else None
    if raw_meta:
        try:
            meta = json.loads(raw_meta)
        except (TypeError, json.JSONDecodeError):
            meta = {"raw": raw_meta}
    return {
        "id": row["id"],
        "composition_id": row["composition_id"],
        "kind": row["kind"],
        "label": row["label"],
        "file_path": row["file_path"],
        "meta_json": raw_meta,
        "meta": meta,
        "created_at": row["created_at"],
    }


def get_or_create_for_session(
    conn: Any, session_id: int, *, title: str | None = None
) -> dict[str, Any]:
    """One composition per Build Scene session (seeded with a blank stage)."""
    row = conn.execute(
        "SELECT * FROM shot_composition WHERE agent_session_id = ?",
        (session_id,),
    ).fetchone()
    if row:
        return row_to_dict(row)
    effective_title = (title or "").strip() or "Untitled composition"
    cur = conn.execute(
        """
        INSERT INTO shot_composition (agent_session_id, title, scene_json, created_at, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """,
        (session_id, effective_title[:300], json.dumps(blank_stage())),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM shot_composition WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return row_to_dict(row)


def get_or_create_for_canvas(
    conn: Any, canvas_id: int, *, title: str | None = None
) -> dict[str, Any]:
    """One stage composition bound to a canvas (the "3D Stage" card)."""
    canvas = conn.execute(
        "SELECT id, project_id FROM canvas WHERE id = ?", (canvas_id,)
    ).fetchone()
    if not canvas:
        raise HTTPException(status_code=404, detail="Canvas not found")
    row = conn.execute(
        "SELECT * FROM shot_composition WHERE canvas_id = ? ORDER BY id LIMIT 1",
        (canvas_id,),
    ).fetchone()
    if row:
        return row_to_dict(row)
    effective_title = (title or "").strip() or "3D Stage"
    cur = conn.execute(
        """
        INSERT INTO shot_composition (canvas_id, project_id, title, scene_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """,
        (canvas_id, canvas["project_id"], effective_title[:300], json.dumps(blank_stage())),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM shot_composition WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return row_to_dict(row)


@router.get("")
async def list_shots(
    canvas_id: int | None = None, project_id: int | None = None
) -> list[dict[str, Any]]:
    conn = get_db(settings.db_path)
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if canvas_id is not None:
            clauses.append("canvas_id = ?")
            params.append(canvas_id)
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM shot_composition {where} ORDER BY updated_at DESC, id DESC",
            params,
        ).fetchall()
        return [_composition_out(r) for r in rows]
    finally:
        conn.close()


@router.post("")
async def create_shot(payload: ShotCreate) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        created = False
        if payload.agent_session_id is not None:
            if not conn.execute(
                "SELECT id FROM agent_sessions WHERE id = ?", (payload.agent_session_id,)
            ).fetchone():
                raise HTTPException(status_code=404, detail="Agent session not found")
            existed = conn.execute(
                "SELECT 1 FROM shot_composition WHERE agent_session_id = ?",
                (payload.agent_session_id,),
            ).fetchone()
            row = get_or_create_for_session(
                conn, payload.agent_session_id, title=payload.title
            )
            created = existed is None
        elif payload.canvas_id is not None:
            existed = conn.execute(
                "SELECT 1 FROM shot_composition WHERE canvas_id = ? LIMIT 1",
                (payload.canvas_id,),
            ).fetchone()
            row = get_or_create_for_canvas(conn, payload.canvas_id, title=payload.title)
            created = existed is None
        else:
            project_id = payload.project_id
            if project_id is not None and not conn.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone():
                raise HTTPException(status_code=404, detail="Project not found")
            title = (payload.title or "").strip() or "Untitled composition"
            scene = blank_stage()
            if payload.scene_json is not None:
                scene = validate_scene_json(payload.scene_json)
            cur = conn.execute(
                """
                INSERT INTO shot_composition
                    (agent_session_id, canvas_id, project_id, title, scene_json,
                     created_at, updated_at)
                VALUES (NULL, NULL, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                (project_id, title[:300], json.dumps(scene)),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM shot_composition WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            created = True
        if payload.scene_json is not None and (
            payload.agent_session_id is not None or payload.canvas_id is not None
        ):
            # Session/canvas rows are get-or-create: an explicit document wins.
            incoming = validate_scene_json(payload.scene_json)
            conn.execute(
                "UPDATE shot_composition SET scene_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(incoming), row["id"]),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM shot_composition WHERE id = ?", (row["id"],)
            ).fetchone()
        scene = _load_scene(conn, row)
        out = _composition_out(row, scene=scene)
        out["created"] = created
    finally:
        conn.close()
    if created:
        await event_bus.publish(
            "shot.updated",
            {"shot_id": out["id"], "reason": "created"},
        )
    return out


@router.get("/by-session/{session_id}")
async def get_or_create_by_session(session_id: int) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute(
            "SELECT id FROM agent_sessions WHERE id = ?", (session_id,)
        ).fetchone():
            raise HTTPException(status_code=404, detail="Agent session not found")
        existed = conn.execute(
            "SELECT 1 FROM shot_composition WHERE agent_session_id = ?", (session_id,)
        ).fetchone()
        row = get_or_create_for_session(conn, session_id)
        scene = _load_scene(conn, row)
        out = _composition_out(row, scene=scene)
        out["created"] = existed is None
    finally:
        conn.close()
    if out.get("created"):
        await event_bus.publish("shot.updated", {"shot_id": out["id"], "reason": "created"})
    return out


@router.get("/by-canvas/{canvas_id}")
async def get_or_create_by_canvas(canvas_id: int) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        existed = conn.execute(
            "SELECT 1 FROM shot_composition WHERE canvas_id = ? LIMIT 1", (canvas_id,)
        ).fetchone()
        row = get_or_create_for_canvas(conn, canvas_id)
        scene = _load_scene(conn, row)
        out = _composition_out(row, scene=scene)
        out["created"] = existed is None
    finally:
        conn.close()
    if out.get("created"):
        await event_bus.publish("shot.updated", {"shot_id": out["id"], "reason": "created"})
    return out


@router.get("/{shot_id}")
async def get_shot(shot_id: int) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT * FROM shot_composition WHERE id = ?", (shot_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Composition not found")
        scene = _load_scene(conn, row)
        return _composition_out(row, scene=scene)
    finally:
        conn.close()


@router.patch("/{shot_id}")
async def patch_shot(shot_id: int, payload: ShotPatch) -> dict[str, Any]:
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT * FROM shot_composition WHERE id = ?", (shot_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Composition not found")
        sets: list[str] = ["updated_at = CURRENT_TIMESTAMP"]
        params: list[Any] = []
        if payload.title is not None:
            sets.append("title = ?")
            params.append(payload.title.strip()[:300] or "Untitled composition")
        if payload.base_updated_at is not None and payload.base_updated_at != row["updated_at"]:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "stale_scene",
                    "message": "Composition changed on the server (agent or another tab). Reload and retry.",
                    "updated_at": row["updated_at"],
                },
            )
        if payload.scene_json is not None:
            incoming = validate_scene_json(payload.scene_json)
            incoming = merge_preserved_gates(incoming, row["scene_json"])
            sets.append("scene_json = ?")
            params.append(json.dumps(incoming))
        if payload.capture_request_json is not None:
            if payload.capture_request_json == "":
                sets.append("capture_request_json = NULL")
            else:
                try:
                    json.loads(payload.capture_request_json)
                except json.JSONDecodeError as exc:
                    raise HTTPException(
                        status_code=422, detail=f"capture_request_json invalid: {exc}"
                    )
                sets.append("capture_request_json = ?")
                params.append(payload.capture_request_json)
        params.append(shot_id)
        conn.execute(
            f"UPDATE shot_composition SET {', '.join(sets)} WHERE id = ?", params
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM shot_composition WHERE id = ?", (shot_id,)
        ).fetchone()
        scene = _load_scene(conn, row)
        out = _composition_out(row, scene=scene)
    finally:
        conn.close()
    await event_bus.publish(
        "shot.updated",
        {"shot_id": shot_id, "reason": "patched"},
    )
    return out


@router.delete("/{shot_id}")
async def delete_shot(shot_id: int) -> dict[str, bool]:
    conn = get_db(settings.db_path)
    try:
        if not conn.execute(
            "SELECT id FROM shot_composition WHERE id = ?", (shot_id,)
        ).fetchone():
            raise HTTPException(status_code=404, detail="Composition not found")
        conn.execute("DELETE FROM shot_composition WHERE id = ?", (shot_id,))
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish("shot.updated", {"shot_id": shot_id, "reason": "deleted"})
    return {"ok": True}


# ---- captures --------------------------------------------------------------


@router.get("/{shot_id}/captures")
async def list_captures(shot_id: int) -> list[dict[str, Any]]:
    conn = get_db(settings.db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM shot_capture WHERE composition_id = ? ORDER BY id DESC",
            (shot_id,),
        ).fetchall()
        return [_capture_out(r) for r in rows]
    finally:
        conn.close()


def _decode_data_url(data_url: str) -> tuple[bytes, str, str]:
    """Returns (raw bytes, extension, capture kind)."""
    if not data_url.startswith("data:"):
        raise HTTPException(status_code=422, detail="data_url must be an image or video data URL")
    header, _, b64 = data_url.partition(",")
    if not b64:
        raise HTTPException(status_code=422, detail="data_url missing base64 payload")
    mime = header[len("data:") :].split(";", 1)[0].strip().lower()
    if mime.startswith("image/"):
        kind = "image"
        ext = "png"
        marker = mime[len("image/") :]
        if marker in {"png", "jpeg", "jpg", "webp", "gif"}:
            ext = "jpeg" if marker == "jpg" else marker
        max_bytes = _MAX_IMAGE_BYTES
    elif mime.startswith("video/"):
        kind = "video"
        marker = mime[len("video/") :]
        ext = {"mp4": "mp4", "webm": "webm", "quicktime": "mov"}.get(marker, "mp4")
        max_bytes = _MAX_VIDEO_BYTES
    else:
        raise HTTPException(
            status_code=422, detail="data_url must be an image/* or video/* data URL"
        )
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="data_url payload is not valid base64")
    if not raw or len(raw) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"capture must be 1 byte..{max_bytes} bytes",
        )
    return raw, ext, kind


async def _transcode_video_to_mp4(raw: bytes, src_ext: str) -> bytes:
    """Normalize a MediaRecorder capture to H.264 MP4 via ffmpeg.

    MediaRecorder's container/codec is browser-dependent: Chromium emits MP4,
    Firefox emits WebM/VP8 (and older Safari a .mov). The Playground "From
    Build Scene" picker feeds the video stage, so every non-MP4 capture is
    re-encoded to libx264 + yuv420p + faststart here — a guaranteed MP4 no
    matter which browser recorded the clip. Runs as an async subprocess so the
    event loop stays free while ffmpeg encodes.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(
            status_code=503,
            detail="ffmpeg not found on PATH — install ffmpeg to export MP4 clips.",
        )
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"in.{src_ext}"
        dst = Path(tmp) / "out.mp4"
        src.write_bytes(raw)
        proc = await asyncio.create_subprocess_exec(
            ffmpeg,
            "-nostdin",
            "-y",
            "-i",
            str(src),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(dst),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        if proc.returncode != 0:
            tail = err.decode("utf-8", "replace")[-800:]
            raise HTTPException(
                status_code=500,
                detail=f"ffmpeg could not encode the capture as MP4: {tail}",
            )
        return dst.read_bytes()


def _merge_capture_meta(raw_meta: str | None, camera_id: str | None) -> str | None:
    meta: dict[str, Any] | None = None
    if raw_meta:
        try:
            parsed = json.loads(raw_meta)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=422, detail=f"meta_json invalid: {exc}")
        meta = parsed if isinstance(parsed, dict) else {"raw": parsed}
    if camera_id:
        meta = dict(meta or {})
        meta["cameraId"] = camera_id
    return json.dumps(meta) if meta is not None else None


def _stamp_capture_on_stage(scene: dict[str, Any], camera_id: str, file_path: str, label: str | None, kind: str) -> None:
    """Stamp the camera pin + prepend a snapshot (JSON-level, no re-validate)."""
    if kind == "image":
        for cam in scene.get("cameras") or []:
            if isinstance(cam, dict) and cam.get("id") == camera_id:
                cam["lastCapturePath"] = file_path
                cam["lastCaptureUrl"] = f"/api/file?path={quote(file_path)}"
                break
    snap = {
        "id": f"snap-{uuid.uuid4().hex[:8]}",
        "cameraId": camera_id,
        "label": label or ("Capture" if kind == "image" else "Recording"),
        "assetPath": file_path,
        "createdAt": _now(),
    }
    snaps = scene.get("snapshots") if isinstance(scene.get("snapshots"), list) else []
    scene["snapshots"] = [snap] + [s for s in snaps if isinstance(s, dict)][: MAX_SNAPSHOTS - 1]


@router.post("/{shot_id}/captures")
async def create_capture(shot_id: int, payload: CaptureCreate) -> dict[str, Any]:
    raw, ext, kind = _decode_data_url(payload.data_url)
    if kind == "video" and ext != "mp4":
        raw = await _transcode_video_to_mp4(raw, ext)
        ext = "mp4"
    meta_json = _merge_capture_meta(payload.meta_json, payload.camera_id)
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT * FROM shot_composition WHERE id = ?", (shot_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Composition not found")
        shots_dir = settings.assets_dir / "shots" / str(shot_id)
        shots_dir.mkdir(parents=True, exist_ok=True)
        file_path = shots_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.{ext}"
        file_path.write_bytes(raw)
        cur = conn.execute(
            """
            INSERT INTO shot_capture (composition_id, kind, label, file_path, meta_json, created_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (shot_id, kind, payload.label, str(file_path), meta_json),
        )
        # The capture request has been fulfilled — clear it so the next
        # request_capture polls for a fresh one.
        conn.execute(
            "UPDATE shot_composition SET capture_request_json = NULL, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (shot_id,),
        )
        if payload.camera_id:
            scene, _ = _parse_scene_row(row)
            _stamp_capture_on_stage(scene, payload.camera_id, str(file_path), payload.label, kind)
            conn.execute(
                "UPDATE shot_composition SET scene_json = ? WHERE id = ?",
                (json.dumps(scene), shot_id),
            )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM shot_capture WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        out = _capture_out(row)
        # The capture bumps updated_at (request cleared) — hand the editor the
        # fresh concurrency token so its next autosave does not 409.
        comp_row = conn.execute(
            "SELECT updated_at FROM shot_composition WHERE id = ?", (shot_id,)
        ).fetchone()
        out["composition_updated_at"] = comp_row["updated_at"] if comp_row else None
    finally:
        conn.close()
    await event_bus.publish(
        "shot.capture.saved",
        {
            "shot_id": shot_id,
            "capture_id": out["id"],
            "file_path": out["file_path"],
            "label": out["label"],
            "camera_id": payload.camera_id,
        },
    )
    return out


@router.delete("/{shot_id}/captures/{capture_id}")
async def delete_capture(shot_id: int, capture_id: int) -> dict[str, bool]:
    conn = get_db(settings.db_path)
    try:
        row = conn.execute(
            "SELECT id, file_path FROM shot_capture WHERE id = ? AND composition_id = ?",
            (capture_id, shot_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Capture not found")
        conn.execute("DELETE FROM shot_capture WHERE id = ?", (capture_id,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}

# ---- gates ----------------------------------------------------------------


class GateRecordRequest(BaseModel):
    """UI / agent-equivalent Brief or Cut approval (Phase 5 + P0 UX)."""

    gate: str
    note: str | None = None
    source: str = "ui"

    @field_validator("gate")
    @classmethod
    def _gate_name(cls, v: str) -> str:
        g = (v or "").strip().lower()
        if g not in ("brief", "cut"):
            raise ValueError("gate must be 'brief' or 'cut'")
        return g

    @field_validator("source")
    @classmethod
    def _source(cls, v: str) -> str:
        s = (v or "ui").strip()[:64] or "ui"
        return s

    @field_validator("note")
    @classmethod
    def _note(cls, v: str | None) -> str | None:
        if v is None:
            return None
        n = str(v).strip()[:500]
        return n or None


def _load_composition_scene(conn: Any, shot_id: int) -> tuple[Any, dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM shot_composition WHERE id = ?", (shot_id,)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Composition not found")
    return row, _load_scene(conn, row)


def _insert_capture_file(
    conn: Any,
    shot_id: int,
    *,
    kind: str,
    label: str | None,
    file_path: Path,
    meta: dict[str, Any] | None,
) -> dict[str, Any]:
    meta_json = json.dumps(meta) if meta is not None else None
    cur = conn.execute(
        """
        INSERT INTO shot_capture (composition_id, kind, label, file_path, meta_json, created_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (shot_id, kind, label, str(file_path), meta_json),
    )
    conn.execute(
        "UPDATE shot_composition SET capture_request_json = NULL, "
        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (shot_id,),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM shot_capture WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _capture_out(row)


@router.post("/{shot_id}/gates")
async def record_scene_gate(shot_id: int, payload: GateRecordRequest) -> dict[str, Any]:
    """Record Brief or Cut approval from the Director Desk UI (source defaults to ui).

    Mirrors agent ``record_build_scene_gate`` so a human at the keyboard can
    Approve Cut without an ask_user turn.
    """
    conn = get_db(settings.db_path)
    try:
        row, scene = _load_composition_scene(conn, shot_id)
        gates = scene.get("gates") if isinstance(scene.get("gates"), dict) else {}
        gates = dict(gates)
        gates[payload.gate] = {
            "approved_at": _now(),
            "source": payload.source or "ui",
            "note": payload.note,
        }
        scene["gates"] = gates
        conn.execute(
            "UPDATE shot_composition SET scene_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (json.dumps(scene), shot_id),
        )
        conn.commit()
    finally:
        conn.close()
    await event_bus.publish(
        "shot.updated",
        {"shot_id": shot_id, "reason": f"gate_{payload.gate}"},
    )
    return {
        "ok": True,
        "gate": payload.gate,
        "gates": scene_gates(scene),
    }
